from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from automation import cli
from automation.runner import RunResult
from automation.triggers.timer import cli as timer_cli
from automation.triggers.timer import fire as fire_module
from automation.triggers.timer import notify as notify_module
from automation.triggers.timer.config import load_config
from automation.triggers.timer.history import History

FIELDS = ["job_name", "started_at", "event", "result", "exit_code", "log_file"]
# 受け取った値を 1 行ずつ残す。fail-notify があれば、残したうえで失敗する。
NOTIFY = """
import json, pathlib, sys
with open("notified.jsonl", "a", encoding="utf-8") as stream:
    stream.write(json.dumps(sys.argv[1:]) + "\\n")
if pathlib.Path("fail-notify").exists():
    print("notify out")
    sys.exit("notify err")
"""
ON_CHANGE = {"command": [sys.executable, "-c", NOTIFY, *({"trigger": name} for name in FIELDS)]}
OK = [sys.executable, "-c", "pass"]
FAILED = [sys.executable, "-c", "print('job out'); raise SystemExit(3)"]
MISSING = ["/missing/executable"]
SLOW = [sys.executable, "-c", "import time; time.sleep(9)"]
EXIT_CODES = {"ok": 0, "failed": 3, "missing": 1, "slow": 124}
COMMANDS = {"ok": OK, "failed": FAILED, "missing": MISSING, "slow": SLOW}


class Timer:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.path = directory / "jobs.yaml"
        self.on_change: dict | None = ON_CHANGE

    def run(self, kind: str, *options: str, name: str = "job"):
        job = {
            "name": name,
            "command": COMMANDS[kind],
            "schedule": {"type": "interval", "minutes": 10},
        }
        if kind == "slow":
            job["timeout_seconds"] = 0.2
        data = {"jobs": [job]}
        if self.on_change is not None:
            data["on_change"] = self.on_change
        self.path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        argv = ["timer", "run", *options, "--", str(self.path), name]
        result = CliRunner().invoke(cli.app, argv)
        assert result.exit_code == EXIT_CODES[kind], result.output
        return result

    @property
    def notified(self) -> list[dict[str, str]]:
        path = self.directory / "notified.jsonl"
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8").splitlines()
        return [dict(zip(FIELDS, json.loads(line), strict=True)) for line in lines]

    @property
    def events(self) -> list[str]:
        return [values["event"] for values in self.notified]

    @property
    def history(self) -> History:
        config = load_config(self.path)
        return History(config.history_dir, config.keep_runs)


@pytest.fixture
def timer(tmp_path: Path) -> Timer:
    return Timer(tmp_path)


@pytest.mark.parametrize(
    ("kinds", "events"),
    [
        (["ok", "ok"], []),
        (["failed"], ["failure"]),
        (["ok", "failed", "slow", "missing"], ["failure"]),
        (["failed", "ok", "ok"], ["failure", "recovery"]),
        (["failed", "ok", "failed"], ["failure", "recovery", "failure"]),
    ],
)
def test_notifies_only_when_state_changes(timer: Timer, kinds, events) -> None:
    for kind in kinds:
        timer.run(kind)
    assert timer.events == events


@pytest.mark.parametrize(
    ("kind", "outcome"),
    [("failed", "failed"), ("slow", "timeout"), ("missing", "launch_error")],
)
def test_passes_details_of_the_run(timer: Timer, kind: str, outcome: str) -> None:
    name = '-日本語 "job"'
    timer.run(kind, name=name)
    [values] = timer.notified
    [run] = timer.history.runs(limit=20)
    assert values == {
        "job_name": name,
        "started_at": run.started_at.isoformat(),
        "event": "failure",
        "result": outcome,
        "exit_code": str(EXIT_CODES[kind]),
        "log_file": str(timer.history.log_path(run)),
    }
    assert datetime.fromisoformat(values["started_at"]).tzinfo is not None
    assert Path(values["log_file"]).is_file()


def test_jobs_are_tracked_separately(timer: Timer) -> None:
    timer.run("failed", name="a")
    timer.run("ok", name="b")
    timer.run("failed", name="b")
    assert [(v["job_name"], v["event"]) for v in timer.notified] == [
        ("a", "failure"),
        ("b", "failure"),
    ]


def test_failed_notification_is_reported_and_sent_again(timer: Timer) -> None:
    flag = timer.directory / "fail-notify"
    flag.touch()
    result = timer.run("failed")
    assert "on_change に失敗しました: 終了コード 1" in result.stderr
    assert "notify out" in result.stderr and "notify err" in result.stderr
    assert result.stdout.strip() == "job out"
    flag.unlink()
    timer.run("failed")
    timer.run("failed")
    assert timer.events == ["failure", "failure"]

    flag.touch()
    timer.run("ok")
    flag.unlink()
    timer.run("ok")
    timer.run("ok")
    assert timer.events == ["failure", "failure", "recovery", "recovery"]


