"""有効なジョブ（望ましい状態）と OS の登録の差分を計算し、OS のバックエンドへ適用する。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from platform import system

from .backends import Backend, Change, Registered
from .config import TimerJob


@dataclass(frozen=True)
class Outcome:
    change: Change
    error: Exception | None = None


def scheduler_backend() -> Backend:
    platform = system()
    if platform == "Darwin":
        from .backends.launchd import LaunchAgents

        return LaunchAgents()
    if platform == "Windows":
        from .backends.schtasks import ScheduledTasks

        return ScheduledTasks()
    if platform == "Linux":
        from .backends.systemd import SystemdUserTimers

        return SystemdUserTimers()
    raise ValueError(
        f"sync と list の対応 OS は Windows・macOS・Linux（systemd）です (現在: {platform})"
    )


def plan(desired: Mapping[str, object], installed: Mapping[str, Registered]) -> list[Change]:
    """設定順に作成・修復・更新を並べ、最後に登録だけ残っているジョブの削除を名前順に並べる。"""
    changes = []
    for name, definition in desired.items():
        current = installed.get(name)
        if current is None:
            changes.append(Change("create", name))
        elif current.status == "unloaded":
            changes.append(Change("repair", name))
        elif current.definition is None or current.definition != definition:
            changes.append(Change("update", name))
    changes.extend(Change("delete", name) for name in sorted(installed.keys() - desired.keys()))
    return changes


def sync(
    backend: Backend, jobs: Iterable[TimerJob], config: Path, *, dry_run: bool = False
) -> list[Outcome]:
    """dry-run では登録を変えずに予定だけを返す。

    全ジョブの登録内容を先に検証し、ロック中に登録を読み直してから適用する。
    ``backend.continue_on_error`` が偽なら最初の失敗をそのまま送出し、
    途中まで適用した状態は次回の同期で修復・更新する。
    """
    desired = {job.name: backend.definition(job, config) for job in jobs if job.enabled}
    with nullcontext() if dry_run else backend.lock():
        installed = backend.registrations()
        changes = plan(desired, installed)
        for change in changes:
            if change.action == "create":
                backend.check_new(change.name)
        if dry_run:
            return [Outcome(change) for change in changes]
        outcomes = []
        for change in changes:
            try:
                backend.apply(change, desired.get(change.name), installed.get(change.name))
            except Exception as exc:  # noqa: BLE001 - 残りの適用を続けるかはバックエンドが決める
                if not backend.continue_on_error:
                    raise
                outcomes.append(Outcome(change, exc))
            else:
                outcomes.append(Outcome(change))
        return outcomes
