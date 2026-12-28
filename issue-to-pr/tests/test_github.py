from __future__ import annotations

import json

import pytest

from issue_to_pr import github


class _FakeCompletedProcess:
    def __init__(self, stdout: str, returncode: int = 0, stderr: str = ""):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def test_get_pr_for_branch_validates_both_repositories_and_branches(monkeypatch):
    branch = "issue-agent/issue-42"
    target = {"ref": "main", "repo": {"full_name": "o/r"}}
    head = {"ref": branch, "repo": {"full_name": "o/r"}}
    prs = [
        {"head": {"ref": branch, "repo": {"full_name": "fork/r"}}, "base": target},
        {"head": head, "base": {**target, "ref": "next"}},
        {"head": head, "base": target, "html_url": "https://github.com/o/r/pull/1", "number": 1},
    ]

    def fake_run(args, **kwargs):
        assert args == [
            "gh",
            "api",
            "repos/o/r/pulls?state=open&head=o%3Aissue-agent%2Fissue-42&base=main",
        ]
        return _FakeCompletedProcess(json.dumps(prs))

    monkeypatch.setattr(github.subprocess, "run", fake_run)
    assert github.get_pr_for_branch("o", "r", branch, "main") == {
        "url": prs[-1]["html_url"],
        "number": 1,
    }


def test_get_pr_for_branch_returns_none_when_empty(monkeypatch) -> None:
    monkeypatch.setattr(
        github.subprocess, "run", lambda args, **kwargs: _FakeCompletedProcess("[]")
    )

    assert github.get_pr_for_branch("o", "r", "issue-agent/issue-42", "main") is None


def test_gh_failure_raises_github_error(monkeypatch) -> None:
    monkeypatch.setattr(
        github.subprocess,
        "run",
        lambda args, **kwargs: _FakeCompletedProcess("", returncode=1, stderr="boom"),
    )

    with pytest.raises(github.GitHubError, match="boom"):
        github.get_pr_for_branch("o", "r", "issue-agent/issue-42", "main")


def test_default_branch_must_be_named(monkeypatch) -> None:
    monkeypatch.setattr(
        github.subprocess,
        "run",
        lambda args, **kwargs: _FakeCompletedProcess(json.dumps({"defaultBranchRef": None})),
    )

    with pytest.raises(github.GitHubError, match="default branch"):
        github.get_default_branch("o", "r")


def test_issue_comment_body_is_sent_on_stdin(monkeypatch) -> None:
    seen = {}

    def fake_run(args, **kwargs):
        seen["args"] = args
        seen["input"] = kwargs["input"]
        return _FakeCompletedProcess("")

    monkeypatch.setattr(github.subprocess, "run", fake_run)
    body = '複数行\n"引用符" を含む本文'

    github.create_issue_comment("o", "r", 7, body)

    assert seen["args"] == [
        "gh",
        "issue",
        "comment",
        "7",
        "--repo",
        "o/r",
        "--body-file",
        "-",
    ]
    assert seen["input"] == body


def test_pr_body_is_sent_on_stdin_and_says_it_is_untested(monkeypatch) -> None:
    seen = {}

    def fake_run(args, **kwargs):
        seen["args"] = args
        seen["input"] = kwargs["input"]
        return _FakeCompletedProcess("")

    monkeypatch.setattr(github.subprocess, "run", fake_run)

    github.create_pr("o", "r", "issue-agent/issue-7", "main", 7)

    assert seen["args"] == [
        "gh",
        "pr",
        "create",
        "--repo",
        "o/r",
        "--head",
        "issue-agent/issue-7",
        "--base",
        "main",
        "--title",
        "ISSUE #7 の自動対応",
        "--body-file",
        "-",
    ]
    lines = seen["input"].splitlines()
    assert lines[0] == "Closes #7"
    assert "自動で作りました" in seen["input"]
    assert "- テストは実行していません。" in lines
    assert "マージの前に、人が" in seen["input"]
