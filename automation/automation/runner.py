"""設定済みの引数列を同期実行し、出力をバイト列で返す。"""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from tempfile import TemporaryFile

from pydantic import BaseModel, ConfigDict


class TriggerArgument(BaseModel):
    """トリガー値を引数一つとして渡すための参照。"""

    model_config = ConfigDict(extra="forbid")
    trigger: str


CommandArgument = str | TriggerArgument


def resolve_argv(
    command: Sequence[CommandArgument], trigger: Mapping[str, str | None]
) -> list[str]:
    if not command or not isinstance(command[0], str) or not command[0].strip():
        raise ValueError("command の先頭には固定の実行ファイルを指定してください")
    argv = []
    for argument in command:
        if isinstance(argument, TriggerArgument):
            if argument.trigger not in trigger:
                raise ValueError(f"未定義のトリガー項目です: {argument.trigger}")
            value = trigger[argument.trigger]
            if value is None:
                raise ValueError(f"トリガー項目に値がありません: {argument.trigger}")
        else:
            value = argument
        if "\x00" in value:
            raise ValueError("command の引数に NUL は使用できません")
        argv.append(value)
    return argv


@dataclass(frozen=True)
class RunResult:
    """正常に起動した場合の終了コード、またはタイムアウト・起動エラー。"""

    returncode: int | None = None
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False
    launch_error: OSError | None = None


def run_command(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout_seconds: float | None = None,
    handle_sigterm: bool = False,
) -> RunResult:
    """シェルを使わず同期実行する。タイムアウト時は子プロセスも終了する。"""
    # 子孫が出力ハンドルを継承しても終了待ちがパイプの EOF に依存しない。
    with TemporaryFile() as stdout, TemporaryFile() as stderr:
        try:
            if os.name == "nt":
                from ._windows_process import run_in_job

                returncode = run_in_job(argv, cwd, timeout_seconds, stdout, stderr)
            else:
                returncode = _run_posix(argv, cwd, timeout_seconds, stdout, stderr, handle_sigterm)
        except OSError as exc:
            return RunResult(launch_error=exc)
        except subprocess.TimeoutExpired:
            returncode = None
        stdout.seek(0)
        stderr.seek(0)
        return RunResult(
            returncode=returncode,
            stdout=stdout.read(),
            stderr=stderr.read(),
            timed_out=returncode is None,
        )


def _run_posix(
    argv: Sequence[str],
    cwd: Path | None,
    timeout_seconds: float | None,
    stdout: BinaryIO,
    stderr: BinaryIO,
    handle_sigterm: bool,
) -> int:
    process: subprocess.Popen | None = None
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        if not stopping:
            stopping = True
            if process is not None:
                _kill_group(process)

    previous = signal.signal(signal.SIGTERM, request_stop) if handle_sigterm else None
    try:
        with subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
        ) as child:
            # SIGTERM may arrive before Popen returns the PID. In that case the
            # handler records the request so the newly created group is killed here.
            process = child
            try:
                if stopping:
                    _kill_group(child)
                returncode = child.wait(timeout=timeout_seconds)
            except BaseException:
                _kill_group(child)
                raise
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
    return -signal.SIGTERM if stopping else returncode


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
