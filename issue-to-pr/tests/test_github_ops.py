from __future__ import annotations

import json

import pytest

from issue_to_pr import github_ops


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

    monkeypatch.setattr(github_ops.subprocess, "run", fake_run)
    assert github_ops.get_pr_for_branch("o", "r", branch, "main") == {
        "url": prs[-1]["html_url"],
        "number": 1,
    }


def test_get_pr_for_branch_returns_none_when_empty(monkeypatch) -> None:
    monkeypatch.setattr(
        github_ops.subprocess, "run", lambda args, **kwargs: _FakeCompletedProcess("[]")
    )

    assert github_ops.get_pr_for_branch("o", "r", "issue-agent/issue-42", "main") is None


def test_get_pr_for_branch_raises_on_gh_failure(monkeypatch) -> None:
    monkeypatch.setattr(
        github_ops.subprocess,
        "run",
        lambda args, **kwargs: _FakeCompletedProcess("", returncode=1, stderr="boom"),
    )

    with pytest.raises(github_ops.GitHubOpsError):
        github_ops.get_pr_for_branch("o", "r", "issue-agent/issue-42", "main")
