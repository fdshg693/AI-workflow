from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from issue_to_pr import git_target
from issue_to_pr.config import ISSUE_TO_PR_ROOT
from issue_to_pr.git_target import GitError, Target


def _git(path: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(path), *args])


def test_repo_root_is_the_workflow_checkout() -> None:
    # workflow/issue-to-pr の 1 階層上。アンブレラの clone では、その親がアンブレラを指す。
    assert ISSUE_TO_PR_ROOT.parent == git_target.REPO_ROOT
    assert git_target.REPO_ROOT.name == "workflow"


def test_branch_and_pending_ref_keep_the_externally_visible_names() -> None:
    # GitHub 上の既存の PR と中断した試行の再開に使うため、パッケージ名を変えても旧名のまま。
    assert git_target.branch_name(7) == "issue-agent/issue-7"
    target = Target(Path("/x"), "O/R", "main", "a" * 40, "issue-agent/issue-7")
    assert target.head_ref == "refs/heads/issue-agent/issue-7"
    assert target.pending_ref == "refs/issue-agent/o/r/issue-agent/issue-7"


def test_branch_name_rejects_non_positive_numbers() -> None:
    with pytest.raises(GitError):
        git_target.branch_name(0)


@pytest.mark.parametrize("value", ["o/r", "fdshg693/AI", "a-b/c_d.e"])
def test_split_repository_accepts_owner_repo(value) -> None:
    owner, repo = git_target.split_repository(value)
    assert f"{owner}/{repo}" == value


@pytest.mark.parametrize("value", ["AI", "a/b/c", "../x", "o/r;x", "/r", "o/"])
def test_split_repository_rejects_other_shapes(value) -> None:
    with pytest.raises(ValueError):
        git_target.split_repository(value)


def test_origin_checks_fetch_and_push_urls(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "remote", "add", "origin", "https://github.com/O/R.git")
    assert git_target._remote_matches(tmp_path, "o/r")
    _git(tmp_path, "remote", "set-url", "--push", "origin", "https://github.com/other/r.git")
    assert not git_target._remote_matches(tmp_path, "o/r")


def test_pending_ref_survives_a_push_and_recovers(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    remote = tmp_path / "remote.git"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "issue-to-pr@example.test")
    _git(repo, "config", "user.name", "Issue To PR")
    (repo / "doc.txt").write_text("base\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD").decode().strip()
    subprocess.check_call(["git", "init", "-q", "--bare", str(remote)])
    _git(repo, "remote", "add", "origin", str(remote))
    monkeypatch.setattr(Target, "check_remote", lambda self: None)

    target = Target(repo, "o/r", "main", base, "issue-agent/issue-7")
    commit = _git(repo, "commit-tree", f"{base}^{{tree}}", "-p", base, "-m", "work").decode()
    commit = commit.strip()
    target.remember(commit, "")
    assert target.pending() == commit
    assert target.recover(None, target.pending()) == commit

    with pytest.raises(GitError, match="matching pending"):
        target.recover(base, target.pending())

    target.push(commit)
    assert target.remote_head() == commit
    assert target.recover(commit, target.pending()) == commit

    newer = _git(repo, "commit-tree", f"{commit}^{{tree}}", "-p", commit, "-m", "newer")
    with pytest.raises(GitError, match="push"):
        target.push(newer.decode().strip())
    assert target.remote_head() == commit


@pytest.mark.parametrize("allow_failure", [False, True])
def test_timeout_is_a_git_error_without_the_command(monkeypatch, allow_failure) -> None:
    def time_out(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(git_target.subprocess, "run", time_out)

    with pytest.raises(GitError) as excinfo:
        git_target.run_git(
            Path("/secret/clone"), "push", "origin", "x:issue-7", allow_failure=allow_failure
        )
    assert str(excinfo.value) == "git push timed out after 35 seconds"


def _clone(path: Path, repository: str) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "remote", "add", "origin", f"https://github.com/{repository}.git")
    return path.resolve()


@pytest.fixture
def places(tmp_path, monkeypatch) -> dict[str, Path]:
    """起動したフォルダ・workflow/・その親を、どれも o/r の clone にする。"""
    umbrella = _clone(tmp_path / "umbrella", "o/r")
    workflow = _clone(umbrella / "workflow", "o/r")
    cwd = _clone(tmp_path / "cwd", "o/r")
    (cwd / "sub").mkdir()
    monkeypatch.setattr(git_target, "REPO_ROOT", workflow)
    monkeypatch.chdir(cwd / "sub")
    return {"cwd": cwd, "workflow": workflow, "umbrella": umbrella}


def test_checkout_candidates_are_tried_in_order(places) -> None:
    for name in ("cwd", "workflow", "umbrella"):
        assert git_target.find_checkout("O/R").resolve() == places[name]
        _git(places[name], "remote", "set-url", "origin", "https://github.com/o/other.git")
    with pytest.raises(GitError, match="Pass --checkout"):
        git_target.find_checkout("o/r")


def test_starting_outside_git_still_finds_the_workflow_checkout(
    places, tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert git_target.find_checkout("o/r").resolve() == places["workflow"]


def test_given_checkout_is_the_only_candidate(places, tmp_path) -> None:
    given = _clone(tmp_path / "given", "o/r")
    (given / "sub").mkdir()
    assert git_target.find_checkout("o/r", given / "sub").resolve() == given

    _git(given, "remote", "set-url", "--push", "origin", "https://github.com/o/other.git")
    with pytest.raises(GitError, match="do not match o/r") as excinfo:
        git_target.find_checkout("o/r", given)
    assert "given" not in str(excinfo.value)
    with pytest.raises(GitError, match="not inside a Git worktree"):
        git_target.find_checkout("o/r", tmp_path)


def test_resolve_target_fetches_into_the_given_checkout(tmp_path, monkeypatch) -> None:
    remote = tmp_path / "remote"
    remote.mkdir()
    _git(remote, "init", "-q", "-b", "main")
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.test")
    _git(remote, *identity, "commit", "-q", "--allow-empty", "-m", "base")
    given = _clone(tmp_path / "given", "o/r")
    _git(given, "remote", "set-url", "origin", str(remote))
    monkeypatch.setattr(git_target, "_remote_matches", lambda root, repository: True)

    target = git_target.resolve_target("o", "r", "main", 7, given)

    assert target.root.resolve() == given
    assert target.base_sha == _git(remote, "rev-parse", "HEAD").decode().strip()
    assert _git(given, "for-each-ref", "refs/issue-agent") == b""
