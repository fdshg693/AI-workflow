"""agy コアの単体テスト。実 agy CLI の代わりに、NDJSON を返す Python の偽プロセスを起動する。"""

from __future__ import annotations

import json
import sys
import textwrap
import time
from pathlib import Path

import anyio
import pytest

from agentflow.common.interface import AgentRequest
from agentflow.common.validate import Checker
from agentflow.cores.agy import CORE
from agentflow.cores.agy import core as core_module
from agentflow.cores.agy.core import (
    AgyConfig,
    AgyLimits,
    AgyOptions,
    build_argv,
    build_settings,
    normalize_usage,
)

checker = Checker(Path("config.toml"))

FAKE_AGY = textwrap.dedent(
    r"""
    import json, os, sys, time

    scenario = os.environ["FAKE_AGY_SCENARIO"]
    record_path = os.environ["FAKE_AGY_RECORD"]

    argv = sys.argv[1:]
    settings_path = None
    for idx, token in enumerate(argv):
        if token == "--settings" and idx + 1 < len(argv):
            settings_path = argv[idx + 1]
    settings_data = None
    if settings_path and os.path.isfile(settings_path):
        with open(settings_path, "r", encoding="utf-8") as fp:
            settings_data = json.load(fp)

    stdin_lines = sys.stdin.read().splitlines()
    with open(record_path, "w", encoding="utf-8") as fp:
        json.dump(
            {
                "argv": argv,
                "cwd": os.getcwd(),
                "mailbox_disable": os.environ.get("AGENT_MAILBOX_DISABLE"),
                "settings_path": settings_path,
                "settings": settings_data,
                "stdin": [json.loads(line) for line in stdin_lines if line.strip()],
            },
            fp,
            ensure_ascii=False,
        )

    def send(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    if scenario == "crash":
        sys.stderr.write(("err-line-" + "x" * 100 + "\n") * 200)
        sys.stderr.flush()
        sys.exit(2)

    if scenario == "hang":
        send({"event": "init", "conversation_id": "conv-hang", "init": {"model": "gemini-4-hydrogen"}})
        send({"event": "step_update", "step_update": {"conversation_id": "conv-hang", "step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "working..."}})
        while True:
            time.sleep(0.5)

    send({"event": "init", "conversation_id": "conv-123", "init": {"model": "gemini-4-hydrogen-low"}})
    send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 0, "state": "DONE", "step_type": "user_input"}})

    if scenario == "success":
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file"}})
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "read_file", "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}}})
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 2, "state": "ERROR", "step_type": "tool", "tool_name": "write_file", "tool_info": {"error": {"message": "Permission denied for write_file(todo.json)"}}}})
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 3, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "hello "}})
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 3, "state": "DONE", "step_type": "agent_response", "text_delta": "world", "usage": {"input_tokens": 200, "output_tokens": 30, "total_tokens": 230}}})
        send({"event": "result", "result": {"conversation_id": "conv-123", "status": "SUCCESS", "response": "final " + "a" * 200000, "duration_seconds": 1.25, "num_turns": 2, "usage": {"input_tokens": 300, "output_tokens": 50, "thinking_tokens": 0, "cache_read_tokens": 10, "total_tokens": 350}}})

    elif scenario == "one_step_ok":
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "pong"}})
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "\n", "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}}})
        send({"event": "result", "result": {"conversation_id": "conv-123", "status": "SUCCESS", "response": "pong\n", "num_turns": 1, "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}}})

    elif scenario == "many_steps":
        for idx in range(1, 6):
            send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": idx, "state": "ACTIVE", "step_type": "tool", "tool_name": f"tool_{idx}"}})
            send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": idx, "state": "DONE", "step_type": "tool", "tool_name": f"tool_{idx}", "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}})
        time.sleep(5)

    elif scenario == "many_tokens_step":
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "big", "usage": {"input_tokens": 900, "output_tokens": 200, "total_tokens": 1100}}})
        time.sleep(5)

    elif scenario == "many_cached_tokens_step":
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "a", "usage": {"input_tokens": 400, "output_tokens": 50, "thinking_tokens": 40, "cache_read_tokens": 0, "total_tokens": 450}}})
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 2, "state": "DONE", "step_type": "agent_response", "text_delta": "b", "usage": {"input_tokens": 100, "output_tokens": 50, "thinking_tokens": 40, "cache_read_tokens": 400, "total_tokens": 150}}})
        time.sleep(5)

    elif scenario == "many_tokens_result":
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "ok"}})
        send({"event": "result", "result": {"conversation_id": "conv-123", "status": "SUCCESS", "response": "ok", "num_turns": 1, "usage": {"input_tokens": 900, "output_tokens": 200, "total_tokens": 1100}}})

    elif scenario == "error_result":
        send({"event": "result", "result": {"conversation_id": "conv-123", "status": "ERROR", "finished_reason": "error", "error": "invalid model selection", "num_turns": 0, "usage": {}}})
        sys.exit(1)
    """
)