@pytest.mark.parametrize(
    ("on_change", "message"),
    [
        ({"command": MISSING}, "起動エラー"),
        ({"command": SLOW, "timeout_seconds": 0.2}, "タイムアウト: 0.2 秒"),
    ],
)
def test_notification_that_cannot_finish_keeps_job_exit_code(timer, on_change, message) -> None:
    timer.on_change = on_change
    assert message in timer.run("failed").stderr
    assert timer.history.notified_state("job") is None


def test_ongoing_failure_is_notified_after_on_change_is_added(timer: Timer) -> None:
    timer.on_change = None
    timer.run("failed")
    timer.on_change = ON_CHANGE
    timer.run("failed")
    assert timer.events == ["failure"]


@pytest.mark.parametrize("before", [[], ["failed"]])
def test_stopped_run_is_ignored(timer: Timer, monkeypatch, before) -> None:
    for kind in before:
        timer.run(kind)
    stopped = RunResult(returncode=-15, stopped=True)
    with monkeypatch.context() as patch:
        patch.setattr(fire_module, "run_command", lambda *args, **kwargs: stopped)
        patch.setitem(EXIT_CODES, "ok", 143)
        timer.run("ok")
    assert timer.events == ["failure"] * len(before)
    timer.run("ok")
    assert timer.events == ["failure", "recovery"] * len(before)


def test_unwritable_history_notifies_every_failure_only(timer: Timer) -> None:
    (timer.directory / "timer-history").write_text("not a directory")
    timer.run("failed")
    timer.run("ok")
    timer.run("failed")
    assert timer.events == ["failure", "failure"]
    assert {values["log_file"] for values in timer.notified} == {""}


def test_history_failing_after_start_notifies_every_failure_only(timer: Timer, monkeypatch) -> None:
    timer.run("failed")

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(History, "finish", fail)
    timer.run("failed")
    timer.run("ok")
    assert timer.events == ["failure", "failure"]
    assert timer.notified[1]["log_file"] == ""


def test_unreadable_state_notifies_failure(timer: Timer, monkeypatch) -> None:
    timer.run("failed")

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(History, "notified_state", fail)
    assert "最後に知らせた状態を読めません" in timer.run("failed").stderr
    timer.run("ok")
    assert timer.events == ["failure", "failure"]


@pytest.mark.parametrize(
    ("platform", "options", "expected"),
    [("Darwin", ["--launch-agent"], True), ("Darwin", [], False)],
)
def test_stop_request_during_notification_leaves_state_unsent(
    timer: Timer, monkeypatch, platform, options, expected
) -> None:
    monkeypatch.setattr(timer_cli, "system", lambda: platform)
    handled = []

    def run_command(argv, *, cwd, timeout_seconds, handle_sigterm, extra_path=()):
        handled.append(handle_sigterm)
        return RunResult(returncode=-15, stopped=True)

    monkeypatch.setattr(notify_module, "run_command", run_command)
    assert "停止要求により中断" in timer.run("failed", *options).stderr
    assert handled == [expected]
    assert timer.history.notified_state("job") is None


def test_edit_during_the_run_does_not_change_the_notification(timer: Timer, monkeypatch) -> None:
    real = fire_module.run_command

    def edit_then_run(*args, **kwargs):
        timer.path.write_text("on_change: broken", encoding="utf-8")
        return real(*args, **kwargs)

    monkeypatch.setattr(fire_module, "run_command", edit_then_run)
    timer.run("failed")
    assert timer.events == ["failure"]


def test_job_and_on_change_get_extra_path_first(tmp_path: Path) -> None:
    script = (
        "import os, sys; print(sys.argv[1], os.environ['PATH'].split(os.pathsep)[0]); sys.exit(3)"
    )
    job = {
        "name": "job",
        "command": [sys.executable, "-c", script, "job"],
        "schedule": {"type": "interval", "minutes": 10},
    }
    config = tmp_path / "jobs.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "extra_path": [str(tmp_path / "bin")],
                "on_change": {"command": [sys.executable, "-c", script, "notify"]},
                "jobs": [job],
            }
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(cli.app, ["timer", "run", str(config), "job"])
    assert result.exit_code == 3
    assert f"job {tmp_path / 'bin'}" in result.output
    assert f"notify {tmp_path / 'bin'}" in result.output
