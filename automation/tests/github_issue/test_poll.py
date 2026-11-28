from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from issue_agent import check
from issue_agent.attempt_store import AttemptStore
from issue_agent.config import Config, MonitorConfig

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"
MONITOR_SETTINGS = """
[limits]
max_issues_per_cycle = 1
worker_timeout_seconds = 10

[github]
owner = "owner"
repo = "repo"
tracked_tool_labels = ["tool:other", "tool:claude-code"]
supported_tool_labels = ["tool:claude-code"]
allowed_logins = []

[paths]
state_db_path = "data/state.db"
log_dir = "data/logs"
"""


@pytest.fixture(autouse=True)
def clear_overrides(monkeypatch):
    for name in os.environ:
        if name.startswith("ISSUE_AGENT_"):
            monkeypatch.delenv(name)


def write_config(tmp_path, command="", *, timeout=10, extra=""):
    path = tmp_path / "config.toml"
    content = MONITOR_SETTINGS.replace(
        "worker_timeout_seconds = 10", f"worker_timeout_seconds = {timeout}"
    )
    if command:
        content += f"\n[execution]\ncommand = {command}\n"
    path.write_text(content + extra, encoding="utf-8")
    return path


def test_monitor_ignores_worker_settings_and_uses_repo_override(tmp_path, monkeypatch):
    config_path = write_config(
        tmp_path,
        '["example", { trigger = "repository" }, { trigger = "issue_number" }, "fixed argument"]',
        extra='\n[models]\ndefault = "missing"\n',
    )
    monkeypatch.setenv("ISSUE_AGENT_REPO", "overridden")
    monkeypatch.setenv("ISSUE_AGENT_MAX_TURNS", "invalid")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    assert MonitorConfig.from_env(config_path).resolve_command(12) == [
        "example",
        "owner/overridden",
        "12",
        "fixed argument",
    ]
    monkeypatch.delenv("ISSUE_AGENT_MAX_TURNS")
    config_path.write_text(EXAMPLE.read_text().replace('default = "sonnet"', 'default = "missing"'))
    assert MonitorConfig.from_env(config_path).repo == "overridden"
    with pytest.raises(ValueError, match="unknown alias"):
        Config.from_env(config_path)


def test_legacy_config_selects_worker_in_current_python_environment():
    assert MonitorConfig.from_env(EXAMPLE).resolve_command(12) == [
        sys.executable,
        "-m",
        "issue_agent.worker",
        "--issue-number",
        "12",
    ]


@pytest.mark.parametrize(
    "command",
    [
        "[]",
        '[{ trigger = "issue_number" }]',
        '["example", { trigger = "body" }]',
        '["example", { trigger = "issue_number", extra = true }]',
    ],
)
def test_invalid_command_fails_on_configuration_load(tmp_path, command):
    with pytest.raises(ValueError, match="config.toml"):
        MonitorConfig.from_env(write_config(tmp_path, command))


def test_cycle_authorizes_before_recording_or_notifying_and_respects_limit(tmp_path, monkeypatch):
    command = '["example"]'
    config = MonitorConfig.from_env(write_config(tmp_path, command))
    store = AttemptStore(tmp_path / "state.db")
    monkeypatch.setattr(check, "resolve_log_dir", lambda path: tmp_path / "logs")
    issues = {"tool:other": [1, 2, 3], "tool:claude-code": [4, 5, 6]}
    monkeypatch.setattr(
        check.github_ops,
        "list_issues_with_label",
        lambda owner, repo, label: [{"number": number} for number in issues[label]],
    )
    monkeypatch.setattr(
        check.github_ops,
        "get_last_label_actor",
        lambda owner, repo, number, label: "outsider" if number in {1, 4} else "collaborator",
    )
    monkeypatch.setattr(check.github_ops, "get_collaborator_logins", lambda *args: {"collaborator"})
    comments = []

    def comment(owner, repo, number, body):
        comments.append(number)
        if number == 3:
            raise check.github_ops.GitHubOpsError("network failure")

    monkeypatch.setattr(check.github_ops, "create_issue_comment", comment)
    executions = []

    def run(argv, *, timeout_seconds):
        executions.append(argv)
        return check.RunResult(returncode=0)

    monkeypatch.setattr(check, "run_command", run)
    check.check_once(store, config)

    assert comments == [2, 3]
    assert executions == [["example"]]
    for number in (1, 4, 6):
        assert store.get_attempt(number) is None
    assert store.get_attempt(2)["success"] == 0
    assert "network failure" in store.get_attempt(3)["detail"]
    assert store.get_attempt(5)["success"] == 1

    check.check_once(store, config)
    assert comments == [2, 3]
    assert executions == [["example"], ["example"]]
    assert store.get_attempt(6)["success"] == 1


