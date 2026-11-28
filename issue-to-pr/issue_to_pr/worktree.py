"""Validate the target Git remote, stage Docker artifacts and publish a single branch."""

from __future__ import annotations

import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from uuid import uuid4

from .config import ISSUE_AGENT_ROOT

logger = logging.getLogger(__name__)

# Both the workflow checkout and, when present, its umbrella can be configured.
REPO_ROOT = ISSUE_AGENT_ROOT.parent.parent
OID = re.compile(r"[0-9a-f]{40,64}")
REGULAR_MODES = {b"000000", b"100644", b"100755"}


class WorktreeError(RuntimeError):
    pass


def _run_git(
    root: Path,
    *args: str,
    data: bytes | None = None,
    env: dict | None = None,
    allow_failure: bool = False,
) -> bytes:
    result = subprocess.run(
        [
            "git",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "core.protectNTFS=true",
            "-c",
            "core.protectHFS=true",
            "-C",
            str(root),
            *args,
        ],
        input=data,
        capture_output=True,
        env=env,
        timeout=35,
    )
    if result.returncode:
        if allow_failure:
            return b""
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise WorktreeError(f"git {args[0]} failed: {detail}")
    return result.stdout


def _git_text(root: Path, *args: str, **kwargs) -> str:
    return _run_git(root, *args, **kwargs).decode("utf-8").strip()


def branch_name(issue_number: int) -> str:
    if issue_number <= 0:
        raise WorktreeError("ISSUE number must be positive")
    return f"issue-agent/issue-{issue_number}"


def _remote_matches(root: Path, repository: str) -> bool:
    accepted = {
        f"https://github.com/{repository}",
        f"git@github.com:{repository}",
        f"ssh://git@github.com/{repository}",
    }
    for options in ([], ["--push"]):
        urls = _git_text(root, "remote", "get-url", "--all", *options, "origin", allow_failure=True)
        if len(urls.splitlines()) != 1 or urls.removesuffix(".git").lower() not in accepted:
            return False
    return True


def _oid(value: str) -> str:
    if not OID.fullmatch(value):
        raise WorktreeError("Git returned an invalid object ID")
    return value


@dataclass(frozen=True)
class Target:
    root: Path
    repository: str
    base: str
    base_sha: str
    branch: str

    @property
    def head_ref(self) -> str:
        return f"refs/heads/{self.branch}"

    @property
    def pending_ref(self) -> str:
        owner, repo = self.repository.split("/")
        return f"refs/issue-agent/{owner.lower()}/{repo.lower()}/{self.branch}"

    def remote_head(self) -> str | None:
        self.check_remote()
        out = _git_text(self.root, "ls-remote", "--refs", "origin", self.head_ref)
        return _oid(out.split("\t", 1)[0]) if out else None

    def check_remote(self) -> None:
        if not _remote_matches(self.root, self.repository.lower()):
            raise WorktreeError(
                "origin fetch and push URLs must match the configured GitHub repository"
            )

    def pending(self) -> str:
        return _git_text(
            self.root,
            "rev-parse",
            "--verify",
            self.pending_ref,
            allow_failure=True,
        )

    def recover(self, remote_head: str | None, pending: str) -> str | None:
        if remote_head is not None and remote_head != pending:
            raise WorktreeError(
                f"Remote branch {self.branch} exists without a matching pending commit"
            )
        if not pending:
            return None
        parent = _git_text(self.root, "rev-parse", f"{_oid(pending)}^")
        if remote_head:
            merge_base = _git_text(
                self.root, "merge-base", parent, self.base_sha, allow_failure=True
            )
            if merge_base != parent:
                raise WorktreeError("The pushed commit is based on a different base history")
        return pending if remote_head or parent == self.base_sha else None

    def remember(self, commit: str, previous: str) -> None:
        _run_git(self.root, "update-ref", self.pending_ref, _oid(commit), previous)

    def push(self, commit: str) -> None:
        self.check_remote()
        # An empty lease permits creation only, including when another writer races the push.
        _run_git(
            self.root,
            "push",
            "--no-follow-tags",
            "--recurse-submodules=no",
            f"--force-with-lease={self.head_ref}:",
            "--",
            "origin",
            f"{_oid(commit)}:{self.head_ref}",
        )


def resolve_target(owner: str, repo: str, base: str, issue_number: int) -> Target:
    repository = f"{owner}/{repo}"
    if not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repository):
        raise WorktreeError("Invalid GitHub repository identifier")
    branch = branch_name(issue_number)
    if base == branch:
        raise WorktreeError("The work branch must differ from the default branch")
    for root in (REPO_ROOT, REPO_ROOT.parent):
        if _remote_matches(root, repository.lower()):
            base_ref = f"refs/heads/{base}"
            _run_git(root, "check-ref-format", base_ref)
            fetched_ref = f"refs/issue-agent/fetch/{uuid4().hex}"
            try:
                _run_git(
                    root,
                    "fetch",
                    "--no-tags",
                    "--no-write-fetch-head",
                    "--no-recurse-submodules",
                    "origin",
                    f"{base_ref}:{fetched_ref}",
                )
                sha = _oid(_git_text(root, "rev-parse", "--verify", f"{fetched_ref}^{{commit}}"))
            finally:
                _run_git(root, "update-ref", "-d", fetched_ref, allow_failure=True)
            return Target(root, repository, base, sha, branch)
    raise WorktreeError(
        f"No local checkout has matching origin fetch and push URLs for {repository}"
    )


def create(target: Target, worktree_root: str) -> Path:
    root = (ISSUE_AGENT_ROOT / worktree_root).resolve()
    if root.is_relative_to(target.root.resolve()):
        if worktree_root != "../../../ai-worktrees":
            raise WorktreeError("worktree_root must be outside the target repository")
        # Keep the legacy default valid when the target is the umbrella checkout.
        root = target.root.parent / "ai-worktrees"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(mkdtemp(prefix=f"{target.branch.rsplit('/', 1)[-1]}-", dir=root))
    try:
        _run_git(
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
        _run_git(workdir, "read-tree", _oid(base_sha), env=env)
        _run_git(workdir, "apply", "--cached", "--whitespace=nowarn", "-", data=patch, env=env)
        raw = _run_git(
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
            raise WorktreeError("The Docker artifact contains no file changes")
        entries = raw[:-1].split(b"\0")
        for meta, path in zip(entries[::2], entries[1::2], strict=True):
            old_mode, new_mode, *_ = meta.removeprefix(b":").split()
            if {old_mode, new_mode} - REGULAR_MODES or path.lower() == b".gitmodules":
                raise WorktreeError("The Docker artifact changes a symlink or submodule")
        tree = _oid(_git_text(workdir, "write-tree", env=env))
        return _oid(
            _git_text(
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
    common = Path(_git_text(path, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    _run_git(path.parent, f"--git-dir={common}", "worktree", "remove", "--force", str(path))


def cleanup(path: Path, *, keep: bool) -> None:
    if keep:
        logger.info("Worktree preserved for diagnosis: %s", path)
        return
    remove(path)
