from __future__ import annotations

from pathlib import Path

from issue_to_pr import worktree


def test_cleanup_removes_when_not_keeping(monkeypatch) -> None:
    removed: list[Path] = []
    monkeypatch.setattr(worktree, "remove", lambda path: removed.append(path))

    path = Path("/tmp/issue-1")
    worktree.cleanup(path, keep=False)

    assert removed == [path]


def test_cleanup_keeps_without_removing(monkeypatch) -> None:
    removed: list[Path] = []
    monkeypatch.setattr(worktree, "remove", lambda path: removed.append(path))

    worktree.cleanup(Path("/tmp/issue-1"), keep=True)

    assert removed == []


def test_git_patch_validated_without_host_checkout(tmp_path, monkeypatch):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args])

    git("init", "-q")
    git("config", "user.email", "issue-agent@example.test")
    git("config", "user.name", "Issue Agent")
    (tmp_path / "doc.txt").write_text("base\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD").decode().strip()
    target = worktree.Target(tmp_path, "o/r", "main", base, "issue-agent/issue-7")
    workdir = worktree.create(target, str(tmp_path.parent / "worktrees"))
    (tmp_path / "doc.txt").write_text("new\n")
    patch = git("diff", "--binary")
    commit = worktree.commit_patch(workdir, base, patch, 7)
    assert git("show", f"{commit}:doc.txt") == b"new\n"
    assert git("rev-parse", "HEAD").decode().strip() == base
    assert not (workdir / "doc.txt").exists()
    target.remember(commit, "")
    assert target.recover(None, target.pending()) == commit
    import pytest

    with pytest.raises(worktree.WorktreeError, match="matching pending"):
        target.recover(base, target.pending())
    symlink = b"diff --git a/link b/link\nnew file mode 120000\n--- /dev/null\n+++ b/link\n@@ -0,0 +1 @@\n+doc.txt\n"
    with pytest.raises(worktree.WorktreeError, match="symlink"):
        worktree.commit_patch(workdir, base, symlink, 7)
    with pytest.raises(worktree.WorktreeError, match="apply"):
        worktree.commit_patch(workdir, base, b"malformed", 7)
    remote = tmp_path.parent / "remote.git"
    git("init", "--bare", str(remote))
    git("remote", "add", "origin", str(remote))
    monkeypatch.setattr(worktree.Target, "check_remote", lambda self: None)
    target.push(commit)
    assert target.remote_head() == commit
    assert target.recover(commit, target.pending()) == commit
    newer = git("commit-tree", f"{commit}^{{tree}}", "-p", commit, "-m", "newer").decode().strip()
    with pytest.raises(worktree.WorktreeError, match="push"):
        target.push(newer)
    assert target.remote_head() == commit
    worktree.cleanup(workdir, keep=False)
    assert not workdir.exists()


def test_origin_checks_fetch_and_push_urls(tmp_path):
    import subprocess

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("remote", "add", "origin", "https://github.com/O/R.git")
    assert worktree._remote_matches(tmp_path, "o/r")
    git("remote", "set-url", "--push", "origin", "https://github.com/other/r.git")
    assert not worktree._remote_matches(tmp_path, "o/r")
