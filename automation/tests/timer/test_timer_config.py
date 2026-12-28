from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from automation.triggers.timer.config import load_config


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_load_config_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "jobs.yaml")


def test_load_config_empty_file_has_no_jobs(tmp_path: Path) -> None:
    config = load_config(write(tmp_path / "jobs.yaml", ""))
    assert config.jobs == []


def test_load_config_parses_daily_job(tmp_path: Path) -> None:
    config = load_config(
        write(
            tmp_path / "jobs.yaml",
            """
            jobs:
              - name: my-job
                command: [python, -c, pass]
                schedule:
                  type: daily
                  time: "09:00"
            """,
        )
    )
    assert len(config.jobs) == 1
    job = config.jobs[0]
    assert job.name == "my-job"
    assert job.enabled is True
    assert job.command == ["python", "-c", "pass"]
    assert job.schedule.type == "daily"
    assert job.schedule.time == "09:00"


def test_load_config_parses_weekly_job(tmp_path: Path) -> None:
    config = load_config(
        write(
            tmp_path / "jobs.yaml",
            """
            jobs:
              - name: my-job
                command: [python]
                schedule:
                  type: weekly
                  time: "22:30"
                  days: [mon, WED]
            """,
        )
    )
    assert config.jobs[0].schedule.days == ["mon", "WED"]


def test_load_config_parses_interval_job(tmp_path: Path) -> None:
    config = load_config(
        write(
            tmp_path / "jobs.yaml",
            """
            jobs:
              - name: my-job
                command: [python]
                schedule:
                  type: interval
                  minutes: 15
            """,
        )
    )
    assert config.jobs[0].schedule.minutes == 15


INVALID_SCHEDULES = [
    pytest.param({"type": "daily"}, id="daily-missing-time"),
    pytest.param({"type": "daily", "time": "9:00"}, id="daily-non-24h-time"),
    pytest.param({"type": "daily", "time": "09:00", "minutes": 5}, id="daily-forbids-minutes"),
    pytest.param({"type": "weekly", "time": "09:00"}, id="weekly-missing-days"),
    pytest.param({"type": "weekly", "time": "09:00", "days": ["XXX"]}, id="weekly-unknown-day"),
    pytest.param({"type": "interval"}, id="interval-missing-minutes"),
    pytest.param({"type": "interval", "minutes": 0}, id="interval-non-positive-minutes"),
    pytest.param({"type": "interval", "minutes": 5, "time": "09:00"}, id="interval-forbids-time"),
]


@pytest.mark.parametrize("schedule", INVALID_SCHEDULES)
def test_load_config_rejects_invalid_schedule(tmp_path: Path, schedule: dict) -> None:
    data = {"jobs": [{"name": "my-job", "command": ["python"], "schedule": schedule}]}
    path = write(tmp_path / "jobs.yaml", yaml.safe_dump(data))
    with pytest.raises(ValidationError):
        load_config(path)


def test_load_config_rejects_name_with_path_separator(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        load_config(
            write(
                tmp_path / "jobs.yaml",
                """
                jobs:
                  - name: bad/name
                    command: [python]
                    schedule:
                      type: daily
                      time: "09:00"
                """,
            )
        )


def test_load_config_rejects_duplicate_names(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        load_config(
            write(
                tmp_path / "jobs.yaml",
                """
                jobs:
                  - name: dup
                    command: [python]
                    schedule:
                      type: daily
                      time: "09:00"
                  - name: dup
                    command: [python]
                    schedule:
                      type: interval
                      minutes: 5
                """,
            )
        )


def test_load_config_parses_example() -> None:
    config = load_config(Path(__file__).resolve().parents[2] / "config/timer.example.yaml")
    assert config.jobs
    assert not any(job.enabled for job in config.jobs)
    assert config.history_dir == Path(__file__).resolve().parents[2] / "config/data/timer"
    assert config.extra_path == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"command": []},
        {"command": [""]},
        {"command": [{"trigger": "job_name"}]},
        {"command": ["python", {"trigger": "scheduled_at"}]},
        {"command": ["python", {"trigger": "job_name", "typo": True}]},
        {"command": ["python", "with\x00nul"]},
        {"command": ["python"], "args": []},
        {"command": ["python"], "script": "legacy.ps1"},
        {"script": "legacy.ps1"},
        {"command": ["python"], "timeout_seconds": 0},
        {"command": ["python"], "timeout_seconds": float("inf")},
        {},
    ],
)
def test_load_config_rejects_invalid_command(tmp_path: Path, overrides: dict) -> None:
    job = {"name": "job", "schedule": {"type": "daily", "time": "09:00"}, **overrides}
    path = write(tmp_path / "jobs.yaml", yaml.safe_dump({"jobs": [job]}))
    with pytest.raises(ValidationError):
        load_config(path)


