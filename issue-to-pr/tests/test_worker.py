from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from claude_docker.runner import Result
from issue_to_pr import dispatch, github_ops, worker, worktree
from issue_to_pr.config import Config

ISSUE = {
    "number": 7,
    "title": "テストISSUE",
    "body": "本文",
    "labels": [{"name": "tool:claude-code"}],
}
PR = {"url": "https://github.com/o/r/pull/9", "number": 9}
WORKDIR = Path("/tmp/issue-7")


def setup_worker(monkeypatch):
    config = Config.from_env(Path(__file__).resolve().parents[1] / "config.example.toml")
    target = Mock(base_sha="base-sha")
    target.remote_head.return_value = None
    target.pending.return_value = ""
    target.recover.return_value = None
    functions = {
        (github_ops, "get_issue"): Mock(return_value=ISSUE),
        (github_ops, "get_default_branch"): Mock(return_value="main"),
        (github_ops, "get_pr_for_branch"): Mock(side_effect=[None, PR]),
        (github_ops, "create_pr"): Mock(),
        (github_ops, "create_issue_comment"): Mock(),
        (worktree, "resolve_target"): Mock(return_value=target),
        (worktree, "create"): Mock(return_value=WORKDIR),
        (worktree, "commit_patch"): Mock(return_value="validated-commit"),
        (worktree, "cleanup"): Mock(),
        (dispatch, "run"): Mock(return_value=Result(0, "success", "sess-1", "done", b"patch", "")),
    }
    for (module, name), implementation in functions.items():
        monkeypatch.setattr(module, name, implementation)
    return config, target


def test_verified_docker_artifact_is_published_by_the_host(monkeypatch):
    config, target = setup_worker(monkeypatch)
    result = worker.run_worker(config, 7)
    assert result["success"] and result["pr_url"] == PR["url"] and result["commit_count"] == 1
    worktree.commit_patch.assert_called_once_with(WORKDIR, "base-sha", b"patch", 7)
    target.remember.assert_called_once_with("validated-commit", "")
    target.push.assert_called_once_with("validated-commit")
    github_ops.create_pr.assert_called_once_with(
        config.owner, config.repo, "issue-agent/issue-7", "main", 7
    )
    assert PR["url"] in github_ops.create_issue_comment.call_args.args[3]
    worktree.cleanup.assert_called_once_with(WORKDIR, keep=False)


@pytest.mark.parametrize(
    "invocation",
    [
        Result(0, "success", "sess-1", "", b"", ""),
        Result(1, "success", "sess-1", "", b"patch", ""),
        Result(124, "timeout", "sess-1", "", b"", ""),
    ],
)
def test_empty_or_failed_result_never_creates_pr(monkeypatch, invocation):
    config, target = setup_worker(monkeypatch)
    dispatch.run.return_value = invocation
    assert not worker.run_worker(config, 7)["success"]
    worktree.commit_patch.assert_not_called()
    target.push.assert_not_called()
    github_ops.create_pr.assert_not_called()
    worktree.cleanup.assert_called_once_with(WORKDIR, keep=True)


def test_invalid_patch_never_creates_pr(monkeypatch):
    config, target = setup_worker(monkeypatch)
    worktree.commit_patch.side_effect = worktree.WorktreeError("invalid patch")
    result = worker.run_worker(config, 7)
    assert not result["success"] and "invalid patch" in result["detail"]
    target.push.assert_not_called()
    github_ops.create_pr.assert_not_called()


def test_existing_verified_pr_is_reused(monkeypatch):
    config, target = setup_worker(monkeypatch)
    github_ops.get_pr_for_branch.side_effect = [PR]
    assert worker.run_worker(config, 7)["success"]
    target.remote_head.assert_not_called()
    dispatch.run.assert_not_called()
    github_ops.create_pr.assert_not_called()


def test_recovers_pushed_commit_without_rerunning_docker(monkeypatch):
    config, target = setup_worker(monkeypatch)
    target.remote_head.return_value = "previous"
    target.pending.return_value = "previous"
    target.recover.return_value = "previous"
    assert worker.run_worker(config, 7)["success"]
    target.recover.assert_called_once_with("previous", "previous")
    dispatch.run.assert_not_called()
    target.push.assert_not_called()
    github_ops.create_pr.assert_called_once()


def test_unverified_pr_reports_failure(monkeypatch):
    config, _ = setup_worker(monkeypatch)
    github_ops.get_pr_for_branch.side_effect = [None, None]
    result = worker.run_worker(config, 7)
    assert not result["success"] and "対象 PR を確認できません" in result["detail"]
    worktree.cleanup.assert_called_once_with(WORKDIR, keep=True)
