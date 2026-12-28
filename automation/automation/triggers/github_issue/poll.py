"""1 周期分の ISSUE を検知・認可し、未試行の ISSUE に route のコマンドを 1 回だけ起動する。

周期の流れ:
1. routes の順にラベルで open の ISSUE を検索する。
2. ラベルの最後の付与者を認可する。未認可の ISSUE は試行記録を作らずに飛ばす。
3. 試行開始を原子的に記録する。既に試行済みなら飛ばす（1 ISSUE = 1 回まで）。
4. route のコマンドを共通ランナーで同期実行し、終了コード・ログ・タイムアウトを記録する。

起動を試みた件数（ステップ 4 に進んだ件数）を ``max_issues_per_cycle`` と比べる。
ISSUE に複数の route のラベルが付いていても、試行は ISSUE 単位で 1 回だけなので、
routes の先頭に近いラベルの route だけが起動する。

下見（``preview``）は同じ判定（``_issue_number``・``_judge``）を通し、試行を「記録する」代わりに
記録を「見るだけ」にする。何も起動せず、何も書かず、ログも出さない（表示は呼び出し側が持つ）。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from ...runner import run_command, save_log
from . import github
from .attempts import AttemptStore, read_attempts
from .authorize import is_authorized
from .config import GithubIssueConfig, Route

logger = logging.getLogger(__name__)

MAX_ISSUE_NUMBER = 2**63 - 1

Verdict = Literal["launch", "unauthorized", "attempted"]


@dataclass(frozen=True)
class Preview:
    """下見の 1 件。``outcome`` は ``launch`` 以外なら飛ばす理由。"""

    label: str
    issue_number: int | None
    """検索結果の番号が不正なら None（``outcome`` は ``invalid``）。"""
    outcome: Verdict | Literal["limit", "invalid"]
    actor: str | None = None


def _issue_number(issue: dict) -> int | None:
    """検索結果の ISSUE 番号。不正なら None。"""
    number = issue.get("number")
    if type(number) is not int or not 0 < number <= MAX_ISSUE_NUMBER:
        return None
    return number


def _judge(
    config: GithubIssueConfig,
    route: Route,
    issue_number: int,
    claim: Callable[[int], bool],
) -> tuple[Verdict, str | None]:
    """認可 → 試行済みの順に判定し、(判定, ラベルを最後に付けた人) を返す。

    ``claim`` は未試行なら True を返す。本番は試行開始の記録、下見は記録を見るだけの関数を渡す。
    """
    actor = github.get_last_label_actor(config.owner, config.repo, issue_number, route.label)
    if not is_authorized(config, actor):
        return "unauthorized", actor
    if not claim(issue_number):
        return "attempted", actor
    return "launch", actor


def _launch(
    config: GithubIssueConfig, route: Route, issue_number: int, base_dir: Path
) -> tuple[bool, str, str | None]:
    """route のコマンドを起動し、(成功したか, 結果の説明, ログファイル) を返す。"""
    resolved = route.resolve(
        {
            "repository": config.repository,
            "issue_number": str(issue_number),
            "label": route.label,
        },
        base_dir,
    )
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_file = config.log_dir / f"issue-{issue_number}-{timestamp}.log"

    result = run_command(resolved.argv, cwd=resolved.cwd, timeout_seconds=resolved.timeout_seconds)
    if result.launch_error is not None:
        detail = f"command launch failed: {result.launch_error}"
    elif result.timed_out:
        detail = f"command timed out after {resolved.timeout_seconds:g}s"
    else:
        detail = f"command exited with code {result.returncode}"
    success = result.returncode == 0

    try:
        save_log(result, log_file, detail)
    except OSError as exc:
        return success, f"{detail} (log write failed: {exc})", None
    return success, detail, str(log_file)


def _process_issue(
    store: AttemptStore,
    config: GithubIssueConfig,
    route: Route,
    issue: dict,
    base_dir: Path,
) -> bool:
    """起動を試みた場合は True を返す（周期の上限カウント用）。"""
    issue_number = _issue_number(issue)
    if issue_number is None:
        logger.warning("不正な ISSUE 番号を含む検索結果をスキップします")
        return False

    verdict, actor = _judge(config, route, issue_number, store.record_attempt_start)
    if verdict == "unauthorized":
        logger.info("issue #%s: ラベル付与者(%s)が未認可のためスキップ", issue_number, actor)
        return False
    if verdict == "attempted":
        logger.info("issue #%s: 試行済みのためスキップ（1 ISSUE = 1 回までの制限）", issue_number)
        return False

    logger.info("issue #%s: コマンドを起動 (label=%s)", issue_number, route.label)
    success, detail, log_file = _launch(config, route, issue_number, base_dir)
    store.record_attempt_result(issue_number, success=success, detail=detail, log_file=log_file)
    logger.info("issue #%s: %s (log: %s)", issue_number, detail, log_file)
    return True


def poll(config: GithubIssueConfig, store: AttemptStore, base_dir: Path) -> None:
    """1 周期分だけ処理する。``base_dir`` は route の相対 ``cwd`` の基準（設定ファイルのディレクトリ）。"""
    logger.info(
        "checking %s for labels %s", config.repository, [route.label for route in config.routes]
    )
    started = 0
    for route in config.routes:
        if started >= config.max_issues_per_cycle:
            break
        issues = github.list_issues_with_label(config.owner, config.repo, route.label)
        logger.info("label=%s: %d 件の open issue を検出", route.label, len(issues))
        for issue in issues:
            if started >= config.max_issues_per_cycle:
                logger.info(
                    "1 周期あたりの上限(max_issues_per_cycle=%d)に達したため、残りは次回へ持ち越し",
                    config.max_issues_per_cycle,
                )
                break
            if _process_issue(store, config, route, issue, base_dir):
                started += 1


def preview(config: GithubIssueConfig) -> Iterator[Preview]:
    """次の ``poll`` が起動する ISSUE と飛ばす ISSUE を、判定できた順に返す。

    本番と違い、上限に達した後も残りの ISSUE と route を判定する。起動する・試行済み・上限と
    決まった ISSUE は後の route では返さない。未認可はラベルごとに返す（認可はラベルごとなので、
    後の route で起動することがある）。
    """
    attempted = {attempt["issue_number"] for attempt in read_attempts(config.state_db_path)}
    decided: set[int] = set()
    started = 0
    for route in config.routes:
        for issue in github.list_issues_with_label(config.owner, config.repo, route.label):
            number = _issue_number(issue)
            if number is None:
                yield Preview(route.label, None, "invalid")
                continue
            if number in decided:
                continue
            outcome, actor = _judge(config, route, number, lambda n: n not in attempted)
            if outcome != "unauthorized":
                decided.add(number)
            if outcome == "launch":
                if started < config.max_issues_per_cycle:
                    started += 1
                else:
                    outcome = "limit"
            yield Preview(route.label, number, outcome, actor)
