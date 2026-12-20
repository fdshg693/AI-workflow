"""Job Object に子プロセスを割り当ててから再開する Windows 専用の起動処理。"""

from __future__ import annotations

import _winapi
import ctypes
import math
import msvcrt
import os
import subprocess
import time
from collections.abc import Sequence
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path
from typing import BinaryIO

CREATE_SUSPENDED = 0x00000004

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
kernel32.TerminateJobObject.restype = wintypes.BOOL
kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
kernel32.ResumeThread.restype = wintypes.DWORD


def run_in_job(
    argv: Sequence[str],
    cwd: Path | None,
    timeout: float | None,
    stdout: BinaryIO,
    stderr: BinaryIO,
) -> int:
    if Path(argv[0]).suffix.lower() in {".bat", ".cmd"}:
        raise OSError("command には Windows バッチファイルを指定できません")

    with ExitStack() as handles, open(os.devnull, "rb") as stdin:
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        handles.callback(_winapi.CloseHandle, job)

        with ExitStack() as inherited:
            current_process = _winapi.GetCurrentProcess()
            std_handles = []
            for stream in (stdin, stdout, stderr):
                handle = _winapi.DuplicateHandle(
                    current_process,
                    msvcrt.get_osfhandle(stream.fileno()),
                    current_process,
                    0,
                    True,
                    _winapi.DUPLICATE_SAME_ACCESS,
                )
                inherited.callback(_winapi.CloseHandle, handle)
                std_handles.append(handle)

            startup = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESTDHANDLES,
                hStdInput=std_handles[0],
                hStdOutput=std_handles[1],
                hStdError=std_handles[2],
                lpAttributeList={"handle_list": std_handles},
            )
            process, thread, _, _ = _winapi.CreateProcess(
                None,
                subprocess.list2cmdline(argv),
                None,
                None,
                True,
                CREATE_SUSPENDED,
                None,
                os.fspath(cwd) if cwd is not None else None,
                startup,
            )
            handles.callback(_winapi.CloseHandle, process)
            handles.callback(_winapi.CloseHandle, thread)

        if not kernel32.AssignProcessToJobObject(job, process):
            error = ctypes.WinError(ctypes.get_last_error())
            _winapi.TerminateProcess(process, 1)
            raise error

        try:
            if kernel32.ResumeThread(thread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            return _wait(process, argv, timeout)
        except BaseException as exc:
            if not kernel32.TerminateJobObject(job, 1):
                raise ctypes.WinError(ctypes.get_last_error()) from exc
            _winapi.WaitForSingleObject(process, _winapi.INFINITE)
            raise


def _wait(process: int, argv: Sequence[str], timeout: float | None) -> int:
    if timeout is None:
        _winapi.WaitForSingleObject(process, _winapi.INFINITE)
    else:
        deadline = time.monotonic() + timeout
        while True:
            remaining = max(0, deadline - time.monotonic())
            wait_ms = math.ceil(min(remaining, 4_000_000) * 1000)
            if _winapi.WaitForSingleObject(process, wait_ms) != _winapi.WAIT_TIMEOUT:
                break
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(argv, timeout)
    return _winapi.GetExitCodeProcess(process)
