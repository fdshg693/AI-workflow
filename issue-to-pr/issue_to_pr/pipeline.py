"""認可済みの ISSUE 1 件を処理する。

ISSUE 取得 → Docker での変更 → 差分の検証とコミット → push → PR の確認 → ISSUE への返信と後片付け。
PR を確認できた時点で成功とし、それ以外は失敗として結果を返す。
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from time import monotonic

from claude_docker.runner import DockerRunError

from . import agent, git_target, github, worktree
from .config import Config
from .git_target import GitError
from .github import GitHubError
from .report import report_and_cleanup

logger = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    """エージェントの実行結果が、PR を作れる状態ではない。"""


def run(config: Config, repository: str, issue_number: int, checkout: Path | None = None) -> dict:
    owner, repo = git_target.split_repository(repository)
    result = {
        "issue_number": issue_number,
        "success": False,
        "session_id": None,
        "commit_count": 0,
        "pr_url": None,
        "detail": "",
    }
    deadline = monotonic() + config.limits.total_timeout_seconds
    branch = git_target.branch_name(issue_number)
    workdir: Path | None = None
    # True once GitHub is known to have the work branch; unrelated to whether a worktree exists.
    branch_on_github = False

    try:
        issue = github.get_issue(owner, repo, issue_number)
        labels = [label["name"] for label in issue.get("labels", [])]
        model = agent.resolve_model_label(labels, config)

        base = github.get_default_branch(owner, repo)
        target = git_target.resolve_target(owner, repo, base, issue_number, checkout)
        pr = github.get_pr_for_branch(owner, repo, branch, base)
        branch_on_github = pr is not None
        if pr is None:
            remote_head = target.remote_head()
            branch_on_github = remote_head is not None
            pending = target.pending()
            commit = target.recover(remote_head, pending)
            if commit is None:
                workdir = worktree.create(target, config.paths.worktree_root)
                logger.info("issue #%s: starting Docker (model=%s)", issue_number, model)
                invocation = agent.run_agent(
                    issue=issue,
                    workdir=workdir,
                    model=model,
                    config=config,
                    deadline=deadline,
                )
                result["session_id"] = invocation.session_id
                if invocation.is_error:
                    raise PipelineError(
                        f"エージェントが異常終了しました（subtype={invocation.subtype}）"
                    )
                if not invocation.patch:
                    raise PipelineError("Docker 実行から変更差分が返りませんでした")
                commit = worktree.commit_patch(
                    workdir, target.base_sha, invocation.patch, issue_number
                )
                target.remember(commit, pending)
                logger.info("issue #%s: validated commit %s", issue_number, commit)

            result["commit_count"] = 1
            if not remote_head:
                try:
                    target.push(commit)
                except GitError:
                    pushed_head = target.remote_head()
                    branch_on_github = pushed_head is not None
                    if pushed_head != commit:
                        raise
                branch_on_github = True
            try:
                github.create_pr(owner, repo, branch, base, issue_number)
            except GitHubError:
                # A retry or a concurrent worker can already have created this PR.
                pr = github.get_pr_for_branch(owner, repo, branch, base)
                if pr is None:
                    raise
            else:
                pr = github.get_pr_for_branch(owner, repo, branch, base)
            if pr is None:
                raise GitHubError("GitHub 上で対象 PR を確認できませんでした")

        result.update(success=True, pr_url=pr["url"], detail=f"PR を確認しました: {pr['url']}")
    except agent.ModelLabelError as exc:
        result["detail"] = str(exc)
    except (
        DockerRunError,
        GitHubError,
        GitError,
        PipelineError,
        subprocess.SubprocessError,
        ValueError,
    ) as exc:
        result["detail"] = f"実行時エラー: {exc}"
    except Exception as exc:
        result["detail"] = f"想定外のエラー: {exc}"

    report_and_cleanup(
        owner, repo, issue_number, branch if branch_on_github else None, workdir, result
    )
    return result
