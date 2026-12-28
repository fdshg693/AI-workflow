"""agy コアの単体テスト。実 agy CLI の代わりに、NDJSON を返す Python の偽プロセスを起動する。"""

from __future__ import annotations

import json
import os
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
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows では直接の子だけを止める")

FAKE_AGY = textwrap.dedent(
    r"""
    import json, os, subprocess, sys, time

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

    # 孫プロセス（フックなどに当たる）。stdout / stderr も受け継ぐ
    grandchild = None
    if os.environ.get("FAKE_AGY_GRANDCHILD"):
        grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]).pid

    stdin_lines = sys.stdin.read().splitlines()
    with open(record_path, "w", encoding="utf-8") as fp:
        json.dump(
            {
                "argv": argv,
                "cwd": os.getcwd(),
                "pid": os.getpid(),
                "grandchild": grandchild,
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

    elif scenario.startswith("pending_tool_"):
        send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "read_file"}})
        if scenario == "pending_tool_result":
            send({"event": "result", "result": {"conversation_id": "conv-123", "status": "SUCCESS", "response": "ok", "num_turns": 1}})
        elif scenario == "pending_tool_limit":
            send({"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 2, "state": "DONE", "step_type": "agent_response", "text_delta": "big", "usage": {"input_tokens": 900, "output_tokens": 200}}})
            time.sleep(5)
        elif scenario == "pending_tool_crash":
            sys.exit(2)
        elif scenario == "pending_tool_hang":
            while True:
                time.sleep(0.5)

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
        ("tool_result", "read_file"),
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


def _gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@posix_only
@pytest.mark.parametrize(
    ("scenario", "status"),
    [("one_step_ok", "success"), ("many_tokens_step", "limit_exceeded"), ("hang", None)],
)
def test_grandchild_is_stopped(tmp_path, fake_agy, monkeypatch, scenario, status):
    """正常終了・上限・キャンセルのどれでも、agy が起動した子孫を残さない。"""
    read_record = fake_agy(scenario)
    monkeypatch.setenv("FAKE_AGY_GRANDCHILD", "1")
    results: list = []

    async def main():
        with anyio.move_on_after(1.5 if status is None else 30) as scope:
            results.append(await CORE.run(make_request(tmp_path)))
        return scope.cancelled_caught

    assert anyio.run(main) is (status is None)
    assert [result.status for result in results] == ([] if status is None else [status])
    if status == "success":
        assert results[0].extra["returncode"] == 0  # 自分で終わるのを待ってから止めた
    record = read_record()
    assert _gone(record["pid"]) and _gone(record["grandchild"])


@pytest.mark.parametrize(
    ("scenario", "status", "kinds"),
    [
        ("pending_tool_result", "success", ["tool", "result"]),
        ("pending_tool_limit", "limit_exceeded", ["text", "tool", "result"]),
        ("pending_tool_crash", "failed", ["tool", "result"]),
    ],
)
def test_pending_tool_is_emitted_once_before_result(tmp_path, fake_agy, scenario, status, kinds):
    fake_agy(scenario)
    events: list = []
    assert run(make_request(tmp_path, events)).status == status
    assert [e.kind for e in events] == kinds
    assert [e.text for e in events if e.kind == "tool"] == ["read_file"]


def test_pending_tool_is_emitted_when_cancelled(tmp_path, fake_agy, monkeypatch):
    fake_agy("pending_tool_hang")
    monkeypatch.setattr(core_module, "CLOSE_SECONDS", 0.5)
    monkeypatch.setattr(core_module, "TERMINATE_WAIT_SECONDS", 0.3)
    events: list = []

    async def main():
        with anyio.move_on_after(1.5) as scope:
            await CORE.run(make_request(tmp_path, events))
        return scope.cancelled_caught

    assert anyio.run(main) is True
    assert [(e.kind, e.text) for e in events] == [("tool", "read_file")]


def test_missing_command_raises_runtime_error_with_install_hint(tmp_path):
    with pytest.raises(RuntimeError, match="https://antigravity.google/docs/install"):
        run(make_request(tmp_path, core_config=AgyConfig(command="no-such-agy-binary-xyz")))


# --- イベント 1 件ごとの処理（_process_event）と結果の組み立て（to_result） ---


def step(index, state, step_type, **fields) -> dict:
    payload = {"step_index": index, "state": state, "step_type": step_type, **fields}
    if index is None:
        del payload["step_index"]
    return {"event": "step_update", "step_update": payload}


def feed(tmp_path, msgs, *, max_steps=5, max_total_tokens=1000):
    """イベントを順に流し、各イベントの戻り値・最後の RunState・通知の並びを返す。True が出たら止める。"""
    events: list = []
    request = make_request(tmp_path, events)
    limits = AgyLimits(max_steps=max_steps, max_total_tokens=max_total_tokens)
    state = core_module.RunState()
    returns = []
    for msg in msgs:
        returns.append(core_module._process_event(msg, request, limits, state))
        if returns[-1]:
            break
    return returns, state, [(e.kind, e.text) for e in events]


def test_process_event_step_done_and_token_limit_records_text_and_step_before_stopping(tmp_path):
    returns, state, emitted = feed(
        tmp_path,
        [
            step(1, "ACTIVE", "agent_response", text_delta="big "),
            step(
                1,
                "DONE",
                "agent_response",
                text_delta="answer",
                usage={"input_tokens": 900, "output_tokens": 200},
            ),
        ],
    )
    assert returns == [False, True]
    assert state.limit_reason == "max_total_tokens"
    assert state.texts == ["big answer"]
    assert state.steps == 1
    assert state.cumulative_usage["total_tokens"] == 1100
    assert emitted == [("text", "big answer")]


def test_process_event_new_step_after_max_steps_stops_without_text_or_tool(tmp_path):
    returns, state, emitted = feed(
        tmp_path,
        [
            step(1, "DONE", "tool", tool_name="read_file"),
            step(2, "ACTIVE", "tool", tool_name="write_file", text_delta="ignored"),
        ],
        max_steps=1,
    )
    assert returns == [False, True]
    assert state.limit_reason == "max_steps"
    assert state.steps == 1
    assert state.text_buffers == {}
    assert emitted == [("tool", "read_file"), ("tool_result", "read_file")]


def test_process_event_at_max_steps_continues_counted_step_and_non_agent_step(tmp_path):
    returns, state, emitted = feed(
        tmp_path,
        [
            step(1, "ACTIVE", "agent_response", text_delta="a"),
            step(1, "DONE", "agent_response", text_delta="b"),
            step(1, "DONE", "agent_response", text_delta="c"),
            step(2, "DONE", "user_input", text_delta="d"),
        ],
        max_steps=1,
    )
    assert returns == [False, False, False, False]
    assert state.limit_reason is None
    assert state.steps == 1
    assert state.texts == ["ab", "c"]
    assert state.text_buffers == {2: ["d"]}
    assert emitted == [("text", "ab"), ("text", "c")]


def test_process_event_duplicate_done_counts_step_and_tokens_once(tmp_path):
    usage = {"input_tokens": 10, "output_tokens": 5}
    returns, state, _ = feed(
        tmp_path,
        [
            step(1, "DONE", "tool", tool_name="read_file", usage=usage),
            step(1, "DONE", "tool", tool_name="read_file", usage=usage),
        ],
    )
    assert returns == [False, False]
    assert state.steps == 1
    assert state.cumulative_usage == {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}


def test_process_event_tool_emitted_once_per_step_but_error_always(tmp_path):
    _, state, emitted = feed(
        tmp_path,
        [
            step(1, "ACTIVE", "tool", tool_name="read_file"),
            step(1, "DONE", "tool", tool_name="read_file"),
            step(2, "ACTIVE", "", tool_name="write_file"),
            step(2, "ERROR", "tool", tool_name="write_file", error={"message": "denied"}),
            step(3, "ERROR", "tool", tool_info={"error": "boom"}),
        ],
    )
    assert emitted == [
        ("tool", "read_file"),
        ("tool_result", "read_file"),
        ("tool", "write_file"),
        ("tool", "write_file: denied"),
        ("tool", "tool: boom"),
    ]
    assert state.tool_errors == ["write_file: denied", "tool: boom"]
    assert state.steps == 3


def feed_tools(tmp_path, msgs):
    """ツールの通知を (text, input) で返す。"""
    events: list = []
    request = make_request(tmp_path, events)
    state = core_module.RunState()
    for msg in msgs:
        core_module._process_event(msg, request, AgyLimits(50, 1000), state)
    return [(e.text, e.data.get("input")) for e in events if e.kind == "tool"], state


def test_tool_result_follows_the_held_call_once(tmp_path):
    info = {"parameters": {"path": "a"}, "output": "1 lines, 40 bytes"}
    done = step(1, "DONE", "tool", tool_name="read_file", tool_info=info)
    events: list = []
    request = make_request(tmp_path, events)
    state = core_module.RunState()
    for msg in [
        step(1, "ACTIVE", "tool", tool_name="read_file"),
        done,
        done,
        step(2, "DONE", "tool", tool_name="ls", tool_info={"output": {"files": 2}}),
        step(3, "DONE", "tool", tool_name="touch"),
        step(4, "ERROR", "tool", tool_name="rm", error="denied"),
        step(4, "DONE", "tool", tool_name="rm"),  # 失敗を通知したら、結果は流さない
    ]:
        core_module._process_event(msg, request, AgyLimits(50, 1000), state)
    assert [(e.kind, e.text) for e in events][:2] == [
        ("tool", "read_file"),
        ("tool_result", "read_file"),
    ]
    assert [(e.text, e.data) for e in events if e.kind == "tool_result"] == [
        ("read_file", {"output": "1 lines, 40 bytes", "is_error": False}),
        ("ls", {"output": '{"files": 2}', "is_error": False}),
        ("touch", {"output": "", "is_error": False}),
    ]


def test_tool_input_in_active_is_emitted_immediately_and_once(tmp_path):
    info = {"name": "read_file", "parameters": {"path": "a.md"}}
    active = step(1, "ACTIVE", "tool", tool_name="read_file", tool_info=info)
    done = step(1, "DONE", "tool", tool_name="read_file", tool_info={**info, "output": "x"})
    assert feed_tools(tmp_path, [active])[0] == [("read_file", {"path": "a.md"})]
    assert feed_tools(tmp_path, [active, done])[0] == [("read_file", {"path": "a.md"})]


def test_tool_input_only_in_done_is_held_until_it_arrives(tmp_path):
    active = [step(i, "ACTIVE", "tool", tool_name=f"t{i}") for i in (1, 2)]
    done = [
        step(i, "DONE", "tool", tool_name=f"t{i}", tool_info={"parameters": {"n": i}})
        for i in (2, 1)
    ]
    emitted, state = feed_tools(tmp_path, active)
    assert emitted == []
    assert state.pending_tools == {1: "t1", 2: "t2"}
    emitted, state = feed_tools(tmp_path, active + done)
    assert emitted == [("t2", {"n": 2}), ("t1", {"n": 1})]
    assert state.pending_tools == {}


@pytest.mark.parametrize("fields", [{}, {"tool_info": "bad"}, {"tool_info": {"parameters": "bad"}}])
def test_tool_without_usable_input_is_emitted_at_done(tmp_path, fields):
    msgs = [
        step(1, "ACTIVE", "tool", tool_name="ls", **fields),
        step(1, "DONE", "tool", tool_name="ls", **fields),
    ]
    assert feed_tools(tmp_path, msgs[:1])[0] == []
    assert feed_tools(tmp_path, msgs)[0] == [("ls", None)]


def test_tool_without_step_index_is_not_held(tmp_path):
    emitted, state = feed_tools(tmp_path, [step(None, "ACTIVE", "tool", tool_name="ls")])
    assert emitted == [("ls", None)]
    assert state.pending_tools == {}


@pytest.mark.parametrize("final_state", ["DONE", "ERROR"])
def test_tool_failure_follows_the_held_call(tmp_path, final_state):
    info = {"parameters": {"path": "a"}, "error": {"type": "denied", "message": "no"}}
    failure = step(1, final_state, "tool", tool_name="write_file", tool_info=info)
    msgs = [step(1, "ACTIVE", "tool", tool_name="write_file"), failure, failure]
    emitted, state = feed_tools(tmp_path, msgs)
    assert emitted == [("write_file", {"path": "a"}), ("write_file: no", None)]
    assert state.tool_errors == ["write_file: no"]


def test_process_event_init_and_conversation_id_updates(tmp_path):
    returns, state, _ = feed(
        tmp_path,
        [
            {"event": "init", "conversation_id": "c1", "init": {"model": "m1"}},
            {"event": "init", "conversation_id": "", "init": {"model": ""}},
            {"event": "step_update", "step_update": {"conversation_id": "c2"}},
            {"event": "step_update", "step_update": {"conversation_id": ""}},
            {"event": "result", "result": {"conversation_id": "c3"}},
        ],
    )
    assert returns == [False, False, False, False, True]
    assert state.conversation_id == "c3"
    assert state.model == "m1"
    assert state.limit_reason is None


def test_process_event_malformed_events_do_not_raise(tmp_path):
    returns, state, emitted = feed(
        tmp_path,
        [
            {"event": "init", "init": "not-a-dict"},
            {"event": "step_update", "step_update": "not-a-dict"},
            {"event": "step_update"},
            step(None, "ACTIVE", "agent_response", text_delta="x"),
            step(None, "DONE", "agent_response", text_delta="y"),
            {"event": "unknown"},
            {},
            {"event": "result", "result": "not-a-dict"},
        ],
    )
    assert returns == [False, False, False, False, False, False, False, True]
    assert state.texts == ["xy"]
    assert state.counted_steps == {-1}
    assert state.result_event is None
    assert emitted == [("text", "xy")]


def test_process_event_result_over_token_limit(tmp_path):
    request = make_request(tmp_path)
    limits = AgyLimits(max_steps=5, max_total_tokens=1000)

    with_usage = core_module.RunState()
    result = {"status": "SUCCESS", "usage": {"input_tokens": 900, "output_tokens": 200}}
    assert core_module._process_event(
        {"event": "result", "result": result}, request, limits, with_usage
    )
    assert with_usage.limit_reason == "max_total_tokens"
    assert with_usage.result_event == result

    from_steps = core_module.RunState(cumulative_usage={"total_tokens": 1200})
    msg = {"event": "result", "result": {"status": "SUCCESS", "usage": {}}}
    assert core_module._process_event(msg, request, limits, from_steps)
    assert from_steps.limit_reason == "max_total_tokens"

    under = core_module.RunState(cumulative_usage={"total_tokens": 1200})
    msg = {"event": "result", "result": {"status": "SUCCESS", "usage": {"input_tokens": 1}}}
    assert core_module._process_event(msg, request, limits, under)
    assert under.limit_reason is None


def test_to_result_text_falls_back_to_done_and_pending_texts_in_step_order(tmp_path):
    events: list = []
    state = core_module.RunState(
        texts=["first", "second"],
        text_buffers={5: ["late"], 3: ["mid", "dle"], 4: []},
        result_event={"status": "SUCCESS", "response": ""},
    )
    result = core_module.to_result(
        state, returncode=0, stderr_text="", request=make_request(tmp_path, events)
    )
    assert result.status == "success"
    assert result.terminal_reason == "completed"
    assert result.text == "first\nsecond\nmiddle\nlate"
    assert result.extra == {"steps": 0, "returncode": 0, "result_status": "SUCCESS"}
    assert [(e.kind, e.text, e.data) for e in events] == [
        ("result", "success steps=0 tokens=None reason=completed", {"status": "success"})
    ]


def test_to_result_without_result_event(tmp_path):
    events: list = []
    state = core_module.RunState(steps=2, tool_errors=["x: y"])
    request = make_request(tmp_path, events)

    no_result = core_module.to_result(state, returncode=0, stderr_text="warn", request=request)
    assert (no_result.status, no_result.terminal_reason) == ("failed", "no_result")
    assert no_result.extra == {
        "steps": 2,
        "returncode": 0,
        "tool_errors": ["x: y"],
        "stderr": "warn",
    }
    assert no_result.num_turns is None
    assert no_result.text == ""

    assert (
        core_module.to_result(
            state, returncode=None, stderr_text="", request=request
        ).terminal_reason
        == "no_result"
    )
    assert (
        core_module.to_result(state, returncode=3, stderr_text="", request=request).terminal_reason
        == "process_exit"
    )
    assert [e.kind for e in events] == ["result", "result", "result"]


def test_to_result_failed_result_fields(tmp_path):
    events: list = []
    state = core_module.RunState(
        conversation_id="c",
        model="m",
        result_event={
            "status": "ERROR",
            "error": "bad",
            "num_turns": True,
            "duration_seconds": 0.5,
        },
    )
    result = core_module.to_result(
        state, returncode=1, stderr_text="", request=make_request(tmp_path, events)
    )
    assert (result.status, result.terminal_reason) == ("failed", "ERROR")
    assert result.num_turns is None
    assert (result.session_id, result.model) == ("c", "m")
    assert result.extra == {
        "steps": 0,
        "returncode": 1,
        "result_status": "ERROR",
        "duration_seconds": 0.5,
        "error": "bad",
    }
    assert events[0].text == "failed steps=0 tokens=None reason=ERROR error=bad"
