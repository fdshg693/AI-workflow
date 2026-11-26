"""1 周期分の ISSUE を検知・認可し、未試行の ISSUE を同期処理する。"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from ai_schedule.runner import RunResult, run_command

from . import github_ops
from .attempt_store import ISSUE_AGENT_ROOT, AttemptStore, resolve_db_path
from .config import MonitorConfig
from .environment import load_environment

logger = logging.getLogger(__name__)


def resolve_log_dir(raw_path: str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else ISSUE_AGENT_ROOT / path


def _handle_unsupported_label(
    store: AttemptStore, config: MonitorConfig, issue_number: int, label: str
) -> None:
    if not store.record_attempt_start(issue_number):
        return
    detail = f"未対応のツールラベルです: {label}"
    try:
        github_ops.create_issue_comment(
            config.owner,
            config.repo,
            issue_number,
            body=f"`{label}` は現時点で対応していないツールラベルのため、自動処理をスキップしました。",
        )
    except (github_ops.GitHubOpsError, OSError) as exc:
        detail += f"（通知失敗: {exc}）"
    store.record_attempt_result(issue_number, success=False, detail=detail)
    logger.info(f"issue #{issue_number}: {detail}")


def _is_authorized(config: MonitorConfig, actor: str | None) -> bool:
    if actor is None:
        return False
    allowed = (
        config.allowed_logins
        if config.allowed_logins is not None
        else github_ops.get_collaborator_logins(config.owner, config.repo)
    )
    return actor in allowed


def _run_issue(
    config: MonitorConfig, argv: list[str], issue_number: int, log_dir: Path
) -> tuple[bool, str, str | None]:
    timeout = config.worker_timeout_seconds
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_file = log_dir / f"issue-{issue_number}-{timestamp}.log"

    try:
        result = run_command(argv, timeout_seconds=timeout)
    except OSError as exc:
        result = RunResult(launch_error=exc)
    if result.launch_error is not None:
        detail = f"command launch failed: {result.launch_error}"
    elif result.timed_out:
        detail = f"command timed out after {timeout}s"
    else:
        detail = f"command exited with code {result.returncode}"
    success = result.returncode == 0

    output = result.stdout + result.stderr
    if result.launch_error is not None or result.timed_out:
        output += b"\n" + detail.encode("utf-8", errors="backslashreplace") + b"\n"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file.write_bytes(output)
    except OSError as exc:
        return success, f"{detail} (log write failed: {exc})", None
    return success, detail, str(log_file)


def process_issue(
    store: AttemptStore, config: MonitorConfig, issue: dict, label: str, log_dir: Path
) -> bool:
    """コマンドの起動を試みた場合は True を返す（1 周期の上限カウント用）。"""
    issue_number = issue.get("number")
    if type(issue_number) is not int or not 0 < issue_number <= 2**63 - 1:
        logger.warning("不正な ISSUE 番号を含む検索結果をスキップ")
        return False

    actor = github_ops.get_last_label_actor(config.owner, config.repo, issue_number, label)
    if not _is_authorized(config, actor):
        logger.info(f"issue #{issue_number}: ラベル付与者({actor})が未認可のためスキップ")
        return False

    if label not in config.supported_tool_labels:
        _handle_unsupported_label(store, config, issue_number, label)
        return False

    argv = config.resolve_command(issue_number)
    if not store.record_attempt_start(issue_number):
        logger.info(f"issue #{issue_number}: 試行済みのためスキップ（1 ISSUE = 1回までの制限）")
        return False

    logger.info(f"issue #{issue_number}: コマンド起動")
    success, detail, log_file = _run_issue(config, argv, issue_number, log_dir)
    store.record_attempt_result(issue_number, success=success, detail=detail, log_file=log_file)
    logger.info(f"issue #{issue_number}: {detail} (log: {log_file})")
    return True


def check_once(store: AttemptStore, config: MonitorConfig) -> None:
    log_dir = resolve_log_dir(config.log_dir)
    processed = 0
    for label in config.tracked_tool_labels:
        if processed >= config.max_issues_per_cycle:
            break
        issues = github_ops.list_issues_with_label(config.owner, config.repo, label)
        logger.info(f"label={label}: {len(issues)}件のopen issueを検出")
        for issue in issues:
            if processed >= config.max_issues_per_cycle:
                logger.info(
                    f"1周期あたりの上限(max_issues_per_cycle={config.max_issues_per_cycle})に"
                    "達したため、残りは次回チェックへ持ち越し"
                )
                break
            if process_issue(store, config, issue, label, log_dir):
                processed += 1


def main() -> None:
    load_environment()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
    )
    config = MonitorConfig.from_env()
    store = AttemptStore(resolve_db_path(config.state_db_path))
    logger.info(f"checking {config.owner}/{config.repo} for labels {config.tracked_tool_labels}")
    check_once(store, config)


if __name__ == "__main__":
    main()
