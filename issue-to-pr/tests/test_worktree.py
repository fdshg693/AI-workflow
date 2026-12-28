from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from issue_to_pr import worktree
from issue_to_pr.git_target import GitError, Target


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


def test_worktree_root_inside_the_target_is_rejected(tmp_path) -> None:
    target = tmp_path / "target"
    for inside in (target, target / "trees", tmp_path / "x" / ".." / "target" / "trees"):
        with pytest.raises(GitError, match="outside the target"):
            worktree.resolve_worktree_root(str(inside), target)
    outside = tmp_path / "target-trees"
    assert worktree.resolve_worktree_root(str(outside), target) == outside.resolve()


def test_docker_patch_is_committed_in_a_temporary_index(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args])

    git("init", "-q")
    git("config", "user.email", "issue-to-pr@example.test")
    git("config", "user.name", "Issue To PR")
    (tmp_path / "doc.txt").write_text("base\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD").decode().strip()
    target = Target(tmp_path, "o/r", "main", base, "issue-agent/issue-7")
    workdir = worktree.create(target, str(tmp_path.parent / "worktrees"))

    (tmp_path / "doc.txt").write_text("new\n")
    patch = git("diff", "--binary")
    commit = worktree.commit_patch(workdir, base, patch, 7)

    assert git("show", f"{commit}:doc.txt") == b"new\n"
    assert git("rev-parse", "HEAD").decode().strip() == base
    assert not (workdir / "doc.txt").exists()
    worktree.cleanup(workdir, keep=False)
    assert not workdir.exists()


def test_commit_patch_rejects_symlinks_and_malformed_patches(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args])

    git("init", "-q")
    git("config", "user.email", "issue-to-pr@example.test")
    git("config", "user.name", "Issue To PR")
    (tmp_path / "doc.txt").write_text("base\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD").decode().strip()
    target = Target(tmp_path, "o/r", "main", base, "issue-agent/issue-7")
    workdir = worktree.create(target, str(tmp_path.parent / "worktrees"))

    symlink = (
        b"diff --git a/link b/link\nnew file mode 120000\n--- /dev/null\n"
        b"+++ b/link\n@@ -0,0 +1 @@\n+doc.txt\n"
    )
    with pytest.raises(GitError, match="symlink"):
        worktree.commit_patch(workdir, base, symlink, 7)
    with pytest.raises(GitError, match="apply"):
        worktree.commit_patch(workdir, base, b"malformed", 7)
    worktree.cleanup(workdir, keep=False)
