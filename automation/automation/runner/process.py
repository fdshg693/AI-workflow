"""解決済みの引数列をシェルなしで同期実行し、出力をバイト列で返す。"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from typing import BinaryIO


@dataclass(frozen=True)
class RunResult:
    """正常に起動した場合の終了コード、またはタイムアウト・起動エラー。"""

    returncode: int | None = None
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False
    stopped: bool = False
    """``handle_sigterm`` で受けた停止要求により止めた。子が自分で SIGTERM により終わった場合は偽。"""
    launch_error: OSError | None = None


def run_command(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout_seconds: float | None = None,
    handle_sigterm: bool = False,
    extra_path: Sequence[Path] = (),
) -> RunResult:
    """シェルを使わず同期実行する。タイムアウト時は子プロセスも終了する。

    ``extra_path`` は、実行ファイルの検索と子プロセスの両方で PATH の先頭に加える。
    """
    stopped = False
    # 子孫が出力ハンドルを継承しても終了待ちがパイプの EOF に依存しない。
    with _path_prepended(extra_path), TemporaryFile() as stdout, TemporaryFile() as stderr:
        try:
            if os.name == "nt":
                from .process_windows import run_in_job

                returncode = run_in_job(argv, cwd, timeout_seconds, stdout, stderr)
            else:
                returncode, stopped = _run_posix(
                    argv, cwd, timeout_seconds, stdout, stderr, handle_sigterm
                )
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
            stopped=stopped,
        )


@contextlib.contextmanager
def _path_prepended(directories: Sequence[Path]) -> Iterator[None]:
    """自分の PATH を一時的に変える。Windows の実行ファイルの検索は、子に渡す環境ではなく親の PATH を見る。"""
    if not directories:
        yield
        return
    previous = os.environ.get("PATH")
    os.environ["PATH"] = os.pathsep.join(
        [*map(str, directories), *([previous] if previous else [])]
    )
    try:
        yield
    finally:
        if previous is None:
            del os.environ["PATH"]
        else:
            os.environ["PATH"] = previous


def _run_posix(
    argv: Sequence[str],
    cwd: Path | None,
    timeout_seconds: float | None,
    stdout: BinaryIO,
    stderr: BinaryIO,
    handle_sigterm: bool,
) -> tuple[int, bool]:
    """終了コードと、停止要求で止めたかどうかを返す。"""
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
    return (-signal.SIGTERM if stopping else returncode), stopping


def _kill_group(process: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
