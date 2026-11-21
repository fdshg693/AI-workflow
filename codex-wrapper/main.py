"""Ask a local Codex agent with bounded, logged execution."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from codex_config import load_config

ROOT = Path(__file__).resolve().parent

async def monitor(handle, limits, record):
    """Consume the turn once; interruption is best effort and bounded."""
    async def interrupt(reason):
        record["reason"] = reason
        try:
            await asyncio.wait_for(handle.interrupt(), timeout=5)
        except Exception as exc:
            record["interrupt_error"] = type(exc).__name__

    async def consume():
        async for event in handle.stream():
            p = event.payload
            if event.method == "item/completed" and p.turn_id == handle.id:
                record["items"] += 1
                item = getattr(p.item, "root", p.item)
                if getattr(item, "type", None) == "agentMessage":
                    phase = getattr(getattr(item, "phase", None), "value", getattr(item, "phase", None))
                    if phase in (None, "final_answer"):
                        record["response"] = item.text
                if record["items"] >= limits.max_items and not record["reason"]:
                    await interrupt("max_items")
            elif event.method == "thread/tokenUsage/updated" and p.turn_id == handle.id:
                record["usage"] = p.token_usage.total.model_dump(mode="json")
                if p.token_usage.total.total_tokens >= limits.max_total_tokens and not record["reason"]:
                    await interrupt("max_total_tokens")
            elif event.method == "model/rerouted" and p.turn_id == handle.id:
                record["resolved_model"] = p.to_model
            elif event.method == "turn/completed" and p.turn.id == handle.id:
                record["status"] = getattr(p.turn.status, "value", p.turn.status)
                if record["status"] == "failed":
                    raise RuntimeError(getattr(p.turn.error, "message", None) or "turn failed")
    try:
        await asyncio.wait_for(consume(), timeout=limits.timeout_seconds)
    except TimeoutError:
        if not record["reason"]:
            await interrupt("timeout")
        record["status"] = "interrupted"

async def run(prompt, alias, model, limits):
    from openai_codex import AsyncCodex, Sandbox
    record = {"timestamp": datetime.now(timezone.utc).isoformat(), "requested_alias": alias,
              "requested_model": model.id, "resolved_model": None, "thread_id": None,
              "turn_id": None, "items": 0, "usage": None, "status": "failed", "reason": None,
              "response": None}
    try:
        async with AsyncCodex() as codex:
            thread = await codex.thread_start(model=model.id, cwd=str(ROOT.parents[1]), sandbox=Sandbox.read_only)
            record["thread_id"] = thread.id
            record["resolved_model"] = (await thread.read()).thread.model
            handle = await thread.turn(prompt)
            record["turn_id"] = handle.id
            await monitor(handle, limits, record)
            if record["status"] == "failed":
                raise RuntimeError("turn completed event not received")
    except Exception as exc:
        record["status"] = "failed"
        record["reason"] = record["reason"] or "error"
        print(f"Codex 実行エラー: {exc}", file=sys.stderr)
    finally:
        response = record.pop("response")
        log = ROOT / "logs" / "agent.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    if response:
        print(response)
    return 0 if record["status"] == "completed" and not record["reason"] else 1

def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question via Codex SDK")
    parser.add_argument("prompt", nargs="?", default="1+1=", help="Prompt to send to the Codex agent")
    parser.add_argument("--model", help="Model catalog alias")
    args = parser.parse_args()
    try:
        config = load_config()
        alias, model = config.resolve(args.model)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return asyncio.run(run(args.prompt, alias, model, config.limits))

if __name__ == "__main__":
    raise SystemExit(main())