@pytest.fixture
def fake_agy(tmp_path, monkeypatch):
    script = tmp_path / "fake_agy.py"
    script.write_text(FAKE_AGY, encoding="utf-8")
    record = tmp_path / "record.json"

    monkeypatch.setattr(core_module, "resolve_command", lambda command: sys.executable)
    orig_build_argv = core_module.build_argv

    def patched_argv(executable, request, settings_path):
        argv = orig_build_argv(executable, request, settings_path)
        return [argv[0], str(script), *argv[1:]]

    monkeypatch.setattr(core_module, "build_argv", patched_argv)
    monkeypatch.setenv("FAKE_AGY_RECORD", str(record))

    def read_record() -> dict:
        return json.loads(record.read_text(encoding="utf-8"))

    def use(scenario: str):
        monkeypatch.setenv("FAKE_AGY_SCENARIO", scenario)
        return read_record

    return use


def make_request(tmp_path: Path, events: list | None = None, **overrides) -> AgentRequest:
    values = dict(
        prompt="hello\n--not-a-flag",
        system_prompt=None,
        workdir=tmp_path,
        access="workspace-write",
        alias="agy-hydrogen",
        model_id="gemini-4-hydrogen",
        limits=AgyLimits(max_steps=5, max_total_tokens=1000),
        options=AgyOptions(),
        core_config=AgyConfig(),
        protected_paths=(tmp_path / "todo.json",),
        on_event=(events.append if events is not None else None),
    )
    values.update(overrides)
    return AgentRequest(**values)


def run(request: AgentRequest):
    return anyio.run(CORE.run, request)


# --- 設定の検証 ---


def test_parse_config_limits_options_provider():
    assert CORE.parse_config({}, checker, "cores.agy") == AgyConfig("agy")
    assert CORE.parse_config({"command": "/opt/agy"}, checker, "cores.agy") == AgyConfig("/opt/agy")

    limits = CORE.parse_limits({"max_steps": 10, "max_total_tokens": 50000}, checker, "k")
    assert limits == AgyLimits(max_steps=10, max_total_tokens=50000)
    with pytest.raises(ValueError, match="k.max_total_tokens"):
        CORE.parse_limits({"max_steps": 10}, checker, "k")

    assert CORE.parse_options({}, checker, "k") == AgyOptions(effort=None)
    assert CORE.parse_options({"effort": "high"}, checker, "k") == AgyOptions(effort="high")
    with pytest.raises(ValueError, match="k.effort"):
        CORE.parse_options({"effort": "ultra"}, checker, "k")

    with pytest.raises(ValueError, match="プロバイダに対応していません"):
        CORE.parse_provider({}, checker, "providers.p")


# --- --settings と argv ---


