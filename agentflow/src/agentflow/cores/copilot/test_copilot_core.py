from __future__ import annotations

import re
import sys
from dataclasses import replace
from pathlib import Path
from types import ModuleType, SimpleNamespace

import anyio
import pytest

from agentflow.common.interface import AgentRequest
from agentflow.common.validate import Checker
from agentflow.cores.copilot import CORE
from agentflow.cores.copilot.core import CopilotConfig, CopilotLimits, CopilotProvider


class ApproveOnce:
    kind = "approve-once"


class Reject:
    kind = "reject"

    def __init__(self, *, feedback: str):
        self.feedback = feedback


class NoResult:
    kind = "no-result"


class StubSession:
    def __init__(self):
        self.session_id = "fresh-session"
        self.events = []
        self.prompts = []
        self.abort_calls = 0
        self.pending_send = False
        self.send_cancelled = False
        self.send_error = None
        self.on_event = None

    def on(self, callback):
        self.on_event = callback

        def unsubscribe():
            self.on_event = None

        return unsubscribe

    async def send_and_wait(self, prompt, *, timeout):
        assert timeout == float("inf")
        self.prompts.append(prompt)
        for event in self.events:
            self.on_event(event)
        if self.send_error is not None:
            raise self.send_error
        if self.pending_send:
            try:
                await anyio.sleep_forever()
            finally:
                self.send_cancelled = True
        return next(
            (event for event in reversed(self.events) if event.type.value == "assistant.message"),
            None,
        )

    async def abort(self):
        await anyio.sleep(0)
        self.abort_calls += 1


@pytest.fixture
def sdk(monkeypatch):
    session = StubSession()
    state = SimpleNamespace(session=session, starts=[], creates=[], stop_calls=0)

    class StubClient:
        def __init__(self, *, github_token, use_logged_in_user):
            state.starts.append((github_token, use_logged_in_user))

        async def create_session(self, **kwargs):
            state.creates.append(kwargs)
            return session

        async def stop(self):
            await anyio.sleep(0)
            state.stop_calls += 1

        async def force_stop(self):
            pass

    copilot = ModuleType("copilot")
    copilot.CopilotClient = StubClient
    copilot.PermissionNoResult = NoResult
    rpc = ModuleType("copilot.rpc")
    rpc.PermissionDecisionApproveOnce = ApproveOnce
    rpc.PermissionDecisionReject = Reject
    monkeypatch.setitem(sys.modules, "copilot", copilot)
    monkeypatch.setitem(sys.modules, "copilot.rpc", rpc)
    for key in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    return state


@pytest.fixture
def agent_request(tmp_path):
    return AgentRequest(
        prompt="prompt",
        system_prompt="instructions",
        workdir=tmp_path,
        access="workspace-write",
        alias="test",
        model_id="picked-model",
        limits=CopilotLimits(max_turns=2, max_total_tokens=100),
        protected_paths=(tmp_path / "todo.json",),
    )


def event(event_type, **data):
    return SimpleNamespace(
        type=SimpleNamespace(value=event_type), data=SimpleNamespace(**data), agent_id=None
    )


def tool_done(call_id, *, success=True, result=None, error=None):
    return event(
        "tool.execution_complete",
        tool_call_id=call_id,
        success=success,
        result=None if result is None else SimpleNamespace(content=result),
        error=None if error is None else SimpleNamespace(message=error),
    )


