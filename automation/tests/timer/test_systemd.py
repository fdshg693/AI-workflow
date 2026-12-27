from __future__ import annotations

import subprocess
import sys
from collections import deque
from pathlib import Path

import pytest

from automation.triggers.timer import sync as timer_sync
from automation.triggers.timer.backends import Change
from automation.triggers.timer.backends import systemd
from automation.triggers.timer.config import Schedule, TimerJob

pytestmark = pytest.mark.skipif(
    not hasattr(systemd.os, "geteuid"), reason="systemd adapter uses POSIX files"
)


def job(name="job", *, enabled=True, **schedule) -> TimerJob:
    return TimerJob(
        name=name,
        enabled=enabled,
        command=["/usr/bin/true"],
        schedule=Schedule(**(schedule or {"type": "daily", "time": "09:05"})),
    )


def sync(timers, jobs, config, *, dry_run=False) -> list[Change]:
    outcomes = timer_sync.sync(timers, jobs, config, dry_run=dry_run)
    assert all(outcome.error is None for outcome in outcomes)
    return [outcome.change for outcome in outcomes]


def registrations(timers) -> dict[str, str]:
    return {name: registered.status for name, registered in timers.registrations().items()}


class FakeSystemctl:
    """ユニットファイルの読み込み（daemon-reload 時の内容）と有効・起動状態だけを真似る。"""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.calls = []
        self.snapshot: dict[str, str] = {}
        self.enabled: set[str] = set()
        self.running: set[str] = set()
        self.foreign: dict[str, str] = {}
        self.replies = {}

    def disk(self, unit):
        path = self.directory / unit
        return path.read_text() if path.is_file() else None

    def state(self, unit):
        if unit in self.foreign:
            return {"LoadState": "loaded", "FragmentPath": self.foreign[unit]}
        if unit not in self.snapshot:
            return {"LoadState": "not-found", "FragmentPath": "", "NeedDaemonReload": "no"}
        timer = unit.endswith(".timer")
        return {
            "LoadState": "loaded",
            "ActiveState": "active" if unit in self.enabled or unit in self.running else "inactive",
            "UnitFileState": ("enabled" if unit in self.enabled else "disabled")
            if timer
            else "static",
            "FragmentPath": str(self.directory / unit),
            "NeedDaemonReload": "no" if self.disk(unit) == self.snapshot[unit] else "yes",
        }

    def __call__(self, args, **kwargs):
        assert args[:2] == ["systemctl", "--user"]
        assert kwargs["timeout"] > 0
        command = tuple(args[2:])
        self.calls.append(command)
        status, stdout = 0, ""
        replies = self.replies.get(command)
        if replies:
            status, stdout = replies.popleft()
        elif command == ("show", "-p", "Version"):
            stdout = "Version=255\n"
        elif command[0] == "show":
            blocks = [
                "\n".join(f"{k}={v}" for k, v in self.state(unit).items()) for unit in command[1:3]
            ]
            stdout = "\n\n".join(blocks) + "\n"
        elif command == ("daemon-reload",):
            self.snapshot = {
                path.name: path.read_text()
                for path in self.directory.glob(systemd.UNIT_PREFIX + "*")
            }
        elif command[:2] == ("enable", "--now"):
            assert command[2] in self.snapshot
            assert self.disk(command[2]) == self.snapshot[command[2]]
            self.enabled.add(command[2])
        elif command[:2] == ("disable", "--now"):
            if self.disk(command[2]) is None:
                status = 1
            self.enabled.discard(command[2])
        elif command[0] == "stop":
            if self.disk(command[1]) is None and command[1] not in self.snapshot:
                status = 5
            self.running.discard(command[1])
        elif command[0] == "reset-failed":
            status = 1
        else:
            pytest.fail(f"unexpected systemctl call: {command}")
        return subprocess.CompletedProcess(args, status, stdout, "")


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    home = tmp_path / "日本語 home"
    fake = FakeSystemctl(home / ".config" / "systemd" / "user")
    monkeypatch.setattr(systemd.subprocess, "run", fake)
    monkeypatch.setattr(systemd.os, "geteuid", lambda: 1000)
    timers = systemd.SystemdUserTimers(home)
    return timers, fake, tmp_path / '設定 & " jobs.yaml'


def unit(name):
    return systemd.unit_name(name)