def test_build_settings_workspace_write_and_read_only(tmp_path):
    outside = tmp_path.parent / "outside-secret.txt"
    req_write = make_request(
        tmp_path,
        access="workspace-write",
        protected_paths=(tmp_path / "sub" / "todo.json", outside),
    )
    s_write = build_settings(req_write)
    assert s_write["agentMode"] == "accept-edits"
    assert s_write["toolPermission"] == "request-review"
    assert s_write["allowNonWorkspaceAccess"] is False
    assert s_write["enableTerminalSandbox"] is False
    assert s_write["artifactReviewPolicy"] == "always-proceed"
    assert s_write["disableSlashCommands"] is True
    deny = s_write["permissions"]["deny"]
    assert "command(*)" in deny
    assert "mcp(*)" in deny
    assert "read_url(*)" in deny
    assert "execute_url(*)" in deny
    assert "write_file(*)" not in deny
    assert "read_file(sub/todo.json)" in deny
    assert "write_file(sub/todo.json)" in deny
    assert f"read_file({outside.resolve().as_posix()})" in deny
    assert f"write_file({outside.resolve().as_posix()})" in deny

    req_ro = make_request(tmp_path, access="read-only", protected_paths=())
    s_ro = build_settings(req_ro)
    assert s_ro["agentMode"] == ""
    assert "write_file(*)" in s_ro["permissions"]["deny"]


def test_build_argv_includes_effort_only_when_set(tmp_path):
    settings_path = tmp_path / "s.json"
    argv_plain = build_argv("agy", make_request(tmp_path, options=AgyOptions()), settings_path)
    assert "--effort" not in argv_plain
    assert argv_plain[:7] == [
        "agy",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
        "--model",
    ]

    argv_effort = build_argv(
        "agy", make_request(tmp_path, options=AgyOptions(effort="low")), settings_path
    )
    idx = argv_effort.index("--effort")
    assert argv_effort[idx + 1] == "low"


# --- usage ---


def test_normalize_usage_total_includes_cache_read_but_not_thinking():
    raw = {
        "input_tokens": 2412,
        "output_tokens": 20,
        "thinking_tokens": 16,
        "cache_read_tokens": 10724,
    }
    expected = {**raw, "total_tokens": 13156}
    assert normalize_usage(raw) == expected
    # CLI の合計（入力＋出力）があっても結果は同じ
    assert normalize_usage({**raw, "total_tokens": 2432}) == expected


def test_normalize_usage_keeps_cli_total_without_input_and_output():
    assert normalize_usage({"total_tokens": 12}) == {"total_tokens": 12}
    assert normalize_usage({}) == {}


# --- run() ---


def test_success_events_settings_cleanup_and_long_line(tmp_path, fake_agy):
    read_record = fake_agy("success")
    events = []
    req = make_request(tmp_path, events, options=AgyOptions(effort="low"))
    result = run(req)

    assert result.status == "success"
    assert result.terminal_reason == "completed"
    assert read_record()["mailbox_disable"] == "1"
    assert result.session_id == "conv-123"
    assert result.model == "gemini-4-hydrogen-low"
    assert result.num_turns == 2
    assert result.cost_usd is None
    assert result.text.startswith("final ") and len(result.text) > 200000
    assert result.usage == {
        "input_tokens": 300,
        "output_tokens": 50,
        "thinking_tokens": 0,
        "cache_read_tokens": 10,
        "total_tokens": 360,
    }
    assert result.extra["steps"] == 3
    assert result.extra["tool_errors"] == [
        "write_file: Permission denied for write_file(todo.json)"
    ]
    assert [(e.kind, e.text) for e in events][:-1] == [
        ("tool", "read_file"),
        ("tool", "write_file: Permission denied for write_file(todo.json)"),
        ("text", "hello world"),
    ]
    assert events[-1].kind == "result"

    rec = read_record()
    assert rec["stdin"] == [{"event": "user", "message": {"content": "hello\n--not-a-flag"}}]
    assert "--effort" in rec["argv"] and "low" in rec["argv"]
    assert rec["settings"]["agentMode"] == "accept-edits"
    assert "read_file(todo.json)" in rec["settings"]["permissions"]["deny"]
    assert "write_file(todo.json)" in rec["settings"]["permissions"]["deny"]
    # 一時 settings JSON は終了後に削除されている
    assert not Path(rec["settings_path"]).exists()


