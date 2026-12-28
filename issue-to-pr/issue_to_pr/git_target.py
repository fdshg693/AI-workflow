"""対象 checkout の特定と、作業ブランチの保留 ref・push。

GitHub 上に見える識別子（作業ブランチ `issue-agent/issue-<N>`、保留 ref `refs/issue-agent/…`）は
既存の PR と中断した試行の再開に使われるため、パッケージ名を変えても旧名のまま変えない。
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .config import ISSUE_TO_PR_ROOT

# --checkout が無いとき、起動したフォルダの次に、workflow/ とその親（アンブレラ）を候補にする。
REPO_ROOT = ISSUE_TO_PR_ROOT.parent
REPOSITORY = re.compile(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+")
OID = re.compile(r"[0-9a-f]{40,64}")
GIT_TIMEOUT_SECONDS = 35


class GitError(RuntimeError):
    """Git の失敗や、検証で拒否した Git 状態に送出する。"""


def run_git(
    root: Path,
    *args: str,
    data: bytes | None = None,
    env: dict | None = None,
    allow_failure: bool = False,
) -> bytes:
    try:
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
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        # The exception text holds the whole command, including local paths; errors reach the ISSUE.
        raise GitError(f"git {args[0]} timed out after {GIT_TIMEOUT_SECONDS} seconds") from exc
    if result.returncode:
        if allow_failure:
            return b""
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise GitError(f"git {args[0]} failed: {detail}")
    return result.stdout


def git_text(root: Path, *args: str, **kwargs) -> str:
    return run_git(root, *args, **kwargs).decode("utf-8").strip()


def object_id(value: str) -> str:
    if not OID.fullmatch(value):
        raise GitError("Git returned an invalid object ID")
    return value


def split_repository(repository: str) -> tuple[str, str]:
    """`owner/repo` を検証して分ける。外部入力として扱う。"""
    if not REPOSITORY.fullmatch(repository):
        raise ValueError(f"owner/repo の形式で指定してください: {repository}")
    owner, repo = repository.split("/")
    return owner, repo


def branch_name(issue_number: int) -> str:
    if issue_number <= 0:
        raise GitError("ISSUE number must be positive")
    # Keeps the pre-rename name: it is the GitHub branch of existing PRs (see module docstring).
    return f"issue-agent/issue-{issue_number}"


def _remote_matches(root: Path, repository: str) -> bool:
    accepted = {
        f"https://github.com/{repository}",
        f"git@github.com:{repository}",
        f"ssh://git@github.com/{repository}",
    }
    for options in ([], ["--push"]):
        urls = git_text(root, "remote", "get-url", "--all", *options, "origin", allow_failure=True)
        if len(urls.splitlines()) != 1 or urls.removesuffix(".git").lower() not in accepted:
            return False
    return True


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
        # Keeps the pre-rename namespace: it is externally visible (see module docstring).
        return f"refs/issue-agent/{owner.lower()}/{repo.lower()}/{self.branch}"

    def remote_head(self) -> str | None:
        self.check_remote()
        out = git_text(self.root, "ls-remote", "--refs", "origin", self.head_ref)
        return object_id(out.split("\t", 1)[0]) if out else None

    def check_remote(self) -> None:
        if not _remote_matches(self.root, self.repository.lower()):
            raise GitError("origin fetch and push URLs must match the configured GitHub repository")

    def pending(self) -> str:
        return git_text(
            self.root,
            "rev-parse",
            "--verify",
            self.pending_ref,
            allow_failure=True,
        )

    def recover(self, remote_head: str | None, pending: str) -> str | None:
        if remote_head is not None and remote_head != pending:
            raise GitError(f"Remote branch {self.branch} exists without a matching pending commit")
        if not pending:
            return None
        parent = git_text(self.root, "rev-parse", f"{object_id(pending)}^")
        if remote_head:
            merge_base = git_text(
                self.root, "merge-base", parent, self.base_sha, allow_failure=True
            )
            if merge_base != parent:
                raise GitError("The pushed commit is based on a different base history")
        return pending if remote_head or parent == self.base_sha else None

    def remember(self, commit: str, previous: str) -> None:
        run_git(self.root, "update-ref", self.pending_ref, object_id(commit), previous)

    def push(self, commit: str) -> None:
        self.check_remote()
        # An empty lease permits creation only, including when another writer races the push.
        run_git(
            self.root,
            "push",
            "--no-follow-tags",
            "--recurse-submodules=no",
            f"--force-with-lease={self.head_ref}:",
            "--",
            "origin",
            f"{object_id(commit)}:{self.head_ref}",
        )


def _toplevel(path: Path) -> Path | None:
    top = git_text(path, "rev-parse", "--show-toplevel", allow_failure=True)
    return Path(top) if top else None


def find_checkout(repository: str, checkout: Path | None = None) -> Path:
    """origin が `repository` と一致する手元の clone。

    `checkout` を指定したら、それだけを照合する。合わなくてもほかは探さない。
    エラーは ISSUE に投稿されるので、手元のパスを書かない。
    """
    if checkout is not None:
        root = _toplevel(checkout)
        if root is None:
            raise GitError("--checkout is not inside a Git worktree")
        if not _remote_matches(root, repository.lower()):
            raise GitError(f"origin fetch and push URLs of --checkout do not match {repository}")
        return root
    for root in (_toplevel(Path.cwd()), REPO_ROOT, REPO_ROOT.parent):
        if root is not None and _remote_matches(root, repository.lower()):
            return root
    raise GitError(
        f"No local checkout has matching origin fetch and push URLs for {repository}. "
        "Pass --checkout with the path of its local clone"
    )


def resolve_target(
    owner: str, repo: str, base: str, issue_number: int, checkout: Path | None = None
) -> Target:
    repository = f"{owner}/{repo}"
    if not REPOSITORY.fullmatch(repository):
        raise GitError("Invalid GitHub repository identifier")
    branch = branch_name(issue_number)
    if base == branch:
        raise GitError("The work branch must differ from the default branch")
    root = find_checkout(repository, checkout)
    base_ref = f"refs/heads/{base}"
    run_git(root, "check-ref-format", base_ref)
    fetched_ref = f"refs/issue-agent/fetch/{uuid4().hex}"
    try:
        run_git(
            root,
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            "--no-recurse-submodules",
            "origin",
            f"{base_ref}:{fetched_ref}",
        )
        sha = object_id(git_text(root, "rev-parse", "--verify", f"{fetched_ref}^{{commit}}"))
    finally:
        run_git(root, "update-ref", "-d", fetched_ref, allow_failure=True)
    return Target(root, repository, base, sha, branch)