@pytest.mark.parametrize(
    ("schedule", "trigger"),
    [
        ({"type": "daily", "time": "09:05"}, "OnCalendar=*-*-* 09:05:00\nPersistent=true\n"),
        (
            {"type": "weekly", "time": "22:30", "days": ["sat", "SUN", "mon", "Sat"]},
            "OnCalendar=Sun,Mon,Sat *-*-* 22:30:00\nPersistent=true\n",
        ),
        ({"type": "interval", "minutes": 3}, "OnActiveSec=3min\nOnUnitActiveSec=3min\n"),
    ],
)
def test_build_units(adapter, schedule, trigger):
    _, _, config = adapter
    service, timer = systemd.build_units(job("job", **schedule), config)
    assert timer == f"[Timer]\n{trigger}AccuracySec=1s\n\n[Install]\nWantedBy=timers.target\n"
    assert service.startswith(
        "[Service]\nType=oneshot\nEnvironment=PATH=/usr/bin:/bin:/usr/sbin:/sbin\n"
        "Environment=AUTOMATION_TIMER_SCHEDULED=1\nExecStart="
    )
    assert "job\n" not in service.split("ExecStart=")[0]


def test_exec_start_round_trips_special_characters(adapter, monkeypatch, tmp_path):
    _, _, _ = adapter
    executable = tmp_path / "venv 100% $bin" / "python"
    monkeypatch.setattr(sys, "executable", str(executable))
    config = tmp_path / 'dir "q" \\ $HOME %h' / "jobs.yaml"
    name = '-週 次 100% $HOME "q" ;@'
    service, _ = systemd.build_units(job(name), config)
    line = next(line for line in service.split("\n") if line.startswith("ExecStart="))
    assert "100%%" in line and "$$HOME" in line and '\\"q\\"' in line and "\\\\ $$HOME %%h" in line
    assert systemd._exec_argv(service) == [
        str(executable),
        "-I",
        "-m",
        "automation.cli",
        "timer",
        "run",
        "--",
        str(config.resolve()),
        name,
    ]


@pytest.mark.parametrize("name", ["a\nExecStartPre=true", "tab\there", "cr\r"])
def test_control_characters_in_name_are_rejected(adapter, name):
    timers, fake, config = adapter
    with pytest.raises(systemd.SystemdError, match="制御文字"):
        timers.definition(job(name), config)


def test_interval_out_of_range_is_rejected(adapter):
    timers, _, config = adapter
    item = job(type="interval", minutes=systemd._MAX_INTERVAL_MINUTES + 1)
    with pytest.raises(systemd.SystemdError, match="interval"):
        timers.definition(item, config)


def test_create_unchanged_update_and_delete(adapter):
    timers, fake, config = adapter
    name = "-日本語 job"
    item = job(name)
    u = unit(name)
    assert sync(timers, [item], config, dry_run=True) == [Change("create", name)]
    assert not fake.directory.exists()
    assert sync(timers, [item], config) == [Change("create", name)]
    assert fake.calls[-3:] == [
        ("daemon-reload",),
        ("show", f"{u}.timer", f"{u}.service", "-p", systemd._PROPERTIES),
        ("enable", "--now", f"{u}.timer"),
    ]
    assert registrations(timers) == {name: "loaded"}
    assert f"{u}.timer" in fake.enabled

    other = fake.directory / "unrelated.service"
    other.write_text("unrelated")
    fake.calls.clear()
    assert sync(timers, [item], config) == []
    assert all(call[0] == "show" for call in fake.calls)

    moved = config.with_name("moved.yaml")
    service_path = fake.directory / f"{u}.service"
    previous = service_path.read_text()
    assert sync(timers, [item], moved, dry_run=True) == [Change("update", name)]
    assert service_path.read_text() == previous
    fake.running.add(f"{u}.service")
    fake.calls.clear()
    assert sync(timers, [item], moved) == [Change("update", name)]
    assert systemd._exec_argv(service_path.read_text())[-2] == str(moved.resolve())
    assert (
        fake.calls.index(("disable", "--now", f"{u}.timer"))
        < fake.calls.index(("stop", f"{u}.service"))
        < fake.calls.index(("daemon-reload",))
    )
    assert f"{u}.service" not in fake.running
    assert registrations(timers) == {name: "loaded"}

    stamp = timers.stamp_dir / f"stamp-{u}.timer"
    stamp.parent.mkdir(parents=True)
    stamp.write_text("")
    fake.calls.clear()
    assert sync(timers, [job(name, enabled=False)], moved) == [Change("delete", name)]
    assert registrations(timers) == {}
    assert not stamp.exists()
    assert other.read_text() == "unrelated"
    assert fake.calls[-2:] == [("daemon-reload",), ("reset-failed", f"{u}.service")]
    assert fake.snapshot == {}


