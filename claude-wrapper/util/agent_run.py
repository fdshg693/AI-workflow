"""SDK 呼び出しの上限と構造化実行記録。"""
from __future__ import annotations

import json
from pathlib import Path

import anyio
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock, ToolUseBlock, query

from util.config import Limits, ModelInfo

LOG_FILE = Path(__file__).resolve().parents[1] / "logs" / "agent.jsonl"


async def run_query(prompt, options, alias: str, model: ModelInfo, limits: Limits) -> str:
    record = {"requested_alias": alias, "catalog_id": model.id, "provider": model.provider,
              "init_model": None, "canonicalModel": [], "session_id": None,
              "num_turns": None, "total_cost_usd": None, "subtype": None,
              "terminal_reason": "no_result", "is_error": None}
    outcome = "no_result"
    try:
        with anyio.fail_after(limits.timeout_seconds):
            async for message in query(prompt=prompt, options=options):
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    record["init_model"] = message.data.get("model")
                    record["session_id"] = message.data.get("session_id")
                elif isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            print(f"  agent: {block.text}", flush=True)
                        elif isinstance(block, ToolUseBlock):
                            print(f"  [tool] {block.name}", flush=True)
                elif isinstance(message, ResultMessage):
                    outcome = "failed" if message.is_error else message.subtype
                    record.update(session_id=message.session_id or record["session_id"],
                                  num_turns=message.num_turns, total_cost_usd=message.total_cost_usd,
                                  subtype=message.subtype, is_error=message.is_error,
                                  terminal_reason=message.terminal_reason or outcome,
                                  canonicalModel=list((message.model_usage or {}).keys()))
                    print(f"  result: subtype={message.subtype} turns={message.num_turns} cost=${message.total_cost_usd}", flush=True)
    except TimeoutError:
        record["terminal_reason"] = "timeout"
        outcome = "timeout"
    except BaseException:
        record["terminal_reason"] = "failed"
        raise
    finally:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return outcome
