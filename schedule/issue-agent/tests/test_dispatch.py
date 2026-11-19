from __future__ import annotations

import pytest

from issue_agent import dispatch
from issue_agent.config import Config
from pathlib import Path

CONFIG = Config.from_env(Path(__file__).resolve().parents[1] / "config.example.toml")


def test_resolve_tool_label_returns_single_match() -> None:
    assert dispatch.resolve_tool_label(["tool:claude-code", "bug"]) == "tool:claude-code"


def test_resolve_tool_label_raises_when_missing() -> None:
    with pytest.raises(dispatch.DispatchError):
        dispatch.resolve_tool_label(["bug"])


def test_resolve_tool_label_raises_when_multiple() -> None:
    with pytest.raises(dispatch.DispatchError):
        dispatch.resolve_tool_label(["tool:claude-code", "tool:codex"])


def test_resolve_model_label_defaults_when_absent() -> None:
    assert dispatch.resolve_model_label(["tool:claude-code"], CONFIG) == "sonnet"


def test_resolve_model_label_returns_known_alias() -> None:
    assert dispatch.resolve_model_label(["tool:claude-code", "model:opus"], CONFIG) == "opus"


def test_resolve_model_label_raises_for_unknown_alias() -> None:
    with pytest.raises(dispatch.DispatchError):
        dispatch.resolve_model_label(["model:unknown-model"], CONFIG)


def test_resolve_model_label_raises_when_multiple() -> None:
    with pytest.raises(dispatch.DispatchError):
        dispatch.resolve_model_label(["model:sonnet", "model:opus"], CONFIG)


def test_resolve_handler_returns_claude_code_handler() -> None:
    assert dispatch.resolve_handler("tool:claude-code") is dispatch.run_claude_code


def test_resolve_handler_raises_for_unsupported_tool() -> None:
    with pytest.raises(dispatch.DispatchError):
        dispatch.resolve_handler("tool:codex")


def test_query_records_result_and_uses_configured_id(monkeypatch, caplog, tmp_path):
    import asyncio
    import json
    import logging
    import claude_agent_sdk as sdk
    seen = {}
    config = CONFIG.model_copy(deep=True)
    config.models["sonnet"].id = "custom-id"

    async def fake_query(*, prompt, options):
        seen["options"] = options
        yield sdk.SystemMessage(subtype="init", data={"model": "resolved", "session_id": "init-id"})
        yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1,
            is_error=True, num_turns=3, session_id="session", total_cost_usd=0.4,
            model_usage={"canonical": {}}, terminal_reason="done")

    monkeypatch.setattr(sdk, "query", fake_query)
    with caplog.at_level(logging.INFO):
        invocation = asyncio.run(dispatch._run_claude_code_query({"number": 1}, tmp_path, "sonnet", config))
    record = json.loads(caplog.records[-1].message)
    assert seen["options"].model == "custom-id"
    assert seen["options"].max_turns == config.max_turns
    assert seen["options"].max_budget_usd == config.max_budget_usd
    assert invocation.is_error and record["canonicalModel"] == ["canonical"]
    assert record["init_model"] == "resolved" and record["session_id"] == "session"


def test_query_timeout_keeps_init_session(monkeypatch, caplog, tmp_path):
    import asyncio
    import json
    import logging
    import claude_agent_sdk as sdk
    config = CONFIG.model_copy(deep=True)
    config.limits.agent_timeout_seconds = 0.01

    async def fake_query(*, prompt, options):
        yield sdk.SystemMessage(subtype="init", data={"model": "resolved", "session_id": "init-id"})
        await asyncio.sleep(1)

    monkeypatch.setattr(sdk, "query", fake_query)
    with caplog.at_level(logging.INFO):
        invocation = asyncio.run(dispatch._run_claude_code_query({"number": 1}, tmp_path, "sonnet", config))
    record = json.loads(caplog.records[-1].message)
    assert invocation.subtype == "timeout" and invocation.session_id == "init-id"
    assert record["terminal_reason"] == "timeout"