def test_session_arguments_fresh_runs_and_usage(sdk, agent_request):
    observed = []
    request = replace(agent_request, on_event=observed.append)
    sdk.session.events = [
        event("assistant.turn_start"),
        event(
            "assistant.usage", model="actual", input_tokens=5, output_tokens=7, finish_reason=None
        ),
        event(
            "tool.execution_start",
            tool_call_id="t1",
            tool_name="view",
            arguments={"path": "a.py"},
        ),
        event("tool.execution_start", tool_call_id="t2", tool_name="grep", arguments=None),
        # 呼び出しと違う順で終わる。失敗では result も付くことがある
        tool_done("t2", success=False, result="long", error="denied"),
        tool_done("t1", result="body"),
        tool_done("t3"),
        event("assistant.turn_start"),
        event(
            "assistant.usage", model="actual", input_tokens=3, output_tokens=2, finish_reason="stop"
        ),
        event("assistant.message_delta", message_id="m", delta_content="hello"),
        event("assistant.message_delta", message_id="m", delta_content=" world"),
        event("assistant.message", message_id="m", content="hello world"),
        event("session.idle"),
    ]
    result = anyio.run(CORE.run, request)
    assert result.status == "success"
    assert result.session_id == "fresh-session"
    assert result.model == "actual"
    assert result.num_turns == 2
    assert result.usage == {"input_tokens": 8, "output_tokens": 9, "total_tokens": 17}
    assert result.text == "hello world"
    assert result.extra == {"finish_reason": "stop"}
    assert [(e.kind, e.text) for e in observed if e.kind != "session"] == [
        ("tool", "view"),
        ("tool", "grep"),
        ("tool_result", "grep"),
        ("tool_result", "view"),
        ("tool_result", "（不明なツール）"),
        ("text", "hello world"),
        ("result", "completed"),
    ]
    assert [e.data for e in observed if e.kind == "tool"] == [
        {"input": {"path": "a.py"}},
        {"input": None},
    ]
    assert [e.data for e in observed if e.kind == "tool_result"] == [
        {"output": "denied", "is_error": True},
        {"output": "body", "is_error": False},
        {"output": "", "is_error": False},
    ]
    assert sdk.starts == [(None, True)]
    args = sdk.creates[0]
    assert "session_id" not in args
    assert args["model"] == "picked-model"
    assert args["working_directory"] == str(request.workdir)
    assert args["system_message"] == {"mode": "append", "content": "instructions"}
    assert args["excluded_tools"] == ["bash", "powershell"]
    assert args["streaming"] is True
    assert (
        args["enable_config_discovery"]
        is args["enable_file_hooks"]
        is args["enable_skills"]
        is False
    )
    assert sdk.session.abort_calls == 0
    assert sdk.session.on_event is None
    anyio.run(CORE.run, request)
    assert len(sdk.creates) == sdk.stop_calls == 2
    assert sdk.session.prompts == ["prompt", "prompt"]


@pytest.mark.parametrize("access", ["read-only", "workspace-write"])
def test_guarding_write_read_search_and_shell(sdk, agent_request, access):
    root = agent_request.workdir
    (root / "todo.json").write_text("private")
    (root / "nested").mkdir()
    outside = root.parent / "outside.txt"
    (root / "symlink").symlink_to(outside)
    sdk.session.events = [event("session.idle")]
    anyio.run(CORE.run, replace(agent_request, access=access))
    args = sdk.creates[0]
    hook = args["hooks"]["on_pre_tool_use"]
    permission = args["on_permission_request"]
    writable = access == "workspace-write"
    assert ("builtin:create" in args["available_tools"]) == writable
    assert ("builtin:edit" in args["available_tools"]) == writable

    def use(tool, **args):
        return hook({"toolName": tool, "toolArgs": args}, {})

    assert use("view", path="a.md") is None
    assert use("view", path="nested/../todo.json")["permissionDecision"] == "deny"
    assert use("view", path="symlink")["permissionDecision"] == "deny"
    assert use("view", path="../outside.txt")["permissionDecision"] == "deny"
    assert use("grep", pattern="private")["permissionDecision"] == "deny"
    assert use("grep", path="nested", pattern="private") is None
    assert (
        use("grep", path="nested", pattern="private", glob="../*")["permissionDecision"] == "deny"
    )
    assert use("glob", pattern="**/*.json")["permissionDecision"] == "deny"
    assert use("glob", pattern="*.md") is None
    assert use("glob", pattern="*.json")["permissionDecision"] == "deny"
    assert use("bash", command="pwd")["permissionDecision"] == "deny"
    assert (use("edit", path="a.md") is None) == writable

    def decide(kind, **fields):
        return permission(SimpleNamespace(kind=kind, **fields), {}).kind

    assert decide("read", path="a.md") == "approve-once"
    assert decide("read", path="todo.json") == "reject"
    assert decide("read", path="a.md", managed_approval_required=True) == "no-result"
    assert decide("read", path="a.md", request_sandbox_bypass=True) == "reject"
    assert decide("shell", managed_approval_required=True) == "reject"
    assert decide("write", file_name="a.md") == "reject"
    assert decide("write", resolved_path="a.md") == "reject"
    assert decide("write", resolved_path=str(outside)) == "reject"
    assert decide("write", resolved_path=str(root / "todo.json")) == "reject"
    assert decide("write", resolved_path=str(root / "a.md"), file_edits=[]) == (
        "approve-once" if writable else "reject"
    )
    change = SimpleNamespace(before=SimpleNamespace(path="todo.json"), after=None)
    assert decide("write", resolved_path=str(root / "a.md"), file_edits=[change]) == "reject"


