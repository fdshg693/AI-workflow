"""process.py の単体テスト。孫プロセスを起動する Python の子で確かめる。"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import anyio
import pytest

from agentflow.common.process import group_options, kill_group, terminate_group

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows では直接の子だけを止める")

SLEEP = "import time; time.sleep(60)"
SPAWN = f"import subprocess, sys; print(subprocess.Popen([sys.executable, '-c', {SLEEP!r}]).pid, flush=True)"


def _gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


async def _start(code: str):
    """子を起動し、子が stdout に書いた孫の pid を返す。"""
    process = await anyio.open_process(
        [sys.executable, "-c", code], stderr=subprocess.DEVNULL, **group_options()
    )
    assert process.stdout is not None
    return process, int(await process.stdout.receive())


@posix_only
@pytest.mark.parametrize("stop", [terminate_group, kill_group])
def test_stops_child_and_grandchild(stop):
    async def main():
        process, grandchild = await _start(f"{SPAWN}; {SLEEP}")
        assert os.getpgid(process.pid) == process.pid != os.getpgid(0)
        stop(process)
        with anyio.fail_after(5):
            await process.wait()
        assert _gone(grandchild)
        await process.aclose()

    anyio.run(main)


@posix_only
def test_kill_group_after_child_exited():
    """子が先に終わっても孫を止める。グループが空になった後の呼び出しは無視する。"""

    async def main():
        process, grandchild = await _start(SPAWN)
        with anyio.fail_after(5):
            while process.returncode is None:
                await anyio.sleep(0.02)
        assert process.returncode == 0
        os.kill(grandchild, 0)  # まだ生きている
        kill_group(process)
        assert _gone(grandchild)
        kill_group(process)
        terminate_group(process)
        await process.aclose()

    anyio.run(main)
