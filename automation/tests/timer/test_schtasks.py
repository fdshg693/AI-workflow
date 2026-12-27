from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from automation.triggers.timer.backends import Change, Registered
from automation.triggers.timer.backends.schtasks import (
    ScheduledTasks,
    build_run_command,
    create_or_update_task,
    delete_task,
    list_registered_names,
    task_path,
)
from automation.triggers.timer.config import Schedule, TimerJob

CONFIG = Path("C:/config/timer.yaml")


def make_job(**overrides) -> TimerJob:
    defaults = dict(
        name="my-job",
        command=["child.exe"],
        schedule=Schedule(type="daily", time="09:00"),
    )
    defaults.update(overrides)
    return TimerJob(**defaults)


def test_task_path_uses_automation_folder() -> None:
    assert task_path("my-job") == "\\Automation\\my-job"


class FakeCompletedProcess:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_create_or_update_task_builds_schtasks_create_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return FakeCompletedProcess(returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    create_or_update_task(make_job(), CONFIG)

    cmd = captured["cmd"]
    assert cmd[:2] == ["schtasks", "/Create"]
    assert "/TN" in cmd and "\\Automation\\my-job" in cmd
    assert "/F" in cmd
    assert "/SC" in cmd and "DAILY" in cmd


def test_create_or_update_task_raises_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kw: FakeCompletedProcess(returncode=1, stderr="boom")
    )
    with pytest.raises(RuntimeError, match="boom"):
        create_or_update_task(make_job(), CONFIG)


def test_delete_task_raises_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kw: FakeCompletedProcess(returncode=1, stderr="nope")
    )
    with pytest.raises(RuntimeError, match="nope"):
        delete_task("my-job")


def test_list_registered_names_filters_by_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    csv_output = (
        '"\\Automation\\job-a","2026-07-27 09:00:00","Ready"\r\n'
        '"\\AI-Schedule\\job-b","N/A","Ready"\r\n'
        '"\\Automation\\job-c","N/A","Disabled"\r\n'
    )
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kw: FakeCompletedProcess(returncode=0, stdout=csv_output)
    )
    assert list_registered_names() == ["job-a", "job-c"]


def test_list_registered_names_raises_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, **kw: FakeCompletedProcess(returncode=1, stderr="denied")
    )
    with pytest.raises(RuntimeError, match="denied"):
        list_registered_names()


@pytest.mark.parametrize(
    ("schedule", "expected"),
    [
        (Schedule(type="daily", time="08:20"), ["/SC", "DAILY", "/ST", "08:20"]),
        (
            Schedule(type="weekly", days=["mon", "fri"], time="18:45"),
            ["/SC", "WEEKLY", "/D", "MON,FRI", "/ST", "18:45"],
        ),
        (Schedule(type="interval", minutes=15), ["/SC", "MINUTE", "/MO", "15"]),
    ],
)
def test_command_task_registers_absolute_entry_and_config_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, schedule: Schedule, expected: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    config = Path("設定 フォルダ/jobs.yaml")
    executable = tmp_path / "仮想 環境" / "python.exe"
    monkeypatch.setattr(sys, "executable", str(executable))
    job = TimerJob(name="日本語 ジョブ", command=["child.exe", 'arg "引用符"'], schedule=schedule)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return FakeCompletedProcess()

    monkeypatch.setattr(subprocess, "run", fake_run)
    create_or_update_task(job, config)

    assert calls == [
        [
            "schtasks",
            "/Create",
            "/TN",
            "\\Automation\\日本語 ジョブ",
            "/TR",
            f'"{executable}" -I -m automation.cli timer run --scheduled -- "{config.resolve()}" "日本語 ジョブ"',
            *expected,
            "/F",
        ]
    ]


@pytest.mark.skipif(os.name != "nt", reason="Windows のコマンドラインを CreateProcess に渡す")
def test_registered_action_starts_cli_with_windows_quoting(tmp_path: Path) -> None:
    name = "日本語 ジョブ"
    config = tmp_path / "設定 ファイル.yaml"
    job = TimerJob(
        name=name,
        command=[sys.executable, "-c", "import sys; print(repr(sys.argv[1]))", 'arg "引用符"'],
        schedule=Schedule(type="daily", time="08:20"),
    )
    config.write_text(
        yaml.safe_dump({"jobs": [job.model_dump(mode="json", exclude_unset=True)]}),
        encoding="utf-8",
    )
    result = subprocess.run(
        build_run_command(job, config),
        cwd=tmp_path,
        capture_output=True,
        check=True,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert result.stdout.decode().strip() == repr('arg "引用符"')


def test_backend_reports_tasks_without_definitions_and_applies_changes(monkeypatch) -> None:
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return FakeCompletedProcess(stdout='"\\Automation\\job","N/A","Ready"\r\n')

    monkeypatch.setattr(subprocess, "run", fake_run)
    backend = ScheduledTasks()
    assert backend.registrations() == {"job": Registered("registered")}
    definition = backend.definition(make_job(), CONFIG)
    backend.apply(Change("update", "my-job"), definition, Registered("registered"))
    backend.apply(Change("delete", "job"), None, Registered("registered"))
    assert calls[1:] == [definition, ["schtasks", "/Delete", "/TN", "\\Automation\\job", "/F"]]
