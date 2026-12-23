"""logs/agent.jsonl への 1 実行 1 行の記録（coding-conventions §7）。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agentflow.common.interface import AgentResult


def build_record(
    *,
    workflow: str,
    component: str,
    core: str,
    alias: str,
    catalog_id: str,
    provider: str | None,
    run_id: str | None = None,
    iteration: int | None = None,
    workdir: str | None = None,
) -> dict[str, Any]:
    """実行前に分かる項目で 1 行を作る。結果は apply_result / 例外時は outcome を直接書き込む。

    run_id / iteration は反復ワークフローの起動単位の記録（common/run_record.py）と結ぶ値。無ければ null。
    """
    return {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "run_id": run_id,
        "iteration": iteration,
        "workflow": workflow,
        "component": component,
        "core": core,
        "requested_alias": alias,
        "catalog_id": catalog_id,
        "provider": provider,
        "workdir": workdir,
        "outcome": "no_result",  # success / failed / timeout / limit_exceeded / cancelled
        "terminal_reason": "no_result",
        "model": None,  # SDK が返した解決後の ID
        "session_id": None,
        "num_turns": None,
        "usage": {},
        "cost_usd": None,
        "duration_ms": None,
        "violations": [],
        "error": None,
        "error_kind": None,  # usage_limit / overloaded / auth（AgentResult.error_kind）
        "retry_at": None,
        "extra": {},
    }


def apply_result(record: dict[str, Any], result: AgentResult) -> None:
    record.update(
        outcome=result.status,
        terminal_reason=result.terminal_reason or result.status,
        model=result.model,
        session_id=result.session_id,
        num_turns=result.num_turns,
        usage=dict(result.usage),
        cost_usd=result.cost_usd,
        violations=list(result.violations),
        error_kind=result.error_kind,
        retry_at=result.retry_at,
        extra=dict(result.extra),
    )


def write_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
