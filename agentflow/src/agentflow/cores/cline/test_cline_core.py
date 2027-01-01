"""cline コアの単体テスト。Node・SDK の代わりに、台本どおりに JSON Lines を返す Python の偽ブリッジを起動する。"""

from __future__ import annotations

import json
import sys
import time
import textwrap
from pathlib import Path

import anyio
import pytest

from agentflow.common.config import WorkflowSpec, load_config
from agentflow.common.interface import AgentRequest
from agentflow.common.registry import Registry
from agentflow.common.validate import Checker
from agentflow.cores.cline import CORE
from agentflow.cores.cline import bridge_client
from agentflow.cores.cline import core as core_module
from agentflow.cores.cline.core import ClineConfig, ClineLimits, ClineProvider

checker = Checker(Path("config.toml"))

# 偽ブリッジ。FAKE_BRIDGE_SCENARIO の台本で動き、受け取った要求を FAKE_BRIDGE_RECORD に 1 行ずつ書く。
FAKE_BRIDGE = textwrap.dedent(
    r"""
    import json, os, signal, sys, time
    scenario = os.environ["FAKE_BRIDGE_SCENARIO"]
    record = open(os.environ["FAKE_BRIDGE_RECORD"], "a", encoding="utf-8")
    def send(m):
        sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()
    def recv():
        line = sys.stdin.readline()
        if line:
            record.write(line); record.flush()
            return json.loads(line)
        record.write('{"type": "<eof>"}\n'); record.flush()
        return None
    if scenario == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    send({"type": "ready", "sdkVersion": "0.2.0", "startupMs": 42})
    run = recv()
    rid = run["id"]
    if scenario == "crash":
        sys.exit(3)
    send({"type": "event", "id": rid, "kind": "session", "sessionId": "ss", "text": ""})
    send({"type": "error", "id": None, "message": "noise"})
    send({"type": "event", "id": "other", "kind": "text", "text": "not mine"})
    send({"type": "event", "id": rid, "kind": "tool", "text": "read_file", "input": {"path": "a.py"}})
    send({"type": "event", "id": rid, "kind": "tool_result", "text": "read_file", "output": {"content": "body"}})
    send({"type": "event", "id": rid, "kind": "tool_result", "text": ""})
    send({"type": "event", "id": rid, "kind": "notice", "text": "retrying", "noticeKind": "provider_error_retry"})
    send({"type": "event", "id": rid, "kind": "text", "text": "hello"})
    send({"type": "event", "id": rid, "kind": "tool_error", "text": "read_file: denied"})
    if scenario in ("completed", "max_total_tokens", "max_iterations", "failed"):
        send({"type": "result", "id": rid, "reason": scenario, "sdkStatus": "completed",
              "iterations": 2, "usage": {"inputTokens": 10, "outputTokens": 5, "cacheReadTokens": 3,
              "totalCost": 0}, "cost": 0, "text": "final " + "x" * 200000, "agentId": "ag", "runId": "rn",
              "sessionId": "ss", "error": None})
    elif scenario == "error":
        send({"type": "error", "id": rid, "message": "bad request"})
    elif scenario == "hang":
        msg = recv()
        if msg and msg["type"] == "abort":
            send({"type": "result", "id": rid, "reason": "aborted", "usage": {}, "text": ""})
    elif scenario == "stubborn":
        while True:
            time.sleep(1)
    recv()  # stdin が閉じるまで待つ
    """
)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    script = tmp_path / "fake_bridge.py"
    script.write_text(FAKE_BRIDGE, encoding="utf-8")
    record = tmp_path / "record.jsonl"
    record.touch()
    monkeypatch.setattr(core_module, "bridge_argv", lambda node: [sys.executable, str(script)])
    monkeypatch.setenv("FAKE_BRIDGE_RECORD", str(record))
    monkeypatch.setenv("CLINE_TEST_KEY", "sk-test")

    def received() -> list[dict]:
        return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]

    def use(scenario: str):
        monkeypatch.setenv("FAKE_BRIDGE_SCENARIO", scenario)
        return received

    return use


def make_request(tmp_path: Path, events: list | None = None, **overrides) -> AgentRequest:
    values = dict(
        prompt="do it",
        system_prompt="be nice",
        workdir=tmp_path,
        access="workspace-write",
        alias="pass",
        model_id="cline-pass/minimax-m3",
        limits=ClineLimits(max_iterations=5, max_total_tokens=1000),
        core_config=ClineConfig(),
        provider=ClineProvider("cline-pass", "CLINE_TEST_KEY"),
        protected_paths=(tmp_path / "todo.json",),
        on_event=(events.append if events is not None else None),
    )
    values.update(overrides)
    return AgentRequest(**values)


