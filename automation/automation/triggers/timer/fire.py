"""1 件の時刻ジョブを設定から解決し、トリガー値を渡して runner で実行する。"""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from ...runner import RunResult, run_command, save_log
from .config import OnChange, TimerJob, load_config
from .history import HISTORY_ERRORS, History, Outcome, Run, Source

EXIT_LAUNCH_ERROR = 1
EXIT_TIMEOUT = 124


@dataclass(frozen=True)
class Fired:
    """1 回の実行の結果と、通知に要る値。YAML の実行中の編集が混ざらないよう、起動時に読んだ設定を持つ。"""

    job: TimerJob
    result: RunResult
    started_at: datetime
    on_change: OnChange | None
    base_dir: Path
    """設定 YAML のディレクトリ。"""
    history: History
    extra_path: list[Path]
    recorded: bool = False
    """開始と終了の両方を履歴に書けた。"""
    log_file: Path | None = None

    @property
    def exit_code(self) -> int:
        """起動エラー 1、タイムアウト 124、シグナル n による終了 128+n、それ以外は子の終了コード。"""
        if self.result.launch_error is not None:
            return EXIT_LAUNCH_ERROR
        if self.result.timed_out:
            return EXIT_TIMEOUT
        code = self.result.returncode or 0
        return 128 - code if code < 0 else code

    @property
    def outcome(self) -> Outcome:
        if self.result.launch_error is not None:
            return "launch_error"
        if self.result.timed_out:
            return "timeout"
        if self.result.stopped:
            return "stopped"
        return "failed" if self.exit_code else "success"

    @property
    def detail(self) -> str:
        """出力だけでは原因が分からない、起動エラーとタイムアウトの説明。ほかは空文字。"""
        if self.result.launch_error is not None:
            return f"起動エラー ({self.job.name}): {self.result.launch_error}"
        if self.result.timed_out:
            return f"タイムアウト ({self.job.name}): {self.job.timeout_seconds:g} 秒"
        return ""


def fire(
    config: Path, job_name: str, *, source: Source = "manual", handle_sigterm: bool = False
) -> Fired | None:
    """設定を読み直して有効なジョブを 1 回実行し、履歴に残す。無効・設定なしなら ``None``。

    履歴の失敗は標準エラーに出すだけで、ジョブの実行と結果には影響しない。
    設定の読み込み・引数の解決に失敗したら ``OSError``・``ValueError``・``yaml.YAMLError`` を送出する。
    """
    started_at = datetime.now(timezone.utc)
    config = config.resolve()
    settings = load_config(config)
    job = next((job for job in settings.jobs if job.name == job_name), None)
    if job is None or not job.enabled:
        return None
    resolved = job.resolve(
        {"job_name": job.name, "started_at": started_at.isoformat()}, config.parent
    )
    history = History(settings.history_dir, settings.keep_runs)
    run = _record_start(history, job.name, source, started_at)
    result = run_command(
        resolved.argv,
        cwd=resolved.cwd,
        timeout_seconds=resolved.timeout_seconds,
        handle_sigterm=handle_sigterm,
        extra_path=settings.extra_path,
    )
    fired = Fired(
        job, result, started_at, settings.on_change, config.parent, history, settings.extra_path
    )
    return fired if run is None else _record_finish(history, run, fired)


def _record_start(
    history: History, job_name: str, source: Source, started_at: datetime
) -> Run | None:
    try:
        return history.start(job_name, source, started_at)
    except HISTORY_ERRORS as exc:
        _warn(history, exc)
        return None


def _record_finish(history: History, run: Run, fired: Fired) -> Fired:
    """終了とログを残し、残せたかどうかを ``fired`` に反映して返す。"""
    has_log = False
    try:
        save_log(fired.result, history.log_path(run), fired.detail)
        has_log = True
    except OSError as exc:
        _warn(history, exc)
    try:
        history.finish(run, fired.outcome, fired.exit_code, has_log=has_log)
    except HISTORY_ERRORS as exc:
        _warn(history, exc)
        return fired
    log_file = history.log_path(run)
    # 実行中に後の回が進み、古い回としてログごと消されていることがある。
    return replace(fired, recorded=True, log_file=log_file if log_file.is_file() else None)


def _warn(history: History, exc: Exception) -> None:
    print(f"警告: 実行履歴を書けません ({history.directory}): {exc}", file=sys.stderr, flush=True)
