"""CLI を子孫ごと止めるための部品。

新しいプロセスグループで起動する引数と、グループへのシグナルだけを持つ。待つ順番と秒数は使う側が決める。
Windows ではグループへシグナルを送れないので、止まるのは直接の子だけ。
"""

from __future__ import annotations

import os
import signal
import subprocess
from contextlib import suppress
from typing import Any

from anyio.abc import Process


def group_options() -> dict[str, Any]:
    """新しいプロセスグループで起動するために `anyio.open_process()` へ渡す引数。"""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def terminate_group(process: Process) -> None:
    """グループに SIGTERM を送る。もう無ければ何もしない。"""
    with suppress(OSError):
        if os.name == "nt":
            process.terminate()
        else:
            os.killpg(process.pid, signal.SIGTERM)


def kill_group(process: Process) -> None:
    """グループに SIGKILL を送る。親が終わった後も、残った子孫を止めるために呼べる。"""
    with suppress(OSError):
        if os.name == "nt":
            process.kill()
        else:
            os.killpg(process.pid, signal.SIGKILL)