def run(request: AgentRequest):
    return anyio.run(CORE.run, request)


# --- 設定の検証 ---


def test_parse_provider():
    p = CORE.parse_provider(
        {"provider_id": "openai-compatible", "api_key_env": "X_KEY", "base_url": "http://h:1/v1"},
        checker,
        "providers.p",
    )
    assert p == ClineProvider("openai-compatible", "X_KEY", "http://h:1/v1")
    with pytest.raises(ValueError, match="providers.p.api_key_env"):
        CORE.parse_provider({"provider_id": "cline-pass"}, checker, "providers.p")
    with pytest.raises(ValueError, match="環境変数名"):
        CORE.parse_provider({"provider_id": "x", "api_key_env": "1-bad"}, checker, "providers.p")
    with pytest.raises(ValueError, match="HTTP"):
        CORE.parse_provider(
            {"provider_id": "x", "api_key_env": "K", "base_url": "ftp://h"}, checker, "providers.p"
        )


def test_parse_limits_and_config():
    limits = CORE.parse_limits(
        {"max_iterations": 3, "max_total_tokens": 10, "max_cost_usd": 1}, checker, "k"
    )
    assert limits == ClineLimits(3, 10, 1.0)
    assert (
        CORE.parse_limits({"max_iterations": 3, "max_total_tokens": 10}, checker, "k").max_cost_usd
        is None
    )
    with pytest.raises(ValueError, match="k.max_total_tokens"):
        CORE.parse_limits({"max_iterations": 3}, checker, "k")
    assert CORE.parse_config({"node": "/opt/node"}, checker, "cores.cline") == ClineConfig(
        "/opt/node"
    )


def test_alias_without_provider_rejected_at_load(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        textwrap.dedent(
            """
            [models]
            default = "pass"
            [models.pass]
            core = "cline"
            id = "cline-pass/minimax-m3"
            note = "Cline"
            [workflows.minimal_agent.components.agent]
            limits.timeout_seconds = 60
            limits.cline = { max_iterations = 1, max_total_tokens = 1000 }
            """
        ),
        encoding="utf-8",
    )
    registry = Registry(modules={"cline": "agentflow.cores.cline"})
    specs = {"minimal_agent": WorkflowSpec(frozenset({"agent"}))}
    with pytest.raises(ValueError, match=r"models\.pass\.provider: .*provider が必要"):
        load_config(path, registry=registry, workflows=specs)
    text = path.read_text(encoding="utf-8").replace(
        'note = "Cline"',
        'note = "Cline"\nprovider = "pass"\n[providers.pass]\nprovider_id = "cline-pass"\napi_key_env = "CLINE_API_KEY"',
    )
    path.write_text(text, encoding="utf-8")
    config = load_config(path, registry=registry, workflows=specs)
    resolved = config.resolve_component("minimal_agent", "agent")
    assert resolved.provider == ClineProvider("cline-pass", "CLINE_API_KEY")


# --- run() ---


def test_missing_system_prompt_has_a_direct_answer_default(tmp_path, monkeypatch):
    monkeypatch.setenv("CLINE_TEST_KEY", "sk-test")
    request = make_request(tmp_path, system_prompt=None, access="read-only")
    assert "Answer directly" in core_module.run_message(request, "run")["systemPrompt"]


def test_success_normalizes_result_and_sends_request(tmp_path, bridge):
    received = bridge("completed")
    events = []
    result = run(make_request(tmp_path, events))
    assert result.status == "success"
    assert result.terminal_reason == "completed"
    assert result.text.startswith("final ") and len(result.text) > 200000  # 長い 1 行も読める
    assert result.usage == {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_tokens": 3,
        "total_tokens": 15,
    }
    assert result.num_turns == 2
    assert result.cost_usd == 0.0
    assert result.session_id == "ss"
    assert result.model is None
    assert result.extra["bridge_startup_ms"] == 42
    assert result.extra["sdk_version"] == "0.2.0"
    assert result.extra["tool_errors"] == ["read_file: denied"]
    assert result.extra["agentId"] == "ag" and result.extra["runId"] == "rn"
    assert [(e.kind, e.text) for e in events if e.kind != "session"][:-1] == [
        ("tool", "read_file"),
        ("tool_result", "read_file"),
        ("tool_result", "（不明なツール）"),
        ("text", "[cline] retrying"),
        ("text", "hello"),
        ("tool", "read_file: denied"),
    ]
    assert [e.data for e in events if e.kind == "tool"] == [{"input": {"path": "a.py"}}, {}]
    assert [e.data for e in events if e.kind == "tool_result"] == [
        {"output": '{"content": "body"}', "is_error": False},
        {"output": "", "is_error": False},
    ]
    assert events[-1].kind == "result" and events[-1].data == {"status": "success"}

    run_msg, eof = received()
    assert eof == {"type": "<eof>"}  # 終わったら stdin を閉じる
    assert run_msg["type"] == "run"
    assert run_msg["apiKey"] == "sk-test"
    assert run_msg["providerId"] == "cline-pass"
    assert run_msg["modelId"] == "cline-pass/minimax-m3"
    assert run_msg["systemPrompt"] == "be nice"
    assert run_msg["workdir"] == str(tmp_path)
    assert run_msg["access"] == "workspace-write"
    assert run_msg["protectedPaths"] == [str(tmp_path / "todo.json")]
    assert Path(run_msg["sessionLogDir"]).parts[-2:] == ("logs", "cline_home")
    assert run_msg["limits"] == {"maxIterations": 5, "maxTotalTokens": 1000, "maxCostUsd": None}


