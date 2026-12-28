"""Windows タスクスケジューラ（schtasks.exe）の ``\\Automation\\`` 配下への登録。"""

from __future__ import annotations

import csv
import io
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

from ..config import TimerJob
from . import Change, Registered

TASK_FOLDER = "Automation"
SCHEDULED_OPTION = "--scheduled"
"""タスクからの起動を手動の実行と見分けるため、登録する引数に付ける隠しオプション。"""
_RUN_ARGS = ("-I", "-m", "automation.cli", "timer", "run", SCHEDULED_OPTION, "--")


def task_path(name: str) -> str:
    return f"\\{TASK_FOLDER}\\{name}"


def build_run_command(job: TimerJob, config: Path) -> str:
    """タスクに登録する実行コマンド文字列（schtasks の /TR に渡す値）を組み立てる。"""
    executable = str(Path(sys.executable).absolute())
    return subprocess.list2cmdline([executable, *_RUN_ARGS, str(config.resolve()), job.name])


def _schedule_args(job: TimerJob) -> list[str]:
    schedule = job.schedule
    if schedule.type == "daily":
        return ["/SC", "DAILY", "/ST", schedule.time]
    if schedule.type == "weekly":
        return [
            "/SC",
            "WEEKLY",
            "/D",
            ",".join(d.upper() for d in schedule.days),
            "/ST",
            schedule.time,
        ]
    return ["/SC", "MINUTE", "/MO", str(schedule.minutes)]


def create_args(job: TimerJob, config: Path) -> list[str]:
    """タスクを作成する schtasks の引数列。既にある場合は ``/F`` で上書きする。"""
    return [
        "schtasks",
        "/Create",
        "/TN",
        task_path(job.name),
        "/TR",
        build_run_command(job, config),
        *_schedule_args(job),
        "/F",
    ]


def create_or_update_task(job: TimerJob, config: Path) -> None:
    _run_create(create_args(job, config), job.name)


def _run_create(args: list[str], name: str) -> None:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"タスク登録に失敗しました ({name}): {result.stderr.strip()}")


def delete_task(name: str) -> None:
    cmd = ["schtasks", "/Delete", "/TN", task_path(name), "/F"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"タスク削除に失敗しました ({name}): {result.stderr.strip()}")


def list_registered_names() -> list[str]:
    """``\\Automation\\`` 配下に登録済みのジョブ名一覧を返す。

    ``/NH`` (ヘッダー無し) + CSV 出力を使うことで、システムのロケールによって
    列見出し("TaskName" / "タスク名" 等)が変わる問題を回避している。
    """
    result = subprocess.run(
        ["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RuntimeError(f"タスク一覧の取得に失敗しました: {result.stderr.strip()}")

    prefix = task_path("")
    return [
        row[0][len(prefix) :]
        for row in csv.reader(io.StringIO(result.stdout))
        if row and row[0].startswith(prefix)
    ]


class ScheduledTasks:
    """登録内容は照会しないため、有効なジョブは同期のたびに ``/F`` で上書きする。"""

    continue_on_error = True

    def definition(self, job: TimerJob, config: Path) -> list[str]:
        return create_args(job, config)

    def lock(self) -> nullcontext[None]:
        return nullcontext()

    def registrations(self) -> dict[str, Registered]:
        return {name: Registered("registered") for name in list_registered_names()}

    def check_new(self, name: str) -> None:
        pass

    def apply(self, change: Change, definition: object | None, current: Registered | None) -> None:
        if change.action == "delete":
            delete_task(change.name)
        else:
            _run_create(definition, change.name)
