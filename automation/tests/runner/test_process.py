from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from automation.runner import run_command


def test_run_command_returns_binary_output_and_exit_code() -> None:
    result = run_command(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(bytes([255])); "
            "sys.stderr.buffer.write(bytes([254])); sys.exit(7)",
        ]
    )
    assert result.returncode == 7
    assert result.stdout == bytes([255])
    assert result.stderr == bytes([254])
    assert not result.timed_out
    assert result.launch_error is None


def test_run_command_reports_launch_error(tmp_path: Path) -> None:
    result = run_command([str(tmp_path / "missing.exe")])
    assert isinstance(result.launch_error, OSError)
    assert result.returncode is None
    assert not result.timed_out


def test_run_command_times_out_and_terminates_wrapper_child(tmp_path: Path) -> None:
    marker = tmp_path / "終了後に書かれるはずのファイル"
    child = (
        "import pathlib, sys, time; "
        "sys.stdout.buffer.write(bytes([255])); sys.stdout.flush(); "
        "time.sleep(3); pathlib.Path(sys.argv[1]).touch()"
    )
    wrapper = (
        "import subprocess, sys; "
        "sys.stderr.buffer.write(bytes([254])); sys.stderr.flush(); "
        "subprocess.run([sys.executable, '-c', sys.argv[1], sys.argv[2]])"
    )
    started = time.monotonic()
    result = run_command([sys.executable, "-c", wrapper, child, str(marker)], timeout_seconds=1.5)
    assert result.timed_out
    assert result.returncode is None
    assert result.launch_error is None
    assert result.stdout == bytes([255])
    assert result.stderr == bytes([254])
    time.sleep(max(0, started + 4 - time.monotonic()))
    assert not marker.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups required")
def test_launch_agent_sigterm_kills_child_and_grandchild(tmp_path: Path) -> None:
    ready = tmp_path / "grandchild-ready"
    marker = tmp_path / "grandchild-survived"
    grandchild = (
        "import pathlib, sys, time; pathlib.Path(sys.argv[1]).touch(); "
        "time.sleep(2); pathlib.Path(sys.argv[2]).touch()"
    )
    child = (
        "import subprocess, sys; subprocess.run([sys.executable, '-c', *sys.argv[1:]], check=True)"
    )
    runner = (
        "import sys; from automation.runner import run_command; "
        "result = run_command([sys.executable, '-c', *sys.argv[1:]], handle_sigterm=True); "
        "assert result.stopped and not result.timed_out and result.launch_error is None; "
        "sys.exit(128 - result.returncode)"
    )
    with subprocess.Popen(
        [sys.executable, "-c", runner, child, grandchild, str(ready), str(marker)]
    ) as process:
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert ready.exists(), "grandchild did not start"
            started = time.monotonic()
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=5) == 128 + signal.SIGTERM
            time.sleep(max(0, started + 2.2 - time.monotonic()))
            assert not marker.exists()
        finally:
            if process.poll() is None:
                process.kill()


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups required")
def test_launch_agent_sigterm_during_popen_reaps_child(monkeypatch) -> None:
    previous = signal.getsignal(signal.SIGTERM)
    popen = subprocess.Popen
    children = []

    def interrupt_before_returning_pid(*args, **kwargs):
        child = popen(*args, **kwargs)
        children.append(child)
        os.kill(os.getpid(), signal.SIGTERM)
        return child

    monkeypatch.setattr(subprocess, "Popen", interrupt_before_returning_pid)
    result = run_command(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        timeout_seconds=1,
        handle_sigterm=True,
    )
    assert result.returncode == -signal.SIGTERM
    assert result.stopped
    assert not result.timed_out
    assert children[0].returncode == -signal.SIGKILL
    with pytest.raises(ChildProcessError):
        os.waitpid(children[0].pid, os.WNOHANG)
    assert signal.getsignal(signal.SIGTERM) == previous


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups required")
def test_launch_agent_preserves_timeout_result_and_restores_handler() -> None:
    previous = signal.getsignal(signal.SIGTERM)
    result = run_command(
        [sys.executable, "-c", "import time; time.sleep(3)"],
        timeout_seconds=0.1,
        handle_sigterm=True,
    )
    assert result.timed_out
    assert result.returncode is None
    assert signal.getsignal(signal.SIGTERM) == previous


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals required")
def test_child_ending_itself_with_sigterm_is_not_a_stop_request() -> None:
    result = run_command(
        [sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"],
        handle_sigterm=True,
    )
    assert result.returncode == -signal.SIGTERM
    assert not result.stopped


@pytest.mark.parametrize("path", ["/before", None])
def test_run_command_prepends_extra_path_only_while_running(monkeypatch, path: str | None) -> None:
    if path is None:
        monkeypatch.delenv("PATH")
    else:
        monkeypatch.setenv("PATH", path)
    executable = Path(sys.executable)
    result = run_command(
        [executable.name, "-c", "import os; print(os.environ['PATH'])"],
        extra_path=[executable.parent, Path("/second")],
    )
    assert result.launch_error is None
    expected = [str(executable.parent), str(Path("/second")), *([path] if path else [])]
    assert result.stdout.decode().strip().split(os.pathsep) == expected
    assert os.environ.get("PATH") == path
