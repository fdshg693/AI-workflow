"""反復ごとの強制コミット（`--commit`）。

`dogfood/` で始まるブランチでだけ使う。各反復の後で workdir 配下の差分（state ファイルを除く）を
`git commit --no-verify` で確定し、トレーラ（`Run-Id:` / `Iteration:` など）で実行記録と結ぶ。
コミットの作成者は Git の設定のまま（identity や署名の設定は呼び出し側のリポジトリに任せる）。
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DOGFOOD_BRANCH_PREFIX = "dogfood/"
GIT_TIMEOUT_SECONDS = 60
SUBJECT_TASK_WIDTH = 60


class GitStepError(RuntimeError):
    """git コマンドが失敗した（コミットできない）。"""


@dataclass(frozen=True)
class RepoState:
    """workdir の Git の状態。is_repo が False なら他の値は意味を持たない。"""

    is_repo: bool
    branch: str | None = None  # detached HEAD では None
    head: str | None = None  # コミットが無いリポジトリでは None
    dirty: bool = False  # workdir 配下に、state ファイルを除いた未コミットの変更がある
    staged: bool = False  # リポジトリ全体でステージ済みの変更がある


def _git(
    workdir: Path, *args: str, check: bool = True, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=workdir,
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitStepError(f"git {' '.join(args)}: {exc}") from exc
    if check and done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()
        raise GitStepError(f"git {' '.join(args)} が失敗しました（{done.returncode}）: {detail}")
    return done


def pathspec(exclude: Sequence[str]) -> list[str]:
    """workdir（cwd）配下から state ファイルを除いたパス指定。"""
    return ["--", ".", *(f":(exclude){rel}" for rel in exclude)]


def repo_state(workdir: Path, exclude: Sequence[str] = ()) -> RepoState:
    if _git(workdir, "rev-parse", "--is-inside-work-tree", check=False).stdout.strip() != "true":
        return RepoState(is_repo=False)
    branch = _git(workdir, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    head = _git(workdir, "rev-parse", "--verify", "-q", "HEAD", check=False)
    status = _git(workdir, "status", "--porcelain", "--untracked-files=all", *pathspec(exclude))
    staged = _git(workdir, "diff", "--cached", "--quiet", check=False)
    return RepoState(
        is_repo=True,
        branch=branch.stdout.strip() or None if branch.returncode == 0 else None,
        head=head.stdout.strip() or None if head.returncode == 0 else None,
        dirty=bool(status.stdout.strip()),
        staged=staged.returncode != 0,
    )


def check_commit_ready(workdir: Path, exclude: Sequence[str] = ()) -> str | None:
    """`--commit` で起動できるなら None、できなければ理由を返す。"""
    try:
        state = repo_state(workdir, exclude)
    except GitStepError as exc:
        return str(exc)
    if not state.is_repo:
        return f"{workdir} は Git のワークツリーではありません"
    if state.branch is None or not state.branch.startswith(DOGFOOD_BRANCH_PREFIX):
        return (
            f"--commit は {DOGFOOD_BRANCH_PREFIX} で始まるブランチでだけ使えます"
            f"（今: {state.branch or 'detached HEAD'}）"
        )
    if state.dirty or state.staged:
        excluded = "・".join(exclude)
        return (
            "開始時に未コミットの変更があります（"
            + (f"{excluded} 以外。" if excluded else "")
            + "1 回目のコミットに混ざるため、コミットか退避をしてから起動してください）"
        )
    return None


def build_message(workflow: str, iteration: int, summary: str, trailers: Mapping[str, Any]) -> str:
    """件名 `dogfood(<workflow>): iter <N> <summary>` と、値が None でないトレーラの本文。"""
    summary = " ".join(summary.split())
    if len(summary) > SUBJECT_TASK_WIDTH:
        summary = summary[: SUBJECT_TASK_WIDTH - 1] + "…"
    subject = f"dogfood({workflow}): iter {iteration} {summary}".rstrip()
    lines = [f"{key}: {value}" for key, value in trailers.items() if value is not None]
    return subject + ("\n\n" + "\n".join(lines) if lines else "")


_SHORTSTAT = re.compile(r"(\d+) (file|insertion|deletion)")


def _shortstat(text: str) -> dict[str, int]:
    counts = {"files_changed": 0, "insertions": 0, "deletions": 0}
    key = {"file": "files_changed", "insertion": "insertions", "deletion": "deletions"}
    for number, kind in _SHORTSTAT.findall(text):
        counts[key[kind]] = int(number)
    return counts


def commit_iteration(
    workdir: Path, message: str, exclude: Sequence[str] = ()
) -> dict[str, Any] | None:
    """workdir 配下の差分（exclude を除く）があればコミットし、ハッシュ・件名・変更行数を返す。

    差分が無ければ None。git が失敗したら GitStepError。
    """
    _git(workdir, "add", "-A", *pathspec(exclude))
    if _git(workdir, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return None
    _git(workdir, "commit", "--no-verify", "--quiet", "-F", "-", stdin=message)
    sha = _git(workdir, "rev-parse", "HEAD").stdout.strip()
    stat = _git(workdir, "show", "--shortstat", "--format=", sha).stdout
    return {"hash": sha, "subject": message.splitlines()[0], **_shortstat(stat)}
