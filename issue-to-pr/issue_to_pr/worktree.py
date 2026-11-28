"""使い捨ての detached worktree の作成、Docker の差分の検証とコミット、後片付け。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from .config import ISSUE_TO_PR_ROOT
from .git_target import GitError, Target, git_text, object_id, run_git

logger = logging.getLogger(__name__)

REGULAR_MODES = {b"000000", b"100644", b"100755"}


def resolve_worktree_root(worktree_root: str, target_root: Path) -> Path:
    """設定の worktree_root を絶対パスにする。相対パスは issue-to-pr のディレクトリ基準。

    対象 checkout の内側は拒否する。既定値 `../../../ai-worktrees` は
    `workflow/issue-to-pr` から 3 つ上（アンブレラの親）の `ai-worktrees` に解決する。
    """
    root = (ISSUE_TO_PR_ROOT / worktree_root).resolve()
    if root.is_relative_to(target_root.resolve()):
        raise GitError("worktree_root must be outside the target repository")
    return root


def create(target: Target, worktree_root: str) -> Path:
    root = resolve_worktree_root(worktree_root, target.root)
    root.mkdir(parents=True, exist_ok=True)
    path = Path(mkdtemp(prefix=f"{target.branch.rsplit('/', 1)[-1]}-", dir=root))
    try:
        run_git(
            target.root, "worktree", "add", "--detach", "--no-checkout", str(path), target.base_sha
        )
    except Exception:
        path.rmdir()
        raise
    return path


def commit_patch(workdir: Path, base_sha: str, patch: bytes, issue_number: int) -> str:
    """Use a temporary index. Artifact paths are never checked out or used as shell inputs."""
    with TemporaryDirectory() as temp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temp) / "index")}
        run_git(workdir, "read-tree", object_id(base_sha), env=env)
        run_git(workdir, "apply", "--cached", "--whitespace=nowarn", "-", data=patch, env=env)
        raw = run_git(
            workdir,
            "diff-index",
            "--cached",
            "--raw",
            "-z",
            "--no-renames",
            base_sha,
            "--",
            env=env,
        )
        if not raw:
            raise GitError("The Docker artifact contains no file changes")
        entries = raw[:-1].split(b"\0")
        for meta, path in zip(entries[::2], entries[1::2], strict=True):
            old_mode, new_mode, *_ = meta.removeprefix(b":").split()
            if {old_mode, new_mode} - REGULAR_MODES or path.lower() == b".gitmodules":
                raise GitError("The Docker artifact changes a symlink or submodule")
        tree = object_id(git_text(workdir, "write-tree", env=env))
        return object_id(
            git_text(
                workdir,
                "commit-tree",
                tree,
                "-p",
                base_sha,
                "-m",
                f"Apply automated changes for issue #{issue_number}",
                env=env,
            )
        )


def remove(path: Path) -> None:
    common = Path(git_text(path, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    run_git(path.parent, f"--git-dir={common}", "worktree", "remove", "--force", str(path))


def cleanup(path: Path, *, keep: bool) -> None:
    if keep:
        logger.info("Worktree preserved for diagnosis: %s", path)
        return
    remove(path)
