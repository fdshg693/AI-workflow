"""Run one authorized ISSUE and report the verified host-side PR result."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from pathlib import Path
from time import monotonic

from claude_docker.runner import DockerRunError

from . import dispatch, github_ops, worktree
from .config import Config
from .environment import load_environment

logger = logging.getLogger(__name__)


def _build_issue_comment(result: dict, branch: str | None) -> str:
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


def _report_and_cleanup(
    config: Config, issue_number: int, branch: str, workdir: Path | None, result: dict
) -> None:
    """成否を問わずISSUEへコメントし、workdirが作られていれば後片付けする。

    コメント投稿・worktree後片付けそのものの失敗はログに残すのみで、`result`の
    成否（実際の作業結果）には影響させない。
    """
    body = _build_issue_comment(result, branch if workdir is not None else None)
    try:
        github_ops.create_issue_comment(config.owner, config.repo, issue_number, body)
    except github_ops.GitHubOpsError as exc:
        logger.error(f"issue #{issue_number}: ISSUEコメント投稿に失敗しました: {exc}")

    if workdir is None:
        return
    try:
        worktree.cleanup(workdir, keep=not result["success"])
    except (worktree.WorktreeError, OSError, subprocess.SubprocessError) as exc:
        logger.error(f"issue #{issue_number}: worktree後片付けに失敗しました: {exc}")


def run_worker(config: Config, issue_number: int) -> dict:
    result = {
        "issue_number": issue_number,
        "success": False,
        "session_id": None,
        "commit_count": 0,
        "pr_url": None,
        "detail": "",
    }
    deadline = monotonic() + config.worker_timeout_seconds
    branch = worktree.branch_name(issue_number)
    workdir: Path | None = None

    try:
        issue = github_ops.get_issue(config.owner, config.repo, issue_number)
        labels = [label["name"] for label in issue.get("labels", [])]
        tool_label = dispatch.resolve_tool_label(labels)
        model = dispatch.resolve_model_label(labels, config)
        handler = dispatch.resolve_handler(tool_label)

        base = github_ops.get_default_branch(config.owner, config.repo)
        target = worktree.resolve_target(config.owner, config.repo, base, issue_number)
        pr = github_ops.get_pr_for_branch(config.owner, config.repo, branch, base)
        if pr is None:
            remote_head = target.remote_head()
            pending = target.pending()
            commit = target.recover(remote_head, pending)
            if commit is None:
                workdir = worktree.create(target, config.worktree_root)
                logger.info("issue #%s: starting Docker (model=%s)", issue_number, model)
                invocation = handler(
                    issue=issue,
                    workdir=workdir,
                    model=model,
                    config=config,
                    deadline=deadline,
                )
                result["session_id"] = invocation.session_id
                if invocation.is_error:
                    raise worktree.WorktreeError(
                        f"エージェントが異常終了しました（subtype={invocation.subtype}）"
                    )
                if not invocation.patch:
                    raise worktree.WorktreeError("Docker 実行から変更差分が返りませんでした")
                commit = worktree.commit_patch(
                    workdir, target.base_sha, invocation.patch, issue_number
                )
                target.remember(commit, pending)
                logger.info("issue #%s: validated commit %s", issue_number, commit)

            result["commit_count"] = 1
            if not remote_head:
                try:
                    target.push(commit)
                except worktree.WorktreeError:
                    if target.remote_head() != commit:
                        raise
            try:
                github_ops.create_pr(config.owner, config.repo, branch, base, issue_number)
            except github_ops.GitHubOpsError:
                # A retry or a concurrent worker can already have created this PR.
                pr = github_ops.get_pr_for_branch(config.owner, config.repo, branch, base)
                if pr is None:
                    raise
            else:
                pr = github_ops.get_pr_for_branch(config.owner, config.repo, branch, base)
            if pr is None:
                raise github_ops.GitHubOpsError("GitHub 上で対象 PR を確認できませんでした")

        result.update(success=True, pr_url=pr["url"], detail=f"PR を確認しました: {pr['url']}")
    except dispatch.DispatchError as exc:
        result["detail"] = str(exc)
    except (
        DockerRunError,
        github_ops.GitHubOpsError,
        worktree.WorktreeError,
        subprocess.SubprocessError,
        ValueError,
    ) as exc:
        result["detail"] = f"実行時エラー: {exc}"
    except Exception as exc:
        result["detail"] = f"想定外のエラー: {exc}"

    _report_and_cleanup(config, issue_number, branch, workdir, result)
    return result


def main() -> None:
    load_environment()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr
    )
    parser = argparse.ArgumentParser(
        description="ISSUE 1 件を Docker で処理し、GitHub 上の PR を確認する worker"
    )
    parser.add_argument("--issue-number", type=int, required=True)
    args = parser.parse_args()

    config = Config.from_env()
    result = run_worker(config, args.issue_number)
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result["success"] else 1)


if __name__ == "__main__":
    main()
