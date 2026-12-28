"""ジョブが失敗に変わったときと直ったときに、設定の ``on_change`` を 1 回起動する。

前回の結果ではなく「最後に知らせた状態」と比べる。知らせるのに失敗したら状態を更新しないので、
同じ結果が続く次の回で再送される。失敗は標準エラーに出すだけで、ジョブの終了コードには影響しない。
"""

from __future__ import annotations

import sys

from ...runner import RunResult, run_command
from .fire import Fired
from .history import HISTORY_ERRORS, Event


def notify(fired: Fired, *, handle_sigterm: bool = False) -> None:
    """知らせる変化があれば ``on_change`` を同期で起動し、成功したら知らせた状態を記録する。"""
    if fired.on_change is None:
        return
    event = _event(fired)
    if event is None:
        return
    resolved = fired.on_change.resolve(
        {
            "job_name": fired.job.name,
            "started_at": fired.started_at.isoformat(),
            "event": event,
            "result": fired.outcome,
            "exit_code": str(fired.exit_code),
            "log_file": "" if fired.log_file is None else str(fired.log_file),
        },
        fired.base_dir,
    )
    result = run_command(
        resolved.argv,
        cwd=resolved.cwd,
        timeout_seconds=resolved.timeout_seconds,
        handle_sigterm=handle_sigterm,
        extra_path=fired.extra_path,
    )
    error = _error(result, resolved.timeout_seconds)
    if error is not None:
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace").rstrip()
        _warn(fired, f"on_change に失敗しました: {error}" + (f"\n{output}" if output else ""))
        return
    try:
        fired.history.set_notified_state(fired.job.name, event)
    except HISTORY_ERRORS as exc:
        _warn(fired, f"知らせた状態を記録できません: {exc}")


def _event(fired: Fired) -> Event | None:
    """今回の結果で知らせる内容。知らせる変化が無ければ ``None``。"""
    if fired.outcome == "stopped":
        return None
    succeeded = fired.outcome == "success"
    notified = None
    # 前の状態が分からないときは「まだ知らせていない」とみなし、失敗した回は毎回知らせる。
    if fired.recorded:
        try:
            notified = fired.history.notified_state(fired.job.name)
        except HISTORY_ERRORS as exc:
            _warn(fired, f"最後に知らせた状態を読めません: {exc}")
    if notified == "failure":
        return "recovery" if succeeded else None
    return None if succeeded else "failure"


def _error(result: RunResult, timeout_seconds: float | None) -> str | None:
    if result.launch_error is not None:
        return f"起動エラー: {result.launch_error}"
    if result.timed_out:
        return f"タイムアウト: {timeout_seconds:g} 秒"
    if result.stopped:
        return "停止要求により中断"
    return f"終了コード {result.returncode}" if result.returncode else None


def _warn(fired: Fired, message: str) -> None:
    print(f"警告 ({fired.job.name}): {message}", file=sys.stderr, flush=True)
