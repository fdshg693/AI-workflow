"""Cursor SDK をスタブに差し替え、実 API を使わずに実行経路を確認する。"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from types import ModuleType
from types import SimpleNamespace as NS

import anyio
import pytest

from agentflow.common.interface import AgentRequest
from agentflow.common.validate import Checker
from agentflow.cores.cursor import CORE
from agentflow.cores.cursor.core import CursorLimits, CursorOptions


def token_usage(total):
    return NS(
        input_tokens=total - 5,
        output_tokens=5,
        cache_read_tokens=0,
        cache_write_tokens=0,
        total_tokens=total,
        reasoning_tokens=None,
    )


class StubRun:
    id = "run"
    status = "running"
    model = None
    duration_ms = 0
    result = ""

    def __init__(self):
        self.events = [
            NS(type="system", model=NS(id="init-model")),
            NS(type="tool_call", name="edit", status="running", args={"path": "a.py"}),
            NS(type="tool_call", name="edit", status="completed", result={"added": 1}),
            NS(type="tool_call", name="read", status="error", result="not found"),
            NS(type="assistant", message=NS(content=[NS(type="text", text="progress")])),
            NS(type="usage", usage=token_usage(10)),
        ]
        self.usage = None
        self.hang = False
        self.error = None
        self.finish_status = "finished"
        self.waited = False
        self.cancelled = 0

    async def messages(self):
        for event in self.events:
            if not isinstance(event, dict) and event.type == "usage":
                previous = 0 if self.usage is None else self.usage.total_tokens
                self.usage = token_usage(previous + event.usage.total_tokens)
            yield event
        if self.error is not None:
            raise self.error
        if self.hang:
            await anyio.sleep_forever()

    async def wait(self):
        self.waited = True
        return NS(
            id=self.id,
            status=self.finish_status,
            usage=self.usage,
            model=NS(id="resolved-model"),
            result="final",
            duration_ms=10,
        )

    async def cancel(self):
        self.cancelled += 1


@pytest.fixture
def stub(monkeypatch):
    state = NS(
        run=StubRun(),
        bridges=[],
        agents=[],
        prompts=[],
        cleanup=[],
        billed_cents=12.5,
        block_startup=False,
        startup_error=None,
    )

    class Client:
        @classmethod
        async def launch_bridge(cls, **kwargs):
            state.bridges.append(kwargs)
            if state.block_startup:
                await anyio.sleep(0.01)
            if state.startup_error is not None:
                raise state.startup_error
            return cls()

        async def aclose(self):
            state.cleanup.append("bridge")

    class Agent:
        @classmethod
        async def create(cls, options, *, client):
            state.agents.append(options)
            agent = cls()
            agent.agent_id = f"agent-{len(state.agents)}"
            return agent

        async def send(self, prompt):
            state.prompts.append(prompt)
            return state.run

        async def get_usage(self):
            cost = None if state.billed_cents is None else NS(charged_cents=state.billed_cents)
            return NS(cost=cost)

        async def close(self):
            state.cleanup.append("agent")

    sdk = ModuleType("cursor_sdk")
    sdk.AgentOptions = sdk.LocalAgentOptions = sdk.ModelParameterValue = sdk.ModelSelection = NS
    async_sdk = ModuleType("cursor_sdk.asyncio")
    async_sdk.AsyncClient = Client
    async_sdk.AsyncAgent = Agent
    monkeypatch.setitem(sys.modules, "cursor_sdk", sdk)
    monkeypatch.setitem(sys.modules, "cursor_sdk.asyncio", async_sdk)
    monkeypatch.setenv("CURSOR_API_KEY", "stub-key")
    return state


@pytest.fixture
def request_data(tmp_path):
    return AgentRequest(
        prompt="prompt",
        system_prompt=None,
        workdir=tmp_path,
        access="read-only",
        alias="cursor-model",
        model_id="configured-model",
        limits=CursorLimits(1, 30),
        timeout_seconds=5,
    )


def test_config_validation(tmp_path):
    checker = Checker(tmp_path / "config.toml")
    assert CORE.parse_config({}, checker, "cores.cursor") == {}
    assert CORE.parse_limits(
        {"max_turns": 1, "max_total_tokens": 30}, checker, "limits.cursor"
    ) == CursorLimits(1, 30)
    assert CORE.parse_options(
        {"variant": {"effort": "medium"}}, checker, "options.cursor"
    ) == CursorOptions((("effort", "medium"),))
    with pytest.raises(ValueError, match=r"cores.cursor.extra"):
        CORE.parse_config({"extra": True}, checker, "cores.cursor")
    with pytest.raises(ValueError, match=r"limits.cursor.max_turns"):
        CORE.parse_limits({"max_turns": True, "max_total_tokens": 30}, checker, "limits.cursor")
    with pytest.raises(ValueError, match=r"limits.cursor.max_total_tokens"):
        CORE.parse_limits({"max_turns": 1}, checker, "limits.cursor")
    with pytest.raises(ValueError, match=r"options.cursor.unknown"):
        CORE.parse_options({"unknown": ""}, checker, "options.cursor")
    with pytest.raises(ValueError, match=r"options.cursor.variant.effort"):
        CORE.parse_options({"variant": {"effort": 1}}, checker, "options.cursor")
    with pytest.raises(ValueError, match=r"providers.cursor.*CURSOR_API_KEY"):
        CORE.parse_provider({}, checker, "providers.cursor")


def test_fresh_agent_and_access_specific_tools(stub, request_data):
    events = []
    req = replace(request_data, on_event=events.append)
    first = asyncio.run(CORE.run(req))
    second = asyncio.run(
        CORE.run(
            replace(
                req,
                access="workspace-write",
                options=CursorOptions((("effort", "medium"),)),
            )
        )
    )

    assert first.session_id == "agent-1"
    assert second.session_id == "agent-2"
    assert stub.prompts == ["prompt", "prompt"]
    assert stub.bridges == [{"workspace": req.workdir, "timeout": 5}] * 2
    reader, writer = stub.agents
    assert reader.model == "configured-model"
    assert writer.model.id == "configured-model"
    assert writer.model.params == [NS(id="effort", value="medium")]
    assert reader.tools == ["read", "grep", "glob", "ls"]
    assert writer.tools == ["read", "grep", "glob", "ls", "edit"]
    for agent in stub.agents:
        assert agent.api_key == "stub-key"
        assert agent.disallowed_tools == ["shell", "task"]
        assert agent.local == NS(cwd=str(req.workdir), setting_sources=[], auto_review=False)
    assert stub.cleanup == ["agent", "bridge", "agent", "bridge"]
    assert stub.run.cancelled == 0
    assert first.status == "success"
    assert first.terminal_reason == "finished"
    assert first.text == "final"
    assert first.num_turns == 1
    assert first.usage["total_tokens"] == 10
    assert first.cost_usd == 0.125
    assert first.model == "resolved-model"
    assert first.extra["run_id"] == "run"
    assert [(event.kind, event.text) for event in events if event.kind != "session"][:4] == [
        ("tool", "edit"),
        ("tool_result", "edit"),
        ("tool_result", "read"),
        ("text", "progress"),
    ]
    assert events[1].data == {"input": {"path": "a.py"}}
    assert [event.data for event in events if event.kind == "tool_result"][:2] == [
        {"output": '{"added": 1}', "is_error": False},
        {"output": "not found", "is_error": True},
    ]
    assert events[-1].kind == "result" and events[-1].data == {"status": "success"}


@pytest.mark.parametrize(
    ("limits", "expected_reason"),
    [(CursorLimits(1, 40), "max_turns"), (CursorLimits(5, 20), "max_total_tokens")],
)
def test_limit_cancels_run(stub, request_data, limits, expected_reason):
    stub.run.events.append(NS(type="usage", usage=token_usage(10)))
    stub.run.hang = True
    result = asyncio.run(CORE.run(replace(request_data, limits=limits)))
    assert result.status == "limit_exceeded"
    assert result.terminal_reason == expected_reason
    assert result.num_turns == 2
    assert result.usage["total_tokens"] == 20
    assert result.model == "init-model"
    assert result.text == "progress"
    assert result.cost_usd is None
    assert stub.run.cancelled == 1
    assert not stub.run.waited
    assert stub.cleanup == ["agent", "bridge"]


@pytest.mark.parametrize("status", ["error", "cancelled", "expired"])
def test_sdk_terminal_failure(stub, request_data, status):
    stub.run.finish_status = status
    stub.billed_cents = None
    result = asyncio.run(CORE.run(request_data))
    assert result.status == "failed"
    assert result.terminal_reason == status
    assert result.cost_usd is None
    assert stub.run.cancelled == 0
    assert stub.cleanup == ["agent", "bridge"]


def test_usage_without_tokens_still_counts_as_a_turn(stub, request_data):
    stub.run.events = [{"type": "unknown"}, {"type": "usage"}]
    result = asyncio.run(CORE.run(request_data))
    assert result.status == "success"
    assert result.num_turns == 1
    assert result.usage == {}


def test_stream_error_cleans_up(stub, request_data):
    stub.run.error = RuntimeError("stream failure")
    with pytest.raises(RuntimeError, match="stream failure"):
        asyncio.run(CORE.run(request_data))
    assert stub.run.cancelled == 1
    assert stub.cleanup == ["agent", "bridge"]


@pytest.mark.parametrize("phase", ["streaming", "startup", "startup-error"])
def test_external_timeout_cleans_up(stub, request_data, phase):
    stub.block_startup = phase != "streaming"
    stub.run.hang = phase == "streaming"
    if phase == "startup-error":
        stub.startup_error = RuntimeError("SDK discovery timed out")

    async def run():
        with anyio.fail_after(0.001):
            await CORE.run(request_data)

    with pytest.raises(TimeoutError):
        asyncio.run(run())
    if phase == "streaming":
        assert stub.run.cancelled == 1
        assert stub.cleanup == ["agent", "bridge"]
    else:
        assert stub.run.cancelled == 0
        assert stub.agents == []
        assert stub.cleanup == (["bridge"] if phase == "startup" else [])


def test_missing_api_key(stub, request_data, monkeypatch):
    monkeypatch.delenv("CURSOR_API_KEY")
    with pytest.raises(RuntimeError, match=r"CURSOR_API_KEY.*agentflow[\\/]\.env"):
        asyncio.run(CORE.run(request_data))
    assert stub.bridges == []


def test_missing_sdk_has_install_hint(request_data, monkeypatch):
    monkeypatch.setitem(sys.modules, "cursor_sdk", None)
    with pytest.raises(RuntimeError, match="--extra cursor"):
        asyncio.run(CORE.run(request_data))
