from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from ai_schedule.runner import TriggerArgument, resolve_argv, run_command


def test_resolve_argv_replaces_only_explicit_references() -> None:
    command = ["python", "{job_name}", TriggerArgument(trigger="job_name")]
    value = '名前 "そのまま" & echo'
    assert resolve_argv(command, {"job_name": value}) == ["python", "{job_name}", value]


@pytest.mark.parametrize(
    ("trigger", "message"), [({}, "未定義"), ({"key": None}, "値がありません")]
)
def test_resolve_argv_rejects_unavailable_trigger_values(trigger, message) -> None:
    with pytest.raises(ValueError, match=message):
        resolve_argv(["python", TriggerArgument(trigger="key")], trigger)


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