@pytest.mark.parametrize(
    ("reason", "events"),
    [
        ("max_turns", [event("assistant.turn_start")] * 3),
        (
            "max_total_tokens",
            [
                event(
                    "assistant.usage",
                    model="actual",
                    input_tokens=50,
                    output_tokens=10,
                    finish_reason=None,
                ),
                event(
                    "assistant.usage",
                    model="actual",
                    input_tokens=30,
                    output_tokens=10,
                    finish_reason=None,
                ),
            ],
        ),
    ],
)
def test_limits_abort_even_while_send_is_pending(sdk, agent_request, reason, events):
    sdk.session.pending_send = True
    sdk.session.events = events + [event("session.idle")]
    result = anyio.run(CORE.run, agent_request)
    assert (result.status, result.terminal_reason) == ("limit_exceeded", reason)
    assert sdk.session.abort_calls == 1
    assert sdk.session.send_cancelled and sdk.stop_calls == 1


def test_external_timeout_aborts_stalled_session_and_stops_client(sdk, agent_request):
    sdk.session.pending_send = True

    async def run():
        with pytest.raises(TimeoutError), anyio.fail_after(0.03):
            await CORE.run(agent_request)

    anyio.run(run)
    assert sdk.session.abort_calls == sdk.stop_calls == 1
    assert sdk.session.send_cancelled
    assert sdk.session.on_event is None


def delta(message_id, text):
    return event("assistant.message_delta", message_id=message_id, delta_content=text)


@pytest.mark.parametrize(
    ("last_event", "send_error", "status", "reason"),
    [
        (event("assistant.turn_start"), None, "limit_exceeded", "max_turns"),
        (event("session.error"), None, "failed", "session.error"),
        (None, RuntimeError("opaque"), "failed", "send_error"),
    ],
)
def test_partial_text_is_emitted_once_before_result(
    sdk, agent_request, last_event, send_error, status, reason
):
    observed = []
    sdk.session.pending_send = send_error is None
    sdk.session.send_error = send_error
    sdk.session.events = [
        event("assistant.turn_start"),
        event("assistant.turn_start"),
        delta("m", "half"),
        delta("m", " way"),
        *([last_event] if last_event else []),
    ]
    result = anyio.run(CORE.run, replace(agent_request, on_event=observed.append))
    assert (result.status, result.terminal_reason) == (status, reason)
    assert result.text == "half way"
    assert [(e.kind, e.text) for e in observed if e.kind != "session"] == [
        ("text", "half way"),
        ("result", reason),
    ]


def test_partial_text_is_emitted_once_before_abort_on_timeout(sdk, agent_request):
    observed = []
    sdk.session.pending_send = True
    sdk.session.events = [delta("m", "half"), delta("m", " way")]
    seen_at_abort = []
    original_abort = sdk.session.abort

    async def abort():
        seen_at_abort.extend(e.text for e in observed if e.kind == "text")
        await original_abort()

    sdk.session.abort = abort

    async def run():
        with pytest.raises(TimeoutError), anyio.fail_after(0.1):
            await CORE.run(replace(agent_request, on_event=observed.append))

    anyio.run(run)
    assert seen_at_abort == ["half way"]
    assert [(e.kind, e.text) for e in observed if e.kind != "session"] == [("text", "half way")]


def test_message_with_empty_content_emits_streamed_text(sdk, agent_request):
    observed = []
    sdk.session.events = [
        delta("m", "only "),
        delta("m", "deltas"),
        event("assistant.message", message_id="m", content=""),
        event("assistant.message", message_id="n", content=""),
    ]
    anyio.run(CORE.run, replace(agent_request, on_event=observed.append))
    assert [e.text for e in observed if e.kind == "text"] == ["only deltas"]