@pytest.mark.parametrize("number", [None, True, "12", 0, -1, 2**63])
def test_invalid_issue_number_is_skipped_before_authorization(tmp_path, monkeypatch, number):
    config = MonitorConfig.from_env(write_config(tmp_path))
    store = AttemptStore(tmp_path / "state.db")
    monkeypatch.setattr(
        check.github_ops, "get_last_label_actor", lambda *args: pytest.fail("looked up actor")
    )
    assert not check.process_issue(store, config, {"number": number}, "tool:claude-code", tmp_path)


def test_simultaneous_cycles_run_a_real_command_once(tmp_path, monkeypatch):
    marker = tmp_path / "invocations.txt"
    script = "import sys; open(sys.argv[1], 'a').write(' '.join(sys.argv[2:]) + chr(10))"
    fixed = json.dumps([sys.executable, "-c", script, str(marker)])
    command = fixed[:-1] + ', { trigger = "repository" }, { trigger = "issue_number" }]'
    config = MonitorConfig.from_env(write_config(tmp_path, command))
    db_path = tmp_path / "state.db"
    stores = [AttemptStore(db_path), AttemptStore(db_path)]
    barrier = Barrier(2)

    def authorized(*args):
        barrier.wait(timeout=10)
        return "operator"

    monkeypatch.setattr(check.github_ops, "get_last_label_actor", authorized)
    monkeypatch.setattr(check.github_ops, "get_collaborator_logins", lambda *args: {"operator"})
    monkeypatch.setattr(
        check.github_ops,
        "list_issues_with_label",
        lambda *args: [{"number": 12}] if args[-1] == "tool:claude-code" else [],
    )
    monkeypatch.setattr(check, "resolve_log_dir", lambda path: tmp_path / "logs")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda store: check.check_once(store, config), stores))

    assert marker.read_text() == "owner/repo 12\n"
    assert stores[0].get_attempt(12)["success"] == 1


@pytest.mark.parametrize("failure", ["launch", "timeout", "nonzero"])
def test_command_failure_is_recorded_with_log(tmp_path, monkeypatch, failure):
    executable = str(tmp_path / "missing-program") if failure == "launch" else sys.executable
    script = "import sys, time; sys.stdout.buffer.write(b'partial\\xff'); sys.stdout.flush(); "
    script += "time.sleep(30)" if failure == "timeout" else "sys.exit(7)"
    config = MonitorConfig.from_env(
        write_config(
            tmp_path,
            json.dumps([executable, "-c", script]),
            timeout=1 if failure == "timeout" else 10,
        )
    )
    monkeypatch.setattr(check.github_ops, "get_last_label_actor", lambda *args: "operator")
    monkeypatch.setattr(check.github_ops, "get_collaborator_logins", lambda *args: {"operator"})
    store = AttemptStore(tmp_path / "state.db")

    assert check.process_issue(store, config, {"number": 12}, "tool:claude-code", tmp_path)
    assert not check.process_issue(store, config, {"number": 12}, "tool:claude-code", tmp_path)
    attempt = store.get_attempt(12)
    assert attempt["finished_at"]
    assert attempt["success"] == 0
    log = Path(attempt["log_file"]).read_bytes()
    if failure == "launch":
        assert "command launch failed" in attempt["detail"]
        assert b"command launch failed" in log
    elif failure == "timeout":
        assert attempt["detail"] == "command timed out after 1s"
        assert log.startswith(b"partial\xff")
    else:
        assert attempt["detail"] == "command exited with code 7"
        assert log == b"partial\xff"
