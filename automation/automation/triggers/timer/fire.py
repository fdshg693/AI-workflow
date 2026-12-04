"""1 件の時刻ジョブを設定から解決し、トリガー値を渡して runner で実行する。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ...runner import RunResult, run_command
from .config import TimerJob, load_config

EXIT_LAUNCH_ERROR = 1
EXIT_TIMEOUT = 124


@dataclass(frozen=True)
class Fired:
    job: TimerJob
    result: RunResult

    @property
    def exit_code(self) -> int:
        """起動エラー 1、タイムアウト 124、シグナル n による終了 128+n、それ以外は子の終了コード。"""
        if self.result.launch_error is not None:
            return EXIT_LAUNCH_ERROR
        if self.result.timed_out:
            return EXIT_TIMEOUT
        code = self.result.returncode or 0
        return 128 - code if code < 0 else code


def fire(config: Path, job_name: str, *, handle_sigterm: bool = False) -> Fired | None:
    """設定を読み直して有効なジョブを 1 回実行する。無効・設定なしなら ``None``。

    設定の読み込み・引数の解決に失敗したら ``OSError``・``ValueError``・``yaml.YAMLError`` を送出する。
    """
    started_at = datetime.now(timezone.utc).isoformat()
    config = config.resolve()
    job = next((job for job in load_config(config).jobs if job.name == job_name), None)
    if job is None or not job.enabled:
        return None
    resolved = job.resolve({"job_name": job.name, "started_at": started_at}, config.parent)
    result = run_command(
        resolved.argv,
        cwd=resolved.cwd,
        timeout_seconds=resolved.timeout_seconds,
        handle_sigterm=handle_sigterm,
    )
    return Fired(job, result)
