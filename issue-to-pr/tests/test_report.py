from __future__ import annotations

import logging
from pathlib import Path

from issue_to_pr import github, report, worktree
from issue_to_pr.git_target import GitError

PR_URL = "https://github.com/o/r/pull/9"


def _result(**changes) -> dict:
    base = {
        "issue_number": 7,
        "success": False,
        "session_id": None,
        "commit_count": 0,
        "pr_url": None,
        "detail": "boom",
    }
    return {**base, **changes}


def test_success_comment_links_the_pr() -> None:
    body = report.build_issue_comment(
        _result(success=True, session_id="s-1", pr_url=PR_URL, detail="ok"), "issue-agent/issue-7"
    )
    assert body.splitlines() == [
        "自動対応が完了しました。",
        "",
        "セッション識別子: s-1",
        "作業ブランチ: issue-agent/issue-7",
        f"PR: {PR_URL}",
    ]


def test_failure_comment_without_agent_or_workdir() -> None:
    body = report.build_issue_comment(_result(detail="unknown model"), None)
    assert "セッション識別子: (エージェント未起動)" in body
    assert "作業ブランチ" not in body
    assert body.endswith("エラー内容: unknown model")


def test_report_posts_and_cleans_up_when_workdir_exists(monkeypatch) -> None:
    posted, removed = [], []
    monkeypatch.setattr(github, "create_issue_comment", lambda *args: posted.append(args))
    monkeypatch.setattr(worktree, "cleanup", lambda path, keep: removed.append((path, keep)))
    workdir = Path("/tmp/issue-7")

    report.report_and_cleanup("o", "r", 7, "issue-agent/issue-7", workdir, _result())

    assert posted[0][:3] == ("o", "r", 7)
    assert "エラー内容: boom" in posted[0][3]
    assert removed == [(workdir, True)]


def test_report_without_workdir_skips_cleanup(monkeypatch) -> None:
    posted = []
    monkeypatch.setattr(github, "create_issue_comment", lambda *args: posted.append(args))
    monkeypatch.setattr(worktree, "cleanup", lambda *args, **kwargs: 1 / 0)

    report.report_and_cleanup("o", "r", 7, "issue-agent/issue-7", None, _result())

    # The branch line does not depend on the worktree.
    assert "作業ブランチ: issue-agent/issue-7" in posted[0][3]


def test_success_removes_worktree(monkeypatch) -> None:
    removed = []
    monkeypatch.setattr(github, "create_issue_comment", lambda *args: None)
    monkeypatch.setattr(worktree, "cleanup", lambda path, keep: removed.append(keep))

    report.report_and_cleanup(
        "o", "r", 7, "issue-agent/issue-7", Path("/tmp/x"), _result(success=True, pr_url=PR_URL)
    )

    assert removed == [False]


def test_comment_failure_is_logged_not_raised(monkeypatch, caplog) -> None:
    def fail(*args):
        raise github.GitHubError("gh failed")

    monkeypatch.setattr(github, "create_issue_comment", fail)
    monkeypatch.setattr(worktree, "cleanup", lambda path, keep: None)

    with caplog.at_level(logging.ERROR):
        report.report_and_cleanup("o", "r", 7, "b", Path("/tmp/x"), _result())

    assert "ISSUEコメント投稿に失敗しました" in caplog.text


def test_cleanup_failure_is_logged_not_raised(monkeypatch, caplog) -> None:
    def fail(path, keep):
        raise GitError("worktree busy")

    monkeypatch.setattr(github, "create_issue_comment", lambda *args: None)
    monkeypatch.setattr(worktree, "cleanup", fail)

    with caplog.at_level(logging.ERROR):
        report.report_and_cleanup("o", "r", 7, "b", Path("/tmp/x"), _result())

    assert "worktree後片付けに失敗しました" in caplog.text
