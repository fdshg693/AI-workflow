"""cores/claude の単体テスト。SDK の query() はスタブに差し替え、実 API は呼ばない。

claude-agent-sdk（extra `claude`）が無い環境ではスキップする。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

sdk = pytest.importorskip("claude_agent_sdk")

from agentflow.common.config import WorkflowSpec, load_config  # noqa: E402
from agentflow.common.interface import AgentRequest, AskTool  # noqa: E402
from agentflow.common.registry import Registry  # noqa: E402
from agentflow.common.run import run_agent  # noqa: E402
from agentflow.common.validate import Checker  # noqa: E402
from agentflow.cores.claude import CORE  # noqa: E402
from agentflow.cores.claude.core import (  # noqa: E402
    ClaudeLimits,
    ClaudeOptions,
    ClaudeProvider,
    UNKNOWN_TOOL,
    deny_rules,
    error_kind_of,
    make_protect_hook,
    make_read_scope_hook,
    make_write_scope_hook,
    normalize_usage,
    outside_readable,
    outside_writable,
    protected_hit,
    status_of,
)

CONFIG = """
[models]
default = "haiku"
[models.haiku]
core = "claude"
id = "haiku"
note = "軽い作業"
[cores.claude]
[workflows.minimal_agent.components.agent]
limits.timeout_seconds = 5
limits.claude = { max_turns = 3, max_budget_usd = 0.5 }
"""


def result_message(**kw):
    base = dict(
        subtype="success",
        duration_ms=10,
        duration_api_ms=8,
        is_error=False,
        num_turns=2,
        session_id="sess",
        total_cost_usd=0.01,
        usage={
            "input_tokens": 10,
            "output_tokens": 5,
            "cache_read_input_tokens": 3,
            "service_tier": "x",
        },
        result="done",
        model_usage={"claude-haiku-4-5": {}},
        terminal_reason="completed",
        stop_reason="end_turn",
    )
    base.update(kw)
    return sdk.ResultMessage(**base)


def stub_query(messages, captured: dict | None = None, raises: Exception | None = None):
    async def query(*, prompt, options=None, transport=None):
        if captured is not None:
            captured.update(prompt=prompt, options=options)
        for m in messages:
            yield m
        if raises is not None:
            raise raises

    return query


def load_minimal(path: Path):
    return load_config(path, workflows={"minimal_agent": WorkflowSpec(frozenset({"agent"}))})


def request(tmp_path: Path, **kw) -> AgentRequest:
    base = dict(
        prompt="p",
        system_prompt="sys",
        workdir=tmp_path,
        access="workspace-write",
        alias="haiku",
        model_id="haiku",
        limits=ClaudeLimits(3, 0.5),
    )
    base.update(kw)
    return AgentRequest(**base)


# --- 設定の検証 ---


def test_parse_limits_and_unknown_keys(tmp_path):
    c = Checker(tmp_path / "config.toml")
    assert CORE.parse_limits({"max_turns": 2, "max_budget_usd": 1}, c, "l") == ClaudeLimits(2, 1.0)
    with pytest.raises(ValueError, match="l.max_items: 未知のキー"):
        CORE.parse_limits({"max_turns": 2, "max_budget_usd": 1, "max_items": 3}, c, "l")
    with pytest.raises(ValueError, match="l.max_budget_usd"):
        CORE.parse_limits({"max_turns": 2}, c, "l")
    with pytest.raises(ValueError, match="cores.claude.foo: 未知のキー"):
        CORE.parse_config({"foo": 1}, c, "cores.claude")
    assert CORE.parse_options({"effort": "high"}, c, "o") == ClaudeOptions("high")
    with pytest.raises(ValueError, match="o.effort"):
        CORE.parse_options({"effort": "huge"}, c, "o")
    assert CORE.parse_provider({}, c, "p") == ClaudeProvider()


def test_call_cost_cap_is_the_budget():
    assert CORE.call_cost_cap(ClaudeLimits(2, 1.5)) == 1.5


def test_registered_in_default_registry(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG, encoding="utf-8")
    config = load_minimal(path)
    resolved = config.resolve_component("minimal_agent", "agent")
    assert resolved.core is CORE
    assert resolved.limits == ClaudeLimits(3, 0.5)
    assert resolved.with_limit("claude", "max_turns", 9).limits == ClaudeLimits(9, 0.5)


# --- 保護ファイル ---


@pytest.mark.parametrize(
    "tool_input",
    [
        {"file_path": "todo.json"},
        {"file_path": "./sub/../todo.json"},
        {"file_path": "TODO.JSON"},
        {"path": "C:\\x\\todo.json"},
        {"pattern": "**/todo.json"},
        {"pattern": "todo.*"},
        {"pattern": "x", "glob": "*.json"},
        {"pattern": "tasks", "glob": "todo.json"},
    ],
)
def test_protected_hit(tmp_path, tool_input):
    protected = ((tmp_path / "todo.json").resolve(),)
    assert protected_hit(tool_input, tmp_path, protected) == protected[0]


@pytest.mark.parametrize(
    "tool_input",
    [
        {"file_path": "RESULT.json"},
        {"path": "."},
        {"pattern": "*.md"},
        {"pattern": "todo", "glob": "*.md"},
        {"pattern": "x", "glob": "!**/node_modules/**"},
        {"pattern": "x", "glob": "!*.json"},
        {"pattern": "**/src/**/*"},
    ],
)
def test_protected_miss(tmp_path, tool_input):
    protected = ((tmp_path / "todo.json").resolve(),)
    assert protected_hit(tool_input, tmp_path, protected) is None


def test_hook_output(tmp_path):
    hook = make_protect_hook(tmp_path, ((tmp_path / "todo.json").resolve(),))
    denied = asyncio.run(
        hook({"tool_name": "Read", "tool_input": {"file_path": "todo.json"}}, None, {})
    )
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert asyncio.run(hook({"tool_input": {"file_path": "a.md"}}, None, {})) == {}


def test_deny_rules(tmp_path):
    inside, outside = tmp_path / "todo.json", Path("/elsewhere/x.json")
    assert deny_rules(tmp_path, (inside, outside)) == [
        "Read(./todo.json)",
        "Edit(./todo.json)",
        "Read(//elsewhere/x.json)",
        "Edit(//elsewhere/x.json)",
    ]


# --- 書き込み範囲 ---


def test_outside_writable(tmp_path):
    root = tmp_path.resolve()
    (root / "src").mkdir()
    (root / "outside").mkdir()
    (root / "src/link").symlink_to(root / "outside")
    writable = (root / "src", root / "one.py")

    def denied(raw):
        return outside_writable({"file_path": raw}, root, writable) is not None

    assert not denied("src/new/deep.py")
    assert not denied(str(root / "one.py"))
    assert denied("two.py")
    assert denied("sub/one.py")  # 同じ名前の別のファイル
    assert denied("src/../two.py")
    assert denied("src/link/x.py")  # リンクの先は範囲の外
    assert denied("src2/x.py")  # 名前の前方一致では通さない
    assert denied("/etc/hosts")
    assert denied("")
    assert outside_writable({}, root, writable) is not None
    assert outside_writable({"notebook_path": "a.ipynb"}, root, writable) == "a.ipynb"
    assert outside_writable({"file_path": "src/a.py"}, root, ()) == "src/a.py"


def test_write_scope_hook_denies_only_writes(tmp_path):
    root = tmp_path.resolve()
    options = CORE.build_options(request(root, writable_paths=(root / "src",)), sdk)
    (matcher,) = options.hooks["PreToolUse"]
    assert "Read" not in matcher.matcher and "Grep" not in matcher.matcher  # 読み取りは制限しない
    assert {"Write", "Edit"} <= set(matcher.matcher.split("|"))
    assert options.disallowed_tools == []

    hook = make_write_scope_hook(root, (root / "src",))
    out = asyncio.run(hook({"tool_name": "Edit", "tool_input": {"file_path": "a.py"}}, None, {}))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert asyncio.run(hook({"tool_input": {"file_path": "src/a.py"}}, None, {})) == {}


def test_write_scope_combines_with_protection(tmp_path):
    root = tmp_path.resolve()
    options = CORE.build_options(
        request(root, writable_paths=(root,), protected_paths=(root / "todo.json",)), sdk
    )
    assert len(options.hooks["PreToolUse"]) == 2


# --- 読み取り範囲 ---


def test_outside_readable(tmp_path):
    root = tmp_path.resolve()
    step = root / "step"
    step.mkdir()
    (root / "secret.json").write_text("{}")

    def denied(tool, workdir=step, **tool_input):
        return outside_readable(tool, tool_input, workdir, (step,)) is not None

    assert not denied("Read", file_path="task.md")
    assert not denied("Read", file_path=str(step / "sub/a.jpg"))
    assert denied("Read", file_path="../secret.json")
    assert denied("Read", file_path=str(root / "secret.json"))
    assert denied("Read", file_path="~/.ssh/id_rsa")
    assert denied("Read", file_path=str(root / "step2/a.md"))  # 名前の前方一致では通さない
    # パスを省いた検索は、作業ディレクトリ全体を見る
    assert not denied("Grep", pattern="a..b") and not denied("Glob", pattern="**/*.jpg")
    assert denied("Grep", workdir=root, pattern="x") and denied("Glob", workdir=root, pattern="*")
    assert denied("Grep", pattern="x", path="..")
    assert denied("Glob", pattern="../*") and denied("Glob", pattern="*/../../*")
    assert denied("Glob", pattern=f"{root.as_posix()}/*.json")
    assert denied("Glob", pattern="{/etc,x}/*") and denied("Grep", pattern="x", glob="../*.json")
    assert not denied("Glob", workdir=root, path="step", pattern="*.md")
    assert not denied("Glob", workdir=root, path="step", pattern="sub/*.md")


def test_readable_scope_hook(tmp_path):
    root = tmp_path.resolve()
    options = CORE.build_options(request(root, access="read-only", readable_paths=(root,)), sdk)
    (matcher,) = options.hooks["PreToolUse"]
    assert {"Read", "Glob", "Grep"} <= set(matcher.matcher.split("|"))

    hook = make_read_scope_hook(root, (root / "in",))
    out = asyncio.run(hook({"tool_name": "Read", "tool_input": {"file_path": "a"}}, None, {}))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    inside = {"tool_name": "Read", "tool_input": {"file_path": "in/a"}}
    assert asyncio.run(hook(inside, None, {})) == {}


# --- オプションの組み立て ---


def test_ask_tool_is_the_only_addition(tmp_path):
    ask = AskTool("srv", "ask", "py", ("-P", "-m", "x"), 2400.0)
    plain = CORE.build_options(request(tmp_path), sdk)
    options = CORE.build_options(request(tmp_path, ask=ask), sdk)
    assert plain.mcp_servers == {} and plain.allowed_tools == plain.tools
    assert options.mcp_servers == {
        "srv": {
            "type": "stdio",
            "command": "py",
            "args": ["-P", "-m", "x"],
            "timeout": 2_400_000,
            "alwaysLoad": True,
        }
    }
    assert options.allowed_tools == [*plain.allowed_tools, "mcp__srv__ask"]
    assert options.tools == plain.tools and options.permission_mode == plain.permission_mode
    assert CORE.capabilities.ask


def test_build_options(tmp_path, monkeypatch):
    ro = CORE.build_options(request(tmp_path, access="read-only"), sdk)
    assert ro.tools == ["Read", "Glob", "Grep"] and "Bash" not in ro.allowed_tools
    assert ro.max_buffer_size >= 16 * 1024 * 1024  # 大きい画像を Read しても落ちない
    assert not ro.mcp_servers
    assert ro.setting_sources == [] and ro.hooks is None and ro.disallowed_tools == []
    assert (ro.max_turns, ro.max_budget_usd, ro.cwd) == (3, 0.5, str(tmp_path))
    assert ro.env == {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}

    rw = CORE.build_options(
        request(tmp_path, protected_paths=(tmp_path / "todo.json",), options=ClaudeOptions("low")),
        sdk,
    )
    assert rw.tools == ["Read", "Write", "Edit", "Glob", "Grep"]
    assert rw.permission_mode == "acceptEdits" and rw.effort == "low"
    assert "PreToolUse" in rw.hooks and "Read(./todo.json)" in rw.disallowed_tools

    monkeypatch.setenv("MY_KEY", "k")
    p = CORE.build_options(request(tmp_path, provider=ClaudeProvider("MY_KEY", "https://x")), sdk)
    assert p.env == {
        "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
        "ANTHROPIC_API_KEY": "k",
        "ANTHROPIC_BASE_URL": "https://x",
    }
    monkeypatch.delenv("MY_KEY")
    with pytest.raises(RuntimeError, match="MY_KEY"):
        CORE.build_options(request(tmp_path, provider=ClaudeProvider("MY_KEY")), sdk)


# --- 結果の変換 ---


def test_status_and_usage():
    assert status_of("success", False) == "success"
    assert status_of("success", True) == "failed"
    assert status_of("error_max_turns", True) == "limit_exceeded"
    assert status_of("error_max_budget_usd", True) == "limit_exceeded"
    assert status_of("error_during_execution", True) == "failed"
    assert normalize_usage({"input_tokens": 1, "output_tokens": 2, "service_tier": "s"}) == {
        "input_tokens": 1,
        "output_tokens": 2,
        "total_tokens": 3,
    }
    assert normalize_usage(None) == {}


def test_run_converts_messages(tmp_path, monkeypatch):
    messages = [
        sdk.SystemMessage("init", {"model": "claude-haiku-4-5", "session_id": "sess"}),
        sdk.AssistantMessage(
            content=[sdk.TextBlock("hello"), sdk.ToolUseBlock("t1", "Read", {"file_path": "a"})],
            model="claude-haiku-4-5-20251001",
        ),
        result_message(),
    ]
    captured: dict = {}
    monkeypatch.setattr(sdk, "query", stub_query(messages, captured))
    events = []
    result = asyncio.run(CORE.run(request(tmp_path, on_event=events.append)))
    assert captured["prompt"] == "p" and captured["options"].system_prompt == "sys"
    assert [(e.kind, e.text) for e in events if e.kind != "session"][:2] == [
        ("text", "hello"),
        ("tool", "Read"),
    ]
    assert [e.data["input"] for e in events if e.kind == "tool"] == [{"file_path": "a"}]
    assert events[-1].kind == "result"
    assert result.status == "success" and result.terminal_reason == "completed"
    assert result.model == "claude-haiku-4-5-20251001" and result.session_id == "sess"
    assert result.usage["total_tokens"] == 18 and result.cost_usd == 0.01 and result.text == "done"
    assert result.extra["canonicalModel"] == ["claude-haiku-4-5"]
    assert result.extra["init_model"] == "claude-haiku-4-5"


def test_run_emits_tool_results(tmp_path, monkeypatch):
    """結果は並行した呼び出しと順番が違ってもよく、ツール名は ID から引く。"""
    calls = [sdk.ToolUseBlock("t1", "Read", {}), sdk.ToolUseBlock("t2", "Grep", {})]
    image = {"type": "image", "source": {"type": "base64", "data": "AAAA"}}
    messages = [
        sdk.UserMessage(content="ツールの結果ではない文字列"),
        sdk.AssistantMessage(content=calls, model="m"),
        sdk.UserMessage(content=[sdk.ToolResultBlock("t2", "見つからない", True)]),
        sdk.UserMessage(
            content=[
                sdk.TextBlock("結果ではないブロック"),
                sdk.ToolResultBlock("t1", [{"type": "text", "text": "1 行目"}, image]),
                sdk.ToolResultBlock("t1", None),
                sdk.ToolResultBlock("other", "x"),
            ]
        ),
        result_message(),
    ]
    monkeypatch.setattr(sdk, "query", stub_query(messages))
    events = []
    asyncio.run(CORE.run(request(tmp_path, on_event=events.append)))
    assert [(e.text, e.data) for e in events if e.kind == "tool_result"] == [
        ("Grep", {"output": "見つからない", "is_error": True}),
        ("Read", {"output": "1 行目\n[image]", "is_error": False}),
        ("Read", {"output": "", "is_error": False}),
        (UNKNOWN_TOOL, {"output": "x", "is_error": False}),
    ]
    assert not [e for e in events if e.kind == "text"]


def test_run_limit_and_no_result(tmp_path, monkeypatch):
    monkeypatch.setattr(
        sdk,
        "query",
        stub_query(
            [result_message(subtype="error_max_turns", is_error=True, terminal_reason=None)]
        ),
    )
    r = asyncio.run(CORE.run(request(tmp_path)))
    assert (r.status, r.terminal_reason) == ("limit_exceeded", "error_max_turns")

    monkeypatch.setattr(sdk, "query", stub_query([sdk.SystemMessage("init", {"model": "m"})]))
    r = asyncio.run(CORE.run(request(tmp_path)))
    assert (r.status, r.terminal_reason, r.model) == ("failed", "no_result", "m")


def rate_limit(status: str, resets_at: int | None = None):
    info = sdk.RateLimitInfo(status=status, resets_at=resets_at)
    return sdk.RateLimitEvent(rate_limit_info=info, uuid="u", session_id="sess")


def test_error_kind_of():
    assert error_kind_of("failed", 429, False) == "usage_limit"
    assert error_kind_of("failed", None, True) == "usage_limit"
    assert error_kind_of("failed", 529, False) == error_kind_of("failed", 500, True) == "overloaded"
    assert error_kind_of("failed", 401, False) == "auth"
    assert error_kind_of("failed", 400, False) is error_kind_of("failed", None, False) is None
    assert error_kind_of("success", None, True) is None  # 上限に触れても、最後まで動けば成功
    assert error_kind_of("limit_exceeded", None, True) is None


@pytest.mark.parametrize(
    ("message", "events", "expected"),
    [
        (
            {"api_error_status": 429, "terminal_reason": "api_error"},
            [rate_limit("allowed_warning", 5), rate_limit("rejected", 1234)],
            ("failed", "api_error", "usage_limit", 1234),
        ),
        (
            {"api_error_status": 529, "terminal_reason": "api_error"},
            [],
            ("failed", "api_error", "overloaded", None),
        ),
        (
            {"api_error_status": 401, "terminal_reason": "api_error"},
            [],
            ("failed", "api_error", "auth", None),
        ),
        (
            {"subtype": "error_max_turns", "terminal_reason": "max_turns"},
            [],
            ("limit_exceeded", "max_turns", None, None),
        ),
    ],
)
def test_error_result_is_returned_instead_of_the_exception(
    tmp_path, monkeypatch, message, events, expected
):
    """SDK はエラーの結果のあとに ResultError を投げる。費用と理由を失わずに返す。"""
    messages = [*events, result_message(is_error=True, **message)]
    error = sdk.ResultError("Claude Code returned an error result")
    monkeypatch.setattr(sdk, "query", stub_query(messages, raises=error))
    r = asyncio.run(CORE.run(request(tmp_path)))
    assert (r.status, r.terminal_reason, r.error_kind, r.retry_at) == expected
    assert r.cost_usd == 0.01


def test_exception_without_a_result_is_raised(tmp_path, monkeypatch):
    monkeypatch.setattr(sdk, "query", stub_query([], raises=sdk.ProcessError("died")))
    with pytest.raises(sdk.ProcessError, match="died"):
        asyncio.run(CORE.run(request(tmp_path)))


def test_run_agent_logs_claude_fields(tmp_path, monkeypatch):
    """共通層を通したとき、旧 claude-wrapper のログ項目（init_model / canonicalModel / terminal_reason）が残る。"""
    path = tmp_path / "config.toml"
    path.write_text(CONFIG, encoding="utf-8")
    resolved = load_minimal(path).resolve_component("minimal_agent", "agent")
    monkeypatch.setattr(
        sdk, "query", stub_query([sdk.SystemMessage("init", {"model": "m"}), result_message()])
    )
    log = tmp_path / "agent.jsonl"
    asyncio.run(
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
    row = json.loads(log.read_text().splitlines()[0])
    assert row["core"] == "claude" and row["outcome"] == "success"
    assert row["terminal_reason"] == "completed" and row["usage"]["total_tokens"] == 18
    assert row["extra"]["init_model"] == "m" and row["extra"]["canonicalModel"] == [
        "claude-haiku-4-5"
    ]


def test_missing_sdk_message(tmp_path, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "claude_agent_sdk":
            raise ImportError("nope")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="--extra claude"):
        asyncio.run(CORE.run(request(tmp_path)))


def test_registry_lazy(tmp_path):
    assert Registry().get("claude") is CORE


# --- full（普段の Claude Code と同じ道具と設定） ---


def hook_reason(options, tool_name, tool_input) -> str | None:
    """matcher に合うフックを順に呼び、最初の拒否の理由を返す。"""
    for matcher in options.hooks["PreToolUse"]:
        if tool_name in matcher.matcher.split("|"):
            for hook in matcher.hooks:
                out = asyncio.run(
                    hook({"tool_name": tool_name, "tool_input": tool_input}, None, {})
                )
                if out:
                    return out["hookSpecificOutput"]["permissionDecisionReason"]
    return None


def test_full_access_options(tmp_path):
    options = CORE.build_options(request(tmp_path, access="full"), sdk)
    assert {"Bash", "Skill", "Agent", "WebFetch", "WebSearch", "Edit"} <= set(options.tools)
    assert "AskUserQuestion" not in options.tools and options.allowed_tools == options.tools
    assert options.permission_mode == "dontAsk"
    assert options.setting_sources == ["user", "project", "local"] and options.strict_mcp_config
    assert options.env == {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    assert options.system_prompt == {"type": "preset", "preset": "claude_code", "append": "sys"}
    bare = CORE.build_options(request(tmp_path, access="full", system_prompt=None), sdk)
    assert bare.system_prompt == {"type": "preset", "preset": "claude_code"}


@pytest.mark.parametrize("access", ["read-only", "workspace-write"])
def test_other_access_reads_no_settings(tmp_path, access):
    options = CORE.build_options(request(tmp_path, access=access), sdk)
    assert options.setting_sources == [] and "Bash" not in options.tools
    assert options.permission_mode == "acceptEdits" and options.system_prompt == "sys"


def test_full_access_denies_commands(tmp_path):
    options = CORE.build_options(
        request(tmp_path, access="full", denied_commands=(("mytool", "answer"),)), sdk
    )
    assert "git push" in hook_reason(options, "Bash", {"command": "cd x && git push"})
    assert "mytool answer" in hook_reason(options, "Bash", {"command": "mytool answer 1"})
    assert hook_reason(options, "Bash", {"command": "echo 'git push'"}) is None
    assert hook_reason(options, "Bash", {}) is None


def test_full_access_protects_only_the_same_path(tmp_path):
    root = tmp_path.resolve()
    protected = (root / ".agentflow/.gitignore",)
    options = CORE.build_options(request(root, access="full", protected_paths=protected), sdk)
    assert hook_reason(options, "Edit", {"file_path": ".agentflow/.gitignore"})
    assert hook_reason(options, "Edit", {"file_path": ".AGENTFLOW/x/../.gitignore"})
    assert hook_reason(options, "Edit", {"file_path": ".gitignore"}) is None
    assert hook_reason(options, "Grep", {"pattern": "x", "glob": ".git*"}) is None
    assert "Read(./.agentflow/.gitignore)" in options.disallowed_tools
    narrow = CORE.build_options(request(root, protected_paths=protected), sdk)
    assert hook_reason(narrow, "Read", {"file_path": ".agentflow/.gitignore"})
    assert hook_reason(narrow, "Read", {"file_path": ".gitignore"}) is None


def test_grep_pattern_is_not_a_path(tmp_path):
    root = tmp_path.resolve()
    options = CORE.build_options(request(root, protected_paths=(root / ".agentflow/.env",)), sdk)
    assert hook_reason(options, "Grep", {"pattern": r"AI_MODEL|\.env\b"}) is None
    assert hook_reason(options, "Grep", {"pattern": "x", "glob": "**/.env"})
    assert hook_reason(options, "Glob", {"pattern": "**/.env"})
    assert hook_reason(options, "Read", {"file_path": "sub/.env"})


# --- 構造化した答え ---

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


@pytest.mark.parametrize(
    ("message", "status", "answer", "error"),
    [
        ({"structured_output": {"ok": True}}, "success", {"ok": True}, None),
        ({}, "success", None, "ありません"),
        (
            {"subtype": "error_max_structured_output_retries", "is_error": True},
            "success",
            None,
            "形になりません",
        ),
        ({"subtype": "error_max_turns", "is_error": True}, "limit_exceeded", None, "max_turns"),
        ({"is_error": True, "structured_output": {"ok": True}}, "failed", None, "最後まで"),
    ],
)
def test_structured_answer(tmp_path, monkeypatch, message, status, answer, error):
    captured: dict = {}
    monkeypatch.setattr(sdk, "query", stub_query([result_message(**message)], captured))
    result = asyncio.run(CORE.run(request(tmp_path, answer_schema=SCHEMA)))
    assert captured["options"].output_format == {"type": "json_schema", "schema": SCHEMA}
    assert (result.status, result.answer) == (status, answer)
    assert result.answer_error is None if error is None else error in result.answer_error


def test_answer_is_ignored_when_not_requested(tmp_path, monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(sdk, "query", stub_query([result_message()], captured))
    result = asyncio.run(CORE.run(request(tmp_path)))
    assert captured["options"].output_format is None
    assert result.answer is None and result.answer_error is None