def test_disabled_timer_is_repaired(adapter):
    timers, fake, config = adapter
    item = job()
    sync(timers, [item], config)
    fake.enabled.clear()
    assert registrations(timers) == {item.name: "unloaded"}
    assert sync(timers, [item], config) == [Change("repair", item.name)]
    assert registrations(timers) == {item.name: "loaded"}


def test_need_daemon_reload_is_repaired(adapter):
    timers, fake, config = adapter
    item = job()
    sync(timers, [item], config)
    u = unit(item.name)
    fake.snapshot[f"{u}.timer"] = "stale"
    assert registrations(timers) == {item.name: "unloaded"}
    fake.calls.clear()
    assert sync(timers, [item], config) == [Change("repair", item.name)]
    assert ("daemon-reload",) in fake.calls
    assert registrations(timers) == {item.name: "loaded"}


def test_service_only_state_is_repaired(adapter):
    timers, fake, config = adapter
    item = job()
    u = unit(item.name)
    timer_path = fake.directory / f"{u}.timer"
    fake.replies[("enable", "--now", f"{u}.timer")] = deque([(1, "")])
    with pytest.raises(systemd.SystemdError, match="enable --now.*終了コード 1"):
        sync(timers, [item], config)
    timer_path.unlink()
    assert registrations(timers) == {item.name: "unloaded"}
    assert sync(timers, [item], config) == [Change("repair", item.name)]
    assert timer_path.is_file()
    assert registrations(timers) == {item.name: "loaded"}


def test_service_only_state_is_deleted(adapter):
    timers, fake, config = adapter
    item = job()
    sync(timers, [item], config)
    u = unit(item.name)
    (fake.directory / f"{u}.timer").unlink()
    fake.calls.clear()
    assert sync(timers, [], config) == [Change("delete", item.name)]
    assert ("disable", "--now", f"{u}.timer") not in fake.calls
    assert registrations(timers) == {}


@pytest.mark.parametrize(
    "setup",
    [
        "timer-only",
        "hash-mismatch",
        "bad-exec",
        "bad-name",
        "symlink",
    ],
)
def test_unmanaged_files_are_rejected(adapter, setup):
    timers, fake, config = adapter
    fake.directory.mkdir(parents=True)
    item = job("job")
    service, timer = timers.definition(item, config)
    u = unit("other")
    if setup == "timer-only":
        (fake.directory / f"{u}.timer").write_text(timer)
    elif setup == "hash-mismatch":
        (fake.directory / f"{u}.service").write_text(service)
    elif setup == "bad-exec":
        (fake.directory / f"{u}.service").write_text("[Service]\nExecStart=/bin/true\n")
    elif setup == "bad-name":
        (fake.directory / f"{systemd.UNIT_PREFIX}x.service").write_text(service)
    else:
        target = fake.directory / "real.service"
        target.write_text(service)
        (fake.directory / f"{unit('job')}.service").symlink_to(target)
    with pytest.raises(systemd.SystemdError):
        timers.registrations()
    with pytest.raises(systemd.SystemdError):
        sync(timers, [item], config)


def test_foreign_unit_with_same_name_is_rejected(adapter):
    timers, fake, config = adapter
    item = job()
    fake.foreign[f"{unit(item.name)}.service"] = f"/etc/systemd/user/{unit(item.name)}.service"
    with pytest.raises(systemd.SystemdError, match="管理外の同名ユニット"):
        sync(timers, [item], config, dry_run=True)
    assert not fake.directory.exists()


def test_connection_failure_explains_wsl(tmp_path, monkeypatch):
    def run(args, **kwargs):
        return subprocess.CompletedProcess(
            args, 1, "", "Failed to connect to bus: No medium found\n"
        )

    monkeypatch.setattr(systemd.subprocess, "run", run)
    monkeypatch.setattr(systemd.os, "geteuid", lambda: 1000)
    with pytest.raises(systemd.SystemdError, match="Failed to connect to bus.*systemd=true"):
        systemd.SystemdUserTimers(tmp_path)


def test_root_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(systemd.os, "geteuid", lambda: 0)
    with pytest.raises(systemd.SystemdError, match="root"):
        systemd.SystemdUserTimers(tmp_path)
