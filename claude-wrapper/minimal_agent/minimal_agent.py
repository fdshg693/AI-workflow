"""Claude Agent SDK の最小動作確認。"""
import asyncio
import sys
from pathlib import Path
from claude_agent_sdk import ClaudeAgentOptions

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
from util.config import load_config
from util.agent_run import run_query

async def main():
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        raise SystemExit(f"設定を読めません: {exc}") from exc
    alias = config.catalog.default_id
    model = config.catalog.get(alias)
    limits = config.limits["minimal_agent"]
    options = ClaudeAgentOptions(model=model.id, max_turns=limits.max_turns, max_budget_usd=limits.max_budget_usd)
    status = await run_query("自己紹介を1文でお願いします。", options, alias, model, limits)
    if status != "success":
        raise SystemExit(1)

if __name__ == "__main__":
    asyncio.run(main())
