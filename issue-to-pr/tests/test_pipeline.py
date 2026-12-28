from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from claude_docker.runner import Result
from issue_to_pr import agent, git_target, github, pipeline, worktree
from issue_to_pr.config import ISSUE_TO_PR_ROOT, Config
from issue_to_pr.git_target import GitError
from issue_to_pr.github import GitHubError

REPOSITORY = "o/r"
ISSUE = {
    "number": 7,
    "title": "テストISSUE",
    "body": "本文",
    "labels": [{"name": "bug"}],
}
PR = {"url": "https://github.com/o/r/pull/9", "number": 9}
WORKDIR = Path("/tmp/issue-7")


@pytest.fixture
def config() -> Config:
    return Config.from_env(ISSUE_TO_PR_ROOT / "config.example.toml")


@pytest.fixture
def fakes(monkeypatch):
    target = Mock(base_sha="base-sha")
    target.remote_head.return_value = None
    target.pending.return_value = ""
    target.recover.return_value = None
    functions = {
        (github, "get_issue"): Mock(return_value=ISSUE),
        (github, "get_default_branch"): Mock(return_value="main"),
        (github, "get_pr_for_branch"): Mock(side_effect=[None, PR]),
        (github, "create_pr"): Mock(),
        (github, "create_issue_comment"): Mock(),
        (git_target, "resolve_target"): Mock(return_value=target),
        (worktree, "create"): Mock(return_value=WORKDIR),
        (worktree, "commit_patch"): Mock(return_value="validated-commit"),
        (worktree, "cleanup"): Mock(),
        (agent, "run"): Mock(return_value=Result(0, "success", "sess-1", "done", b"patch", "")),
    }
    for (module, name), implementation in functions.items():
        monkeypatch.setattr(module, name, implementation)
    return target


def test_verified_docker_artifact_is_published_by_the_host(config, fakes):
    result = pipeline.run(config, REPOSITORY, 7)

    assert result["success"] and result["pr_url"] == PR["url"] and result["commit_count"] == 1
    worktree.commit_patch.assert_called_once_with(WORKDIR, "base-sha", b"patch", 7)
    fakes.remember.assert_called_once_with("validated-commit", "")
    fakes.push.assert_called_once_with("validated-commit")
    github.create_pr.assert_called_once_with("o", "r", "issue-agent/issue-7", "main", 7)
    assert PR["url"] in github.create_issue_comment.call_args.args[3]
    worktree.cleanup.assert_called_once_with(WORKDIR, keep=False)


def test_repository_comes_from_the_argument_not_the_config(config, fakes):
    pipeline.run(config, "someone/elsewhere", 7)

    github.get_issue.assert_called_once_with("someone", "elsewhere", 7)
    git_target.resolve_target.assert_called_once()
    assert git_target.resolve_target.call_args.args[:2] == ("someone", "elsewhere")


def test_checkout_is_passed_to_the_target(config, fakes):
    pipeline.run(config, REPOSITORY, 7, Path("/clone"))
    assert git_target.resolve_target.call_args.args == ("o", "r", "main", 7, Path("/clone"))


def test_issue_without_tool_label_still_runs(config, fakes):
    # The trigger's route decides what starts the run; the pipeline does not check tool labels.
    assert pipeline.run(config, REPOSITORY, 7)["success"]


def test_model_label_selects_the_agent_model(config, fakes):
    github.get_issue.return_value = {**ISSUE, "labels": [{"name": "model:opus"}]}

    assert pipeline.run(config, REPOSITORY, 7)["success"]
    assert agent.run.call_args.kwargs["model"] == config.models["opus"].id


def test_unknown_model_label_fails_before_docker(config, fakes):
    github.get_issue.return_value = {**ISSUE, "labels": [{"name": "model:nope"}]}

    result = pipeline.run(config, REPOSITORY, 7)

    assert not result["success"] and "未対応のmodel:エイリアス" in result["detail"]
    agent.run.assert_not_called()
    worktree.create.assert_not_called()
    worktree.cleanup.assert_not_called()


@pytest.mark.parametrize(
    "invocation",
    [
        Result(0, "success", "sess-1", "", b"", ""),
        Result(1, "success", "sess-1", "", b"patch", ""),
        Result(124, "timeout", "sess-1", "", b"", ""),
    ],
)
def test_empty_or_failed_result_never_creates_pr(config, fakes, invocation):
    agent.run.return_value = invocation

    assert not pipeline.run(config, REPOSITORY, 7)["success"]
    worktree.commit_patch.assert_not_called()
    fakes.push.assert_not_called()
    github.create_pr.assert_not_called()
    worktree.cleanup.assert_called_once_with(WORKDIR, keep=True)


