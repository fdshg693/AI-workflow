from __future__ import annotations

import json
import subprocess

import pytest

from automation.triggers.github_issue import github


class _Completed:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "") -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def _record(monkeypatch, stdout: str = "", returncode: int = 0, stderr: str = "") -> list:
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):
        calls.append(list(args))
        return _Completed(stdout, returncode, stderr)

    monkeypatch.setattr(github.subprocess, "run", fake_run)
    return calls


@pytest.mark.parametrize("latest_actor", [{"login": "latest"}, None])
def test_get_last_label_actor_uses_last_matching_event_on_all_pages(monkeypatch, latest_actor):
    label = "tool:claude-code"
    pages = [
        [{"event": "labeled", "label": {"name": label}, "actor": {"login": "original"}}],
        [
            {"event": "labeled", "label": {"name": label}, "actor": latest_actor},
            {"event": "labeled", "label": {"name": "other"}, "actor": {"login": "other"}},
        ],
    ]
    calls = _record(monkeypatch, json.dumps(pages))

    actor = github.get_last_label_actor("o", "r", 7, label)

    assert calls == [["gh", "api", "repos/o/r/issues/7/events", "--paginate", "--slurp"]]
    assert actor == (latest_actor["login"] if latest_actor else None)


def test_get_last_label_actor_ignores_other_labels(monkeypatch):
    pages = [[{"event": "labeled", "label": {"name": "other"}, "actor": {"login": "x"}}]]
    _record(monkeypatch, json.dumps(pages))
    assert github.get_last_label_actor("o", "r", 7, "tool:claude-code") is None


def test_list_issues_with_label_queries_open_issues_by_label(monkeypatch):
    calls = _record(monkeypatch, json.dumps([{"number": 3}, {"number": 9}]))

    issues = github.list_issues_with_label("o", "r", "tool:claude-code")

    assert issues == [{"number": 3}, {"number": 9}]
    assert calls == [
        [
            "gh",
            "issue",
            "list",
            "--repo",
            "o/r",
            "--label",
            "tool:claude-code",
            "--state",
            "open",
            "--json",
            "number",
        ]
    ]


def test_list_issues_with_label_empty_output_is_empty_list(monkeypatch):
    _record(monkeypatch, "\n")
    assert github.list_issues_with_label("o", "r", "tool:claude-code") == []


def test_get_collaborator_logins_reads_each_line(monkeypatch):
    calls = _record(monkeypatch, "alice\n\nbob\n")

    assert github.get_collaborator_logins("o", "r") == frozenset({"alice", "bob"})
    assert calls == [["gh", "api", "repos/o/r/collaborators", "--paginate", "--jq", ".[].login"]]


def test_gh_failure_raises_github_error_with_stderr(monkeypatch):
    _record(monkeypatch, returncode=1, stderr="boom")
    with pytest.raises(github.GitHubError, match="boom"):
        github.list_issues_with_label("o", "r", "tool:claude-code")


def test_gh_missing_or_timeout_raises_github_error(monkeypatch):
    def missing(args, **kwargs):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(github.subprocess, "run", missing)
    with pytest.raises(github.GitHubError):
        github.get_collaborator_logins("o", "r")

    def slow(args, **kwargs):
        raise subprocess.TimeoutExpired(args, timeout=35)

    monkeypatch.setattr(github.subprocess, "run", slow)
    with pytest.raises(github.GitHubError):
        github.get_collaborator_logins("o", "r")


def test_only_read_operations_are_used(monkeypatch):
    calls = _record(monkeypatch, json.dumps([]))
    github.list_issues_with_label("o", "r", "tool:claude-code")
    github.get_last_label_actor("o", "r", 1, "tool:claude-code")
    calls += _record(monkeypatch, "alice\n")
    github.get_collaborator_logins("o", "r")
    assert calls
    for args in calls:
        assert args[0] == "gh"
        assert "-X" not in args and "--method" not in args
        assert "comment" not in args and "create" not in args
