from __future__ import annotations

import io
import sys
from pathlib import Path

from automation.runner import RunResult, relay, save_log


class _Stream:
    def __init__(self) -> None:
        self.buffer = io.BytesIO()


def test_relay_writes_bytes_to_matching_streams(monkeypatch) -> None:
    stdout, stderr = _Stream(), _Stream()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    relay(RunResult(returncode=0, stdout=bytes([255]), stderr=bytes([254])))
    assert stdout.buffer.getvalue() == bytes([255])
    assert stderr.buffer.getvalue() == bytes([254])


def test_relay_ignores_missing_streams(monkeypatch) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    relay(RunResult(returncode=0, stdout=b"out", stderr=b"err"))


def test_save_log_keeps_only_output_for_completed_command(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "run.log"
    save_log(RunResult(returncode=3, stdout=b"out", stderr=b"err"), path, "exited with 3")
    assert path.read_bytes() == b"outerr"


def test_save_log_appends_detail_for_timeout_and_launch_error(tmp_path: Path) -> None:
    timeout = tmp_path / "timeout.log"
    save_log(RunResult(stdout=b"partial", timed_out=True), timeout, "タイムアウト")
    assert timeout.read_bytes() == b"partial\n" + "タイムアウト".encode() + b"\n"

    launch = tmp_path / "launch.log"
    save_log(RunResult(launch_error=OSError("missing")), launch, "launch failed")
    assert launch.read_bytes() == b"\nlaunch failed\n"