def test_invalid_patch_never_creates_pr(config, fakes):
    worktree.commit_patch.side_effect = GitError("invalid patch")

    result = pipeline.run(config, REPOSITORY, 7)

    assert not result["success"] and "invalid patch" in result["detail"]
    fakes.push.assert_not_called()
    github.create_pr.assert_not_called()


def test_existing_verified_pr_is_reused(config, fakes):
    github.get_pr_for_branch.side_effect = [PR]

    assert pipeline.run(config, REPOSITORY, 7)["success"]
    fakes.remote_head.assert_not_called()
    agent.run.assert_not_called()
    github.create_pr.assert_not_called()


def test_recovers_pushed_commit_without_rerunning_docker(config, fakes):
    fakes.remote_head.return_value = "previous"
    fakes.pending.return_value = "previous"
    fakes.recover.return_value = "previous"

    assert pipeline.run(config, REPOSITORY, 7)["success"]
    fakes.recover.assert_called_once_with("previous", "previous")
    agent.run.assert_not_called()
    fakes.push.assert_not_called()
    github.create_pr.assert_called_once()


def test_unverified_pr_reports_failure(config, fakes):
    github.get_pr_for_branch.side_effect = [None, None]

    result = pipeline.run(config, REPOSITORY, 7)

    assert not result["success"] and "対象 PR を確認できません" in result["detail"]
    worktree.cleanup.assert_called_once_with(WORKDIR, keep=True)


def test_malformed_repository_is_rejected_before_any_call(config, fakes):
    with pytest.raises(ValueError):
        pipeline.run(config, "not-a-repo", 7)
    github.get_issue.assert_not_called()


def _has_branch_line() -> bool:
    body = github.create_issue_comment.call_args.args[3]
    lines = [line for line in body.splitlines() if line.startswith("作業ブランチ")]
    assert lines in ([], ["作業ブランチ: issue-agent/issue-7"])
    return bool(lines)


def test_comment_names_the_branch_after_a_push(config, fakes):
    assert pipeline.run(config, REPOSITORY, 7)["success"]
    assert _has_branch_line()


def test_comment_names_the_branch_of_a_reused_pr(config, fakes):
    github.get_pr_for_branch.side_effect = [PR]

    assert pipeline.run(config, REPOSITORY, 7)["success"]
    assert _has_branch_line()


@pytest.mark.parametrize("pr_fails", [False, True])
def test_comment_names_the_branch_of_a_resumed_attempt(config, fakes, pr_fails):
    fakes.remote_head.return_value = "previous"
    fakes.recover.return_value = "previous"
    if pr_fails:
        github.create_pr.side_effect = GitHubError("gh failed")
        github.get_pr_for_branch.side_effect = [None, None]

    assert pipeline.run(config, REPOSITORY, 7)["success"] is not pr_fails
    assert _has_branch_line()


def test_comment_names_a_remote_branch_that_cannot_be_resumed(config, fakes):
    fakes.remote_head.return_value = "someone-else"
    fakes.recover.side_effect = GitError("no matching pending commit")

    assert not pipeline.run(config, REPOSITORY, 7)["success"]
    assert _has_branch_line()


def test_comment_omits_the_branch_when_failing_before_the_push(config, fakes):
    worktree.commit_patch.side_effect = GitError("invalid patch")

    assert not pipeline.run(config, REPOSITORY, 7)["success"]
    assert not _has_branch_line()
    worktree.cleanup.assert_called_once_with(WORKDIR, keep=True)


@pytest.mark.parametrize(
    ("second_look", "success", "named"),
    [
        ("validated-commit", True, True),
        ("someone-else", False, True),
        (None, False, False),
        (GitError("git ls-remote timed out"), False, False),
    ],
)
def test_failed_push_names_the_branch_only_if_github_has_it(
    config, fakes, second_look, success, named
):
    fakes.push.side_effect = GitError("git push timed out")
    fakes.remote_head.side_effect = [None, second_look]

    assert pipeline.run(config, REPOSITORY, 7)["success"] is success
    assert _has_branch_line() is named
