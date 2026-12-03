from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from pathlib import Path

import pytest

from automation.triggers.timer import sync as timer_sync
from automation.triggers.timer.backends import Change
from automation.triggers.timer.backends import launchd as macos
from automation.triggers.timer.config import Schedule, TimerJob

pytestmark = pytest.mark.skipif(os.name != "posix", reason="launchctl adapter uses POSIX files")


def job(name="job", *, enabled=True, **schedule) -> TimerJob:
    return TimerJob(
        name=name,
        enabled=enabled,
        command=["/usr/bin/true"],
        schedule=Schedule(**(schedule or {"type": "daily", "time": "09:05"})),
    )


def sync(agents, jobs, config, *, dry_run=False) -> list[Change]:
    outcomes = timer_sync.sync(agents, jobs, config, dry_run=dry_run)
    assert all(outcome.error is None for outcome in outcomes)
    return [outcome.change for outcome in outcomes]


def registrations(agents) -> dict[str, str]:
    return {name: registered.status for name, registered in agents.registrations().items()}


class FakeLaunchctl:
    def __init__(self, agents: macos.LaunchAgents) -> None:
        self.agents = agents
        self.calls = []
        self.loaded = {}
        self.replies = {}
        self.before_call = lambda _: None

    def target(self, name):
        return f"{self.agents.domain}/{macos.agent_label(name)}"

    def path(self, name):
        return self.agents.directory / f"{macos.agent_label(name)}.plist"

    def __call__(self, args, **kwargs):
        assert args[0] == "/bin/launchctl"
        assert kwargs["timeout"] > 0
        command = tuple(args[1:])
        self.calls.append(command)
        self.before_call(command)
        operation, target, *rest = command
        status, stdout = 0, ""
        replies = self.replies.get(command)
        if replies:
            reply = replies.popleft()
            if isinstance(reply, Exception):
                raise reply
            status, stdout = reply
        elif operation == "print":
            if target != self.agents.domain:
                if target in self.loaded:
                    stdout = service_output(target, self.loaded[target])
                else:
                    status = 113
        elif operation == "bootstrap":
            path = Path(rest[0])
            plist = plistlib.loads(path.read_bytes())
            assert self.agents.log_dir.is_dir()
            assert path.stat().st_mode & 0o022 == 0
            service = f"{target}/{plist['Label']}"
            assert service not in self.loaded
            self.loaded[service] = path
        elif operation == "bootout":
            del self.loaded[target]
        else:
            pytest.fail(f"unexpected launchctl operation: {command}")
        return subprocess.CompletedProcess(args, status, stdout, "secret environment data")


def service_output(target, path):
    return f"{target} = {{\n\tpath = {path}\n\tdefault environment = {{\n\t\tpath = ignored\n\t}}\n}}\n"


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    agents = macos.LaunchAgents(tmp_path / "日本語 home")
    launchctl = FakeLaunchctl(agents)
    monkeypatch.setattr(macos.subprocess, "run", launchctl)
    return agents, launchctl, tmp_path / '設定 & " jobs.yaml'