@pytest.mark.parametrize(
    ("scenario", "status"),
    [
        ("max_total_tokens", "limit_exceeded"),
        ("max_iterations", "limit_exceeded"),
        ("failed", "failed"),
    ],
)
def test_reason_to_status(tmp_path, bridge, scenario, status):
    bridge(scenario)
    events = []
    result = run(make_request(tmp_path, events))
    assert (result.status, result.terminal_reason) == (status, scenario)
    assert events[-1].data == {"status": status}


def test_bridge_crash_is_failed(tmp_path, bridge):
    bridge("crash")
    events = []
    result = run(make_request(tmp_path, events))
    assert result.status == "failed"
    assert events[-1].kind == "result" and events[-1].data == {"status": "failed"}
    assert result.terminal_reason == "bridge_exit"
    assert result.extra["returncode"] == 3


def test_bridge_error_for_run_is_failed(tmp_path, bridge):
    bridge("error")
    result = run(make_request(tmp_path))
    assert result.status == "failed"
    assert result.terminal_reason == "bridge_error: bad request"


def test_cancel_sends_abort_and_reraises(tmp_path, bridge):
    received = bridge("hang")
    events = []

    async def main():
        with anyio.move_on_after(1) as scope:
            await CORE.run(make_request(tmp_path, events))
        return scope.cancelled_caught

    assert anyio.run(main) is True  # キャンセルを握りつぶさず再送出した
    assert [m["type"] for m in received()] == ["run", "abort", "<eof>"]
    assert ("text", "hello") in [(e.kind, e.text) for e in events]
    assert any(e.kind == "session" and e.data.get("session_id") == "ss" for e in events)


def test_cancel_kills_unresponsive_bridge(tmp_path, bridge, monkeypatch):
    """abort にも stdin の終了にも SIGTERM にも応じない子でも、待ちは上限つきで、最後は kill して戻る。"""
    bridge("stubborn")
    monkeypatch.setattr(core_module, "ABORT_WAIT_SECONDS", 0.3)
    monkeypatch.setattr(bridge_client, "CLOSE_SECONDS", 0.3)
    launched = []
    original = bridge_client.BridgeClient.launch.__func__

    async def spy(cls, argv):
        client = await original(cls, argv)
        launched.append(client)
        return client

    monkeypatch.setattr(bridge_client.BridgeClient, "launch", classmethod(spy))

    async def main():
        with anyio.move_on_after(0.5):
            await CORE.run(make_request(tmp_path))

    t0 = time.monotonic()
    anyio.run(main)
    assert time.monotonic() - t0 < 5
    assert launched[0].process.returncode is not None


def test_missing_api_key(tmp_path, bridge, monkeypatch):
    bridge("completed")
    monkeypatch.delenv("CLINE_TEST_KEY")
    with pytest.raises(RuntimeError, match="CLINE_TEST_KEY"):
        run(make_request(tmp_path))


def test_missing_provider(tmp_path, bridge):
    bridge("completed")
    with pytest.raises(RuntimeError, match="provider が必要"):
        run(make_request(tmp_path, provider=None))


def test_missing_node_modules_mentions_pnpm_install(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge_client, "SDK_MARKER", tmp_path / "missing" / "package.json")
    with pytest.raises(RuntimeError, match="pnpm install"):
        run(make_request(tmp_path))


def test_missing_node(tmp_path, monkeypatch):
    marker = tmp_path / "node_modules" / "@cline" / "agents" / "package.json"
    marker.parent.mkdir(parents=True)
    marker.write_text("{}")
    monkeypatch.setattr(bridge_client, "SDK_MARKER", marker)
    with pytest.raises(RuntimeError, match="Node.js が見つかりません"):
        run(make_request(tmp_path, core_config=ClineConfig(node="no-such-node-xyz")))