def test_send_failure_and_session_error_are_failures(sdk, agent_request):
    sdk.session.send_error = RuntimeError("opaque SDK error")
    result = anyio.run(CORE.run, agent_request)
    assert (result.status, result.terminal_reason) == ("failed", "send_error")
    assert sdk.session.abort_calls == 1

    sdk.session.send_error = None
    sdk.session.events = [event("session.error"), event("session.idle")]
    result = anyio.run(CORE.run, agent_request)
    assert (result.status, result.terminal_reason) == ("failed", "session.error")
    assert sdk.stop_calls == 2


def test_early_idle_does_not_finish_run_and_aborted_idle_fails(sdk, agent_request):
    sdk.session.events = [
        event("session.idle"),
        event("assistant.message", message_id="m", content="after idle"),
        event("session.idle"),
    ]
    result = anyio.run(CORE.run, agent_request)
    assert result.status == "success"
    assert result.text == "after idle"

    sdk.session.events = [event("session.idle", aborted=True)]
    result = anyio.run(CORE.run, agent_request)
    assert (result.status, result.terminal_reason) == ("failed", "aborted")


def test_hosted_auth_prefers_explicit_token(sdk, monkeypatch, agent_request):
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "first")
    monkeypatch.setenv("GH_TOKEN", "second")
    sdk.session.events = [event("session.idle")]
    anyio.run(CORE.run, agent_request)
    assert sdk.starts == [("first", False)]
    assert sdk.creates[0]["provider"] is None


def test_byok_mapped_to_sdk_without_github_token(sdk, monkeypatch, agent_request):
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "github")
    monkeypatch.setenv("COPILOT_TEST_KEY", "byok")
    provider = CopilotProvider(
        "azure", "https://azure.example", "COPILOT_TEST_KEY", "responses", "v"
    )
    sdk.session.events = [event("session.idle")]
    anyio.run(CORE.run, replace(agent_request, provider=provider))
    assert sdk.starts == [(None, False)]
    assert sdk.creates[0]["provider"] == {
        "type": "azure",
        "base_url": "https://azure.example",
        "api_key": "byok",
        "wire_api": "responses",
        "azure": {"api_version": "v"},
    }


def test_missing_keys_fail_before_client_construction(sdk, agent_request):
    required = CopilotProvider("openai", "https://byok.example", "UNSET_COPILOT_TEST_KEY")
    with pytest.raises(RuntimeError, match=r"UNSET_COPILOT_TEST_KEY.*\.env"):
        anyio.run(CORE.run, replace(agent_request, provider=required))
    with pytest.raises(RuntimeError, match=r"COPILOT_GITHUB_TOKEN.*\.env"):
        anyio.run(CORE.run, replace(agent_request, core_config=CopilotConfig(False)))
    assert not sdk.starts


@pytest.mark.parametrize(
    ("parser", "raw", "bad_key"),
    [
        ("parse_config", {"use_logged_in_user": "false"}, "use_logged_in_user"),
        ("parse_options", {"unknown": True}, "unknown"),
        ("parse_limits", {"max_turns": True, "max_total_tokens": 10}, "max_turns"),
        ("parse_limits", {"max_turns": 10}, "max_total_tokens"),
        ("parse_provider", {"type": "bad"}, "type"),
        ("parse_provider", {"type": "openai", "base_url": "bad"}, "base_url"),
        (
            "parse_provider",
            {"type": "anthropic", "base_url": "https://byok.example", "wire_api": "responses"},
            "wire_api",
        ),
        (
            "parse_provider",
            {"type": "openai", "base_url": "https://byok.example", "api_key_env": "not an env"},
            "api_key_env",
        ),
        (
            "parse_provider",
            {"type": "openai", "base_url": "https://byok.example", "azure_api_version": "v"},
            "azure_api_version",
        ),
    ],
)
def test_settings_validation(parser, raw, bad_key):
    path = Path("/test/config.toml")
    checker = Checker(path)
    with pytest.raises(ValueError, match=f"{re.escape(str(path))}: item\\.{bad_key}:"):
        getattr(CORE, parser)(raw, checker, "item")


def test_missing_sdk_shows_extra(monkeypatch, agent_request):
    monkeypatch.setitem(sys.modules, "copilot", None)
    with pytest.raises(RuntimeError, match="--extra copilot"):
        anyio.run(CORE.run, agent_request)