@pytest.mark.parametrize(
    ("schedule", "key", "value"),
    [
        ({"type": "daily", "time": "09:05"}, "StartCalendarInterval", {"Hour": 9, "Minute": 5}),
        (
            {"type": "weekly", "time": "22:30", "days": ["sat", "SUN", "mon", "Sat"]},
            "StartCalendarInterval",
            [
                {"Hour": 22, "Minute": 30, "Weekday": 0},
                {"Hour": 22, "Minute": 30, "Weekday": 1},
                {"Hour": 22, "Minute": 30, "Weekday": 6},
            ],
        ),
        ({"type": "interval", "minutes": 3}, "StartInterval", 180),
        ({"type": "interval", "minutes": (2**32 - 1) // 60}, "StartInterval", 4_294_967_280),
    ],
)
def test_build_plist(adapter, monkeypatch, tmp_path, schedule, key, value):
    agents, launchctl, config = adapter
    executable = tmp_path / "venv bin" / "python"
    executable.parent.mkdir()
    executable.symlink_to(sys.executable)
    monkeypatch.setattr(sys, "executable", str(executable))
    name = '-週 次 < & "job"'
    contents = macos.build_plist(job(name, **schedule), config, agents.log_dir)
    plist = plistlib.loads(contents)

    assert b"&lt; &amp;" in contents
    assert plist["ProgramArguments"] == [
        str(executable),
        "-I",
        "-m",
        "automation.cli",
        "timer",
        "run",
        "--launch-agent",
        "--",
        str(config.resolve()),
        name,
    ]
    assert plist[key] == value
    assert plist["Label"] == launchctl.path(name).stem
    assert plist["EnvironmentVariables"] == {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
    assert Path(plist["StandardOutPath"]).parent == agents.log_dir
    assert Path(plist["StandardErrorPath"]).parent == agents.log_dir
    assert plist["StandardOutPath"] != plist["StandardErrorPath"]
    assert "WorkingDirectory" not in plist
    assert "RunAtLoad" not in plist
    assert "KeepAlive" not in plist


def test_create_unchanged_move_config_and_delete(adapter):
    agents, launchctl, config = adapter
    name = "-日本語 job"
    item = job(name)
    path = launchctl.path(name)
    assert sync(agents, [item], config, dry_run=True) == [Change("create", name)]
    assert registrations(agents) == {}
    assert not agents.directory.exists()
    assert not agents.log_dir.exists()
    assert sync(agents, [item], config) == [Change("create", name)]
    assert registrations(agents) == {name: "loaded"}

    other = agents.directory / "unrelated.plist"
    other.write_text("unrelated")
    launchctl.calls.clear()
    assert sync(agents, [item], config) == []
    assert all(call[0] == "print" for call in launchctl.calls)

    moved = config.with_name("moved.yaml")
    previous = path.read_bytes()
    assert sync(agents, [item], moved, dry_run=True) == [Change("update", name)]
    assert path.read_bytes() == previous
    assert sync(agents, [item], moved) == [Change("update", name)]
    assert plistlib.loads(path.read_bytes())["ProgramArguments"][-2] == str(moved.resolve())

    disabled = job(name, enabled=False)
    assert sync(agents, [disabled], moved) == [Change("delete", name)]
    assert registrations(agents) == {}
    assert other.read_text() == "unrelated"
    assert agents.log_dir.is_dir()


@pytest.mark.parametrize("updating", [False, True])
def test_failed_bootstrap_keeps_plist_for_repair(adapter, updating):
    agents, launchctl, config = adapter
    item = job()
    if updating:
        sync(agents, [item], config)
        config = config.with_name("moved.yaml")
    path = launchctl.path(item.name)
    bootstrap = ("bootstrap", agents.domain, str(path))
    launchctl.replies[bootstrap] = deque([(5, "secret environment data")])

    with pytest.raises(macos.LaunchAgentError, match="bootstrap.*終了コード 5") as error:
        sync(agents, [item], config)
    assert "secret" not in str(error.value)
    assert path.is_file()
    assert registrations(agents) == {item.name: "unloaded"}
    assert sync(agents, [item], config, dry_run=True) == [Change("repair", item.name)]
    assert sync(agents, [item], config) == [Change("repair", item.name)]
    assert registrations(agents) == {item.name: "loaded"}


def test_sync_deletes_unloaded_plist_left_after_removal_from_yaml(adapter):
    agents, launchctl, config = adapter
    sync(agents, [job()], config)
    launchctl.loaded.clear()
    launchctl.calls.clear()
    assert sync(agents, [], config) == [Change("delete", "job")]
    assert not launchctl.path("job").exists()
    assert all(call[0] == "print" for call in launchctl.calls)


@pytest.mark.parametrize(
    "invalid",
    [
        job("bad\x00name"),
        job("bad\rname"),
        job("huge", type="interval", minutes=(2**32 - 1) // 60 + 1),
    ],
)
def test_sync_validates_all_enabled_jobs_before_writing(adapter, invalid):
    agents, launchctl, config = adapter
    with pytest.raises(macos.LaunchAgentError, match="plist") as error:
        sync(agents, [job(), invalid], config)
    assert repr(invalid.name) in str(error.value)
    assert not launchctl.calls
    assert not agents.directory.exists()
    assert not agents.log_dir.exists()
    assert sync(agents, [invalid.model_copy(update={"enabled": False})], config, dry_run=True) == []


@pytest.mark.parametrize("existing_plist", [False, True])
def test_sync_protects_same_label_loaded_from_elsewhere(adapter, existing_plist):
    agents, launchctl, config = adapter
    if existing_plist:
        sync(agents, [job()], config)
    path = launchctl.path("job")
    target = launchctl.target("job")
    launchctl.loaded[target] = agents.directory / "external.plist"
    launchctl.calls.clear()
    with pytest.raises(macos.LaunchAgentError, match="登録元|同名サービス"):
        sync(agents, [job()], config)
    assert path.exists() == existing_plist
    assert all(call[0] == "print" for call in launchctl.calls)


@pytest.mark.parametrize(
    "damage",
    ["broken", "symlink", "wrong label", "wrong arguments", "wrong filename", "case variant"],
)
def test_sync_protects_invalid_managed_candidates(adapter, damage):
    agents, launchctl, config = adapter
    sync(agents, [job()], config)
    path = launchctl.path("job")
    contents = path.read_bytes()
    if damage == "broken":
        path.write_bytes(b"<plist><dict>")
    elif damage == "symlink":
        source = agents.directory / "external.plist"
        path.rename(source)
        path.symlink_to(source)
    elif damage == "wrong filename":
        path = path.rename(launchctl.path("another job"))
    elif damage == "case variant":
        renamed = path.rename(agents.directory / "rename.tmp")
        path = renamed.rename(path.with_name(path.name.upper()))
    else:
        plist = plistlib.loads(contents)
        if damage == "wrong label":
            plist["Label"] = macos.agent_label("another job")
        else:
            plist["ProgramArguments"][1] = "-c"
        path.write_bytes(plistlib.dumps(plist))

    launchctl.calls.clear()
    with pytest.raises(macos.LaunchAgentError, match="管理 plist"):
        sync(agents, [], config)
    assert path.exists()
    assert all(call[0] == "print" for call in launchctl.calls)


@pytest.mark.parametrize("format_error", ["missing", "duplicate", "nested only", "unrecognized"])
def test_registrations_requires_one_top_level_path(adapter, format_error):
    agents, launchctl, config = adapter
    sync(agents, [job()], config)
    target, path = launchctl.target("job"), launchctl.path("job")
    output = service_output(target, path)
    field = f"\tpath = {path}\n"
    if format_error == "missing":
        output = output.replace(field, "")
    elif format_error == "duplicate":
        output = output.replace(field, field * 2)
    elif format_error == "nested only":
        output = output.replace(field, "").replace("path = ignored", f"path = {path}")
    else:
        output = output.replace(f"{target} = {{", "unknown = {")
    launchctl.replies[("print", target)] = deque([(0, output)])
    with pytest.raises(macos.LaunchAgentError, match="登録元"):
        registrations(agents)


@pytest.mark.parametrize("failure", ["domain", "domain lost", "permission", "timeout"])
def test_query_errors_never_treated_as_unloaded(adapter, failure):
    agents, launchctl, config = adapter
    target = agents.domain if failure == "domain" else launchctl.target("job")
    reply = {
        "domain": (112, ""),
        "domain lost": (112, ""),
        "permission": (1, ""),
        "timeout": subprocess.TimeoutExpired("launchctl", 10, output=b"secret"),
    }[failure]
    launchctl.replies[("print", target)] = deque([reply])
    with pytest.raises(macos.LaunchAgentError, match="print.*(終了コード|タイムアウト)"):
        sync(agents, [job()], config, dry_run=True)
    assert launchctl.calls == (
        [("print", agents.domain)]
        if failure == "domain"
        else [("print", agents.domain), ("print", target)]
    )


@pytest.mark.parametrize("delete", [False, True])
def test_bootout_waits_until_absent_before_changing_plist(adapter, monkeypatch, delete):
    agents, launchctl, config = adapter
    sync(agents, [job()], config)
    target, path = launchctl.target("job"), launchctl.path("job")
    previous = path.read_bytes()
    calls_after_bootout = []

    def observe(command):
        if command == ("bootout", target):
            launchctl.replies[("print", target)] = deque(
                [(0, service_output(target, path)), (113, "")]
            )
        if ("bootout", target) in launchctl.calls:
            calls_after_bootout.append(command)
            if command[0] == "print":
                assert path.read_bytes() == previous

    launchctl.before_call = observe
    monkeypatch.setattr(macos, "_POLL_INTERVAL", 0)
    jobs = [] if delete else [job(type="interval", minutes=2)]
    assert sync(agents, jobs, config) == [Change("delete" if delete else "update", "job")]
    assert calls_after_bootout[:4] == [
        ("bootout", target),
        ("print", target),
        ("print", target),
        ("print", agents.domain),
    ]
    assert path.exists() != delete


@pytest.mark.parametrize("failure", ["bootout", "pending", "ambiguous", "domain lost"])
def test_incomplete_bootout_keeps_original_plist(adapter, monkeypatch, failure):
    agents, launchctl, config = adapter
    sync(agents, [job()], config)
    target, path = launchctl.target("job"), launchctl.path("job")
    previous = path.read_bytes()

    def observe(command):
        if command != ("bootout", target):
            return
        if failure == "bootout":
            launchctl.replies[command] = deque([(5, "")])
        elif failure == "pending":
            launchctl.replies[command] = deque([(0, "")])
        elif failure == "ambiguous":
            launchctl.replies[command] = deque([(3, "")])
        else:
            launchctl.replies[("print", agents.domain)] = deque([(112, "")])

    launchctl.before_call = observe
    monkeypatch.setattr(macos, "_STOP_TIMEOUT", 0.02)
    with pytest.raises(macos.LaunchAgentError, match="bootout|112"):
        sync(agents, [], config)
    assert path.read_bytes() == previous


def test_bootout_code_three_rechecks_absence_and_domain(adapter):
    agents, launchctl, config = adapter
    sync(agents, [job()], config)
    target = launchctl.target("job")

    def disappear(command):
        if command == ("bootout", target):
            del launchctl.loaded[target]
            launchctl.replies[command] = deque([(3, "")])

    launchctl.before_call = disappear
    assert sync(agents, [], config) == [Change("delete", "job")]
    assert launchctl.calls[-3:] == [
        ("bootout", target),
        ("print", target),
        ("print", agents.domain),
    ]


def test_concurrent_sync_rechecks_registrations_after_lock(adapter):
    agents, launchctl, config = adapter
    in_bootstrap = Event()
    release_bootstrap = Event()
    second_started = Event()

    def hold_first_sync(command):
        if command[0] == "bootstrap":
            in_bootstrap.set()
            assert release_bootstrap.wait(5)

    def sync_again():
        second_started.set()
        return sync(macos.LaunchAgents(agents.directory.parent.parent), [job()], config)

    launchctl.before_call = hold_first_sync
    with ThreadPoolExecutor(max_workers=2) as workers:
        try:
            first = workers.submit(sync, agents, [job()], config)
            assert in_bootstrap.wait(5)
            second = workers.submit(sync_again)
            assert second_started.wait(5)
        finally:
            release_bootstrap.set()
        assert first.result(timeout=5) == [Change("create", "job")]
        assert second.result(timeout=5) == []
    assert [call[0] for call in launchctl.calls].count("bootstrap") == 1