def test_load_config_resolves_history_settings_from_config_directory(tmp_path: Path) -> None:
    default = load_config(write(tmp_path / "jobs.yaml", ""))
    assert default.history_dir == tmp_path.resolve() / "timer-history"
    assert default.keep_runs == 100

    text = "history_dir: ../data/timer\nkeep_runs: 5\n"
    config = load_config(write(tmp_path / "jobs.yaml", text))
    assert config.history_dir == tmp_path.resolve().parent / "data/timer"
    assert config.keep_runs == 5
    assert not config.history_dir.exists()


@pytest.mark.parametrize("text", ["keep_runs: 0", "keep_runs: true", "history_dir: ''"])
def test_load_config_rejects_invalid_history_settings(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValidationError):
        load_config(write(tmp_path / "jobs.yaml", text))


def test_load_config_parses_on_change_with_default_timeout(tmp_path: Path) -> None:
    assert load_config(write(tmp_path / "jobs.yaml", "")).on_change is None

    names = ["job_name", "started_at", "event", "result", "exit_code", "log_file"]
    command = ["notify", *({"trigger": name} for name in names)]
    path = write(tmp_path / "jobs.yaml", yaml.safe_dump({"on_change": {"command": command}}))
    on_change = load_config(path).on_change
    assert [argument.trigger for argument in on_change.command[1:]] == names
    assert on_change.timeout_seconds == 60


@pytest.mark.parametrize(
    "on_change",
    [
        {},
        {"command": []},
        {"command": ["notify", {"trigger": "label"}]},
        {"command": ["notify"], "timeout_seconds": None},
        {"command": ["notify"], "timeout_seconds": 0},
        {"command": ["notify"], "event": "failure"},
    ],
)
def test_load_config_rejects_invalid_on_change(tmp_path: Path, on_change: dict) -> None:
    with pytest.raises(ValidationError):
        load_config(write(tmp_path / "jobs.yaml", yaml.safe_dump({"on_change": on_change})))


def test_job_command_cannot_use_on_change_values(tmp_path: Path) -> None:
    job = {
        "name": "job",
        "command": ["python", {"trigger": "event"}],
        "schedule": {"type": "interval", "minutes": 5},
    }
    with pytest.raises(ValidationError):
        load_config(write(tmp_path / "jobs.yaml", yaml.safe_dump({"jobs": [job]})))


def test_load_config_expands_home_in_extra_path(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    text = yaml.safe_dump({"extra_path": ["~/.local/bin", str(tmp_path / "bin")]})
    config = load_config(write(tmp_path / "jobs.yaml", text))
    assert config.extra_path == [tmp_path / ".local/bin", tmp_path / "bin"]


@pytest.mark.parametrize(
    "value", ["bin", "~/bin", ["bin"], ["../bin"], [""], ["~/a" + os.pathsep + "b"]]
)
def test_load_config_rejects_invalid_extra_path(tmp_path: Path, value: object) -> None:
    path = write(tmp_path / "jobs.yaml", yaml.safe_dump({"extra_path": value}))
    with pytest.raises(ValidationError):
        load_config(path)
