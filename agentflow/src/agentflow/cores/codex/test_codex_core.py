"""cores/codex の単体テスト。AsyncCodex はスタブに差し替え、実 API は呼ばない。

イベントのスタブには SimpleNamespace を使う。
openai-codex（extra `codex`）が無い環境では、SDK を使うテストだけスキップする。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS

import anyio
import pytest

from agentflow.common.config import WorkflowSpec, load_config
from agentflow.common.interface import AgentRequest, AskTool
from agentflow.common.registry import Registry
from agentflow.common.run import run_agent
from agentflow.common.validate import Checker
from agentflow.cores.codex import CORE
from agentflow.cores.codex.core import (
    DISABLED_FEATURES,
    CodexLimits,
    CodexOptions,
    monitor,
    thread_config,
    to_result,
)

HAS_SDK = importlib.util.find_spec("openai_codex") is not None
needs_sdk = pytest.mark.skipif(not HAS_SDK, reason="openai-codex が無い")

CONFIG = """
[models]
default = "luna"
[models.luna]
core = "codex"
id = "gpt-5.6-luna"
note = "通常の作業"
[cores.codex]
[workflows.minimal_agent.components.agent]
limits.timeout_seconds = 5
limits.codex = { max_items = 10, max_total_tokens = 1000 }
"""


def event(method, **payload):
    return NS(method=method, payload=NS(**payload))


def item_done(item, turn="turn"):
    return event("item/completed", turn_id=turn, item=item)


def message(text, phase="final_answer"):
    return NS(type="agentMessage", text=text, phase=phase)


def completed(status="completed", error=None, turn="turn"):
    return event("turn/completed", turn=NS(id=turn, status=status, error=error))


def usage(total):
    return event(
        "thread/tokenUsage/updated",
        turn_id="turn",
        token_usage=NS(
            total={"input_tokens": total - 10, "output_tokens": 10, "total_tokens": total}
        ),
    )


class FakeHandle:
    id = "turn"

    def __init__(self, events, hang=False):
        self.events, self.hang, self.interrupts = events, hang, 0

    async def stream(self):
        for item in self.events:
            yield item
        if self.hang:
            await anyio.sleep_forever()

    async def interrupt(self):
        self.interrupts += 1


def request(tmp_path: Path, **kw) -> AgentRequest:
    base = dict(
        prompt="p",
        system_prompt="sys",
        workdir=tmp_path,
        access="workspace-write",
        alias="luna",
        model_id="gpt-5.6-luna",
        limits=CodexLimits(10, 1000),
    )
    base.update(kw)
    return AgentRequest(**base)


def finish(state, tmp_path, **kw):
    return to_result(
        state, thread_id="th", turn_id="turn", model="m", request=request(tmp_path, **kw)
    )


# --- 設定の検証 ---


def test_parse_limits_options_and_config(tmp_path):
    c = Checker(tmp_path / "config.toml")
    assert CORE.parse_limits({"max_items": 5, "max_total_tokens": 100}, c, "l") == CodexLimits(
        5, 100
    )
    with pytest.raises(ValueError, match="l.max_budget_usd: 未知のキー"):
        CORE.parse_limits({"max_items": 5, "max_total_tokens": 100, "max_budget_usd": 1}, c, "l")
    with pytest.raises(ValueError, match="l.max_total_tokens"):
        CORE.parse_limits({"max_items": 5}, c, "l")
    with pytest.raises(ValueError, match="cores.codex.foo: 未知のキー"):
        CORE.parse_config({"foo": 1}, c, "cores.codex")
    assert CORE.parse_options({"effort": "high"}, c, "o") == CodexOptions("high")
    with pytest.raises(ValueError, match="o.effort"):
        CORE.parse_options({"effort": "huge"}, c, "o")
    with pytest.raises(ValueError, match="プロバイダに対応していません"):
        CORE.parse_provider({}, c, "providers.x")


def test_registered_in_default_registry(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG, encoding="utf-8")
    config = load_config(path, workflows={"minimal_agent": WorkflowSpec(frozenset({"agent"}))})
    resolved = config.resolve_component("minimal_agent", "agent")
    assert resolved.core is CORE and resolved.limits == CodexLimits(10, 1000)
    assert Registry().get("codex") is CORE


def test_capabilities():
    caps = CORE.capabilities
    assert (caps.can_disable_shell, caps.protection, caps.system_prompt) == (
        False,
        "post-check",
        "native",
    )


def test_thread_config():
    rw = thread_config("workspace-write")
    assert rw["sandbox_workspace_write"] == {
        "exclude_slash_tmp": True,
        "exclude_tmpdir_env_var": True,
        "network_access": False,
    }
    assert all(rw["features"][k] is False for k in DISABLED_FEATURES)
    assert "shell_tool" not in rw["features"]  # 切ると読み取りの手段が無くなる
    assert "sandbox_workspace_write" not in thread_config("read-only")
    assert "mcp_servers" not in rw and "code_mode" not in rw["features"]


def test_ask_tool_config(tmp_path):
    """どれが欠けても、呼べない・途中で切れる・待っている間に上限を使い切る、のどれかになる。"""
    ask = AskTool("srv", "ask", "py", ("-P", "-m", "x"), 2400.0)
    config = thread_config("workspace-write", ask)
    assert config["mcp_servers"] == {
        "srv": {
            "command": "py",
            "args": ["-P", "-m", "x"],
            "tool_timeout_sec": 2400,
            "default_tools_approval_mode": "approve",
        }
    }
    assert config["features"]["code_mode"] == {"direct_only_tool_namespaces": ["mcp__srv"]}
    assert all(config["features"][k] is False for k in DISABLED_FEATURES)
    assert CORE.capabilities.ask

    sdk = NS(Sandbox=NS(read_only="ro", workspace_write="rw"), ApprovalMode=NS(deny_all="deny_all"))
    kwargs = CORE.thread_kwargs(request(tmp_path, ask=ask), sdk)
    assert kwargs["config"] == config and kwargs["approval_mode"] == "deny_all"


# --- 監視 ---


def test_monitor_events_and_success(tmp_path):
    cmd = NS(
        type="commandExecution",
        command="/bin/zsh -lc 'cat a.txt'",
        status=NS(value="completed"),
        aggregated_output="body of a",
        exit_code=0,
    )
    patch = NS(
        type="fileChange",
        changes=[NS(path=str(tmp_path / "b.txt"), diff="+body")],
        status=NS(value="completed"),
    )
    events_seen = []
    handle = FakeHandle(
        [
            event("model/rerouted", turn_id="turn", to_model="resolved"),
            item_done(message("考え中", phase="commentary")),
            item_done(cmd),
            item_done(patch),
            item_done(message("answer")),
            item_done(message("other turn"), turn="other"),
            usage(300),
            completed(),
        ]
    )
    req = request(tmp_path, on_event=events_seen.append)
    state = asyncio.run(monitor(handle, CodexLimits(10, 1000), req))
    assert (state.items, state.final_text, state.rerouted_model) == (4, "answer", "resolved")
    assert [(e.kind, e.text) for e in events_seen] == [
        ("text", "考え中"),
        ("tool", "exec"),
        ("tool_result", "exec"),
        ("tool", "apply_patch"),
        ("tool_result", "apply_patch"),
        ("text", "answer"),
    ]
    assert [e.data["input"] for e in events_seen if e.kind == "tool"] == [
        "/bin/zsh -lc 'cat a.txt'",
        [str(tmp_path / "b.txt")],
    ]
    assert [e.data for e in events_seen if e.kind == "tool_result"] == [
        {"output": "body of a", "is_error": False},
        {"output": "completed", "is_error": False},
    ]
    r = finish(state, tmp_path)
    assert (r.status, r.terminal_reason, r.model, r.session_id) == (
        "success",
        "completed",
        "resolved",
        "th",
    )
    assert r.usage == {"input_tokens": 290, "output_tokens": 10, "total_tokens": 300}
    assert r.text == "answer" and r.extra["items"] == 4 and r.extra["thread_model"] == "m"


COMMAND = {"type": "commandExecution", "command": "x", "status": NS(value="failed")}
MCP = {"type": "mcpToolCall", "tool": "search", "arguments": {}, "status": NS(value="completed")}
DYNAMIC = {
    "type": "dynamicToolCall",
    "tool": "dyn",
    "arguments": {},
    "status": NS(value="completed"),
}


def block(**fields):
    return NS(model_dump=lambda mode: fields)


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (
            NS(**COMMAND, aggregated_output="no such file", exit_code=2),
            ("exit code 2\nno such file", True),
        ),
        (NS(**{**COMMAND, "status": NS(value="declined")}, exit_code=None), ("declined", True)),
        (
            NS(**MCP, result=NS(content=[{"type": "text", "text": "hit"}, {"type": "image"}])),
            ("hit\n[image]", False),
        ),
        (NS(**MCP, result=NS(content=[], structured_content={"n": 1})), ('{"n": 1}', False)),
        (NS(**MCP, result=None, error=NS(message="boom")), ("boom", True)),
        (
            NS(
                **DYNAMIC,
                content_items=[block(type="inputText", text="a"), block(type="inputImage")],
            ),
            ("a\n[inputImage]", False),
        ),
        (NS(**DYNAMIC, content_items=None, success=False), ("", True)),
        (NS(type="fileChange", changes=[], status=NS(value="failed")), ("failed", True)),
    ],
)
def test_tool_result_of_each_item(tmp_path, item, expected):
    seen = []
    handle = FakeHandle([item_done(item), completed()])
    asyncio.run(monitor(handle, CodexLimits(10, 1000), request(tmp_path, on_event=seen.append)))
    assert [e.kind for e in seen] == ["tool", "tool_result"]
    assert seen[1].text == seen[0].text
    assert (seen[1].data["output"], seen[1].data["is_error"]) == expected


def test_subagent_call_has_no_tool_result(tmp_path):
    seen = []
    item = NS(type="collabAgentToolCall", tool="spawn", prompt="p", status=NS(value="completed"))
    handle = FakeHandle([item_done(item), completed()])
    asyncio.run(monitor(handle, CodexLimits(10, 1000), request(tmp_path, on_event=seen.append)))
    assert [(e.kind, e.text) for e in seen] == [("tool", "spawn")]


def test_tool_items_pass_their_input(tmp_path):
    items = [
        NS(type="mcpToolCall", tool="search", arguments={"q": "x"}),
        NS(type="dynamicToolCall", tool="open", arguments={"path": "a"}),
        NS(type="collabAgentToolCall", tool="spawn", prompt="調べて"),
        NS(type="collabAgentToolCall", tool="wait", prompt=None),
    ]
    events = []
    handle = FakeHandle([*map(item_done, items), completed()])
    asyncio.run(monitor(handle, CodexLimits(10, 1000), request(tmp_path, on_event=events.append)))
    assert [(e.text, e.data["input"]) for e in events if e.kind == "tool"] == [
        ("search", {"q": "x"}),
        ("open", {"path": "a"}),
        ("spawn", "調べて"),
        ("wait", None),
    ]


def test_item_limit_interrupts(tmp_path):
    handle = FakeHandle(
        [item_done(message("a")), item_done(message("b")), completed("interrupted")]
    )
    state = asyncio.run(monitor(handle, CodexLimits(1, 1000), request(tmp_path)))
    assert (state.limit_reason, handle.interrupts) == ("max_items", 1)
    r = finish(state, tmp_path)
    assert (r.status, r.terminal_reason) == ("limit_exceeded", "max_items")


def test_token_limit_interrupts(tmp_path):
    handle = FakeHandle([usage(100), usage(200), completed("interrupted")])
    state = asyncio.run(monitor(handle, CodexLimits(10, 100), request(tmp_path)))
    assert (state.limit_reason, handle.interrupts) == ("max_total_tokens", 1)
    assert finish(state, tmp_path).status == "limit_exceeded"


def test_failed_and_missing_turn(tmp_path):
    handle = FakeHandle(
        [
            event("error", turn_id="turn", error=NS(message="boom")),
            completed("failed", NS(message="x")),
        ]
    )
    state = asyncio.run(monitor(handle, CodexLimits(10, 1000), request(tmp_path)))
    r = finish(state, tmp_path)
    assert (r.status, r.terminal_reason, r.extra["turn_error"], r.extra["errors"]) == (
        "failed",
        "failed",
        "x",
        ["boom"],
    )
    r = finish(
        asyncio.run(monitor(FakeHandle([]), CodexLimits(10, 1000), request(tmp_path))), tmp_path
    )
    assert (r.status, r.terminal_reason) == ("failed", "no_result")


# --- run()（AsyncCodex をスタブにする） ---


class FakeThread:
    id = "thread-1"

    def __init__(self, handle):
        self.handle, self.turns = handle, []

    async def read(self):
        return NS(thread=NS(model="gpt-5.6-luna-2026"))

    async def turn(self, prompt, **kw):
        self.turns.append((prompt, kw))
        return self.handle


def install_fake_codex(monkeypatch, handle, home):
    import openai_codex as sdk
    import agentflow.cores.codex.core as codex_core

    monkeypatch.setattr(codex_core, "core_home", lambda log_dir, name: home)
    monkeypatch.setenv("CODEX_SQLITE_HOME", "/unwanted")
    captured: dict = {"closed": 0}

    class FakeAsyncCodex:
        def __init__(self, *a, **k):
            captured["config"] = a[0]
            self.thread = FakeThread(handle)
            captured["codex"] = self

        async def thread_start(self, **kw):
            captured["thread_kwargs"] = kw
            return self.thread

        async def close(self):
            captured["closed"] += 1

    monkeypatch.setattr(sdk, "AsyncCodex", FakeAsyncCodex)
    return sdk, captured


@needs_sdk
def test_run_passes_options(tmp_path, monkeypatch):
    sdk, captured = install_fake_codex(
        monkeypatch, FakeHandle([item_done(message("done")), completed()]), tmp_path / "home"
    )
    r = asyncio.run(CORE.run(request(tmp_path, access="read-only", options=CodexOptions("low"))))
    kw = captured["thread_kwargs"]
    assert (
        kw["sandbox"] == sdk.Sandbox.read_only and kw["approval_mode"] == sdk.ApprovalMode.deny_all
    )
    assert (kw["cwd"], kw["developer_instructions"], kw["model"], kw["ephemeral"]) == (
        str(tmp_path),
        "sys",
        "gpt-5.6-luna",
        False,
    )
    assert captured["config"].env == {
        "CODEX_HOME": r.extra["codex_home"],
        "CODEX_SQLITE_HOME": r.extra["codex_home"],
    }
    prompt, turn_kw = captured["codex"].thread.turns[0]
    assert prompt == "p" and turn_kw["effort"].value == "low"
    assert (r.status, r.model, r.session_id, r.text) == (
        "success",
        "gpt-5.6-luna-2026",
        "thread-1",
        "done",
    )
    assert captured["closed"] == 1


@needs_sdk
def test_timeout_interrupts_and_closes(tmp_path, monkeypatch):
    """共通層のタイムアウトでキャンセルされても、interrupt と close を行い timeout として記録する。"""
    handle = FakeHandle([], hang=True)
    _, captured = install_fake_codex(monkeypatch, handle, tmp_path / "home")
    path = tmp_path / "config.toml"
    path.write_text(
        CONFIG.replace("timeout_seconds = 5", "timeout_seconds = 0.05"), encoding="utf-8"
    )
    resolved = load_config(
        path, workflows={"minimal_agent": WorkflowSpec(frozenset({"agent"}))}
    ).resolve_component("minimal_agent", "agent")
    log = tmp_path / "agent.jsonl"
    r = asyncio.run(
        run_agent(
            resolved,
            prompt="p",
            system_prompt=None,
            workdir=tmp_path,
            access="read-only",
            on_event=None,
            log_file=log,
        )
    )
    assert r.status == "timeout" and handle.interrupts == 1 and captured["closed"] == 1
    assert r.session_id == "thread-1"
    assert r.extra["codex_home"] == str(tmp_path / "home")
    row = json.loads(log.read_text().splitlines()[0])
    assert row["core"] == "codex" and row["outcome"] == "timeout"


@needs_sdk
def test_post_check_restores_protected_file(tmp_path, monkeypatch):
    """事前に拒否できないので、共通層の事後検査が todo.json を元に戻して violations に入れる。"""
    todo = tmp_path / "todo.json"
    todo.write_text('{"tasks": []}', encoding="utf-8")

    class WritingHandle(FakeHandle):
        async def stream(self):
            todo.write_text("{}", encoding="utf-8")
            async for e in super().stream():
                yield e

    install_fake_codex(monkeypatch, WritingHandle([completed()]), tmp_path / "home")
    path = tmp_path / "config.toml"
    path.write_text(CONFIG, encoding="utf-8")
    resolved = load_config(
        path, workflows={"minimal_agent": WorkflowSpec(frozenset({"agent"}))}
    ).resolve_component("minimal_agent", "agent")
    r = asyncio.run(
        run_agent(
            resolved,
            prompt="p",
            system_prompt="s",
            workdir=tmp_path,
            access="workspace-write",
            protected_paths=(todo,),
            on_event=None,
            log_file=tmp_path / "agent.jsonl",
        )
    )
    assert r.violations == (str(todo.resolve()),)
    assert todo.read_text(encoding="utf-8") == '{"tasks": []}'


def test_missing_sdk_message(tmp_path, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "openai_codex":
            raise ImportError("nope")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="--extra codex"):
        asyncio.run(CORE.run(request(tmp_path)))
