"""ISSUE への結果の返信と、実行後の worktree の後片付け。

投稿と後片付けの失敗はログに残すだけで、作業結果（`result`）の成否には影響させない。
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from . import github, worktree
from .git_target import GitError

logger = logging.getLogger(__name__)


def build_issue_comment(result: dict, branch: str | None) -> str:
    """`branch` は、GitHub にあると確かめられた作業ブランチ。確かめられなければ None。"""
    session_line = (
        f"セッション識別子: {result['session_id']}"
        if result["session_id"]
        else "セッション識別子: (エージェント未起動)"
    )
    if result["success"]:
        return "\n".join(
            [
                "自動対応が完了しました。",
                "",
                session_line,
                f"作業ブランチ: {branch}",
                f"PR: {result['pr_url']}",
            ]
        )
    lines = ["自動対応に失敗しました。", "", session_line]
    if branch is not None:
        lines.append(f"作業ブランチ: {branch}")
    lines.append(f"エラー内容: {result['detail']}")
    return "\n".join(lines)


def report_and_cleanup(
    owner: str,
    repo: str,
    issue_number: int,
    branch: str | None,
    workdir: Path | None,
    result: dict,
) -> None:
    """成否を問わず ISSUE へコメントし、workdir が作られていれば後片付けする。"""
    body = build_issue_comment(result, branch)
    try:
        github.create_issue_comment(owner, repo, issue_number, body)
    except github.GitHubError as exc:
        logger.error(f"issue #{issue_number}: ISSUEコメント投稿に失敗しました: {exc}")

    if workdir is None:
        return
    try:
        worktree.cleanup(workdir, keep=not result["success"])
    except (GitError, OSError, subprocess.SubprocessError) as exc:
        logger.error(f"issue #{issue_number}: worktree後片付けに失敗しました: {exc}")