def test_read_only_settings_passed_to_process(tmp_path, fake_agy):
    read_record = fake_agy("one_step_ok")
    result = run(make_request(tmp_path, access="read-only", limits=AgyLimits(1, 1000)))
    assert result.status == "success"
    assert result.text == "pong\n"
    rec = read_record()
    assert rec["settings"]["agentMode"] == ""
    assert "write_file(*)" in rec["settings"]["permissions"]["deny"]


def test_limit_exceeded_max_steps(tmp_path, fake_agy):
    fake_agy("many_steps")
    t0 = time.monotonic()
    result = run(make_request(tmp_path, limits=AgyLimits(max_steps=2, max_total_tokens=10000)))
    assert time.monotonic() - t0 < 4.5  # sleep(5) を待たずに子プロセスを止めた
    assert result.status == "limit_exceeded"
    assert result.terminal_reason == "max_steps"
    assert result.extra["steps"] == 2


def test_limit_exceeded_max_total_tokens_from_step(tmp_path, fake_agy):
    fake_agy("many_tokens_step")
    t0 = time.monotonic()
    result = run(make_request(tmp_path, limits=AgyLimits(max_steps=5, max_total_tokens=1000)))
    assert time.monotonic() - t0 < 4.5
    assert result.status == "limit_exceeded"
    assert result.terminal_reason == "max_total_tokens"
    assert result.usage["total_tokens"] == 1100


def test_limit_exceeded_max_total_tokens_counts_cache_read_in_steps(tmp_path, fake_agy):
    fake_agy("many_cached_tokens_step")
    t0 = time.monotonic()
    result = run(make_request(tmp_path, limits=AgyLimits(max_steps=5, max_total_tokens=1000)))
    assert time.monotonic() - t0 < 4.5
    assert result.status == "limit_exceeded"
    assert result.terminal_reason == "max_total_tokens"
    # 入力＋出力だけなら 600 で上限未満
    assert result.usage["total_tokens"] == 1000


def test_limit_exceeded_max_total_tokens_from_result(tmp_path, fake_agy):
    fake_agy("many_tokens_result")
    result = run(make_request(tmp_path, limits=AgyLimits(max_steps=5, max_total_tokens=1000)))
    assert result.status == "limit_exceeded"
    assert result.terminal_reason == "max_total_tokens"
    assert result.usage["total_tokens"] == 1100


def test_error_result_is_failed(tmp_path, fake_agy):
    fake_agy("error_result")
    result = run(make_request(tmp_path))
    assert result.status == "failed"
    assert result.terminal_reason == "error"
    assert result.extra["error"] == "invalid model selection"


def test_process_crash_drains_stderr_and_is_failed(tmp_path, fake_agy):
    fake_agy("crash")
    result = run(make_request(tmp_path))
    assert result.status == "failed"
    assert result.terminal_reason == "process_exit"
    assert result.extra["returncode"] == 2
    assert "err-line-" in result.extra["stderr"]
    assert len(result.extra["stderr"]) <= core_module.MAX_STDERR_BYTES


def test_cancel_terminates_process_cleans_settings_and_reraises(tmp_path, fake_agy, monkeypatch):
    read_record = fake_agy("hang")
    monkeypatch.setattr(core_module, "CLOSE_SECONDS", 0.5)
    monkeypatch.setattr(core_module, "TERMINATE_WAIT_SECONDS", 0.3)

    async def main():
        with anyio.move_on_after(0.5) as scope:
            await CORE.run(make_request(tmp_path))
        return scope.cancelled_caught

    t0 = time.monotonic()
    assert anyio.run(main) is True
    assert time.monotonic() - t0 < 4.0
    rec = read_record()
    assert not Path(rec["settings_path"]).exists()


def test_missing_command_raises_runtime_error_with_install_hint(tmp_path):
    with pytest.raises(RuntimeError, match="https://antigravity.google/docs/install"):
        run(make_request(tmp_path, core_config=AgyConfig(command="no-such-agy-binary-xyz")))
