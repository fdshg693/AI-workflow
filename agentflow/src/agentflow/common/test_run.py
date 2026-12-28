import dataclasses
import json
import subprocess
import threading
import time
from pathlib import PurePosixPath

import anyio
import pytest

from agentflow.common import ask
from agentflow.common.ask import AskChannel, AskLimits, RunLock, read_asks
from agentflow.common.config import WorkflowSpec, load_config
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentEvent, AgentResult, CoreCapabilities
from agentflow.common.protect import restore_changes, snapshot
from agentflow.common.registry import Registry
from agentflow.common.run import (
    INPUT_CHARS,
    OUTPUT_CHARS,
    print_event,
    print_final,
    print_results,
    run_agent,
    summarize_input,
)
from agentflow.common.run_record import RunContext
from agentflow.common.test_ask import answer_next, put

CONFIG = """
[models]
default = "m"
[models.m]
core = "fake"
id = "fake-model"
note = "テスト"
[workflows.minimal_agent.components.agent]
limits.timeout_seconds = {timeout}
limits.fake = {{ max_turns = 3 }}
"""


def setup(tmp_path, steps, timeout=5, capabilities=None):
    core = FakeCore(steps, capabilities=capabilities)
    path = tmp_path / "config.toml"
    path.write_text(CONFIG.format(timeout=timeout), encoding="utf-8")
    config = load_config(
        path,
        registry=Registry(modules={}, cores={"fake": core}),
        workflows={"minimal_agent": WorkflowSpec(frozenset({"agent"}))},
    )
    workdir = tmp_path / "work"
    workdir.mkdir()
    return (
        core,
        config.resolve_component("minimal_agent", "agent"),
        workdir,
        tmp_path / "agent.jsonl",
    )


def go(resolved, workdir, log, *, prompt="p", system_prompt=None, access="read-only", **kw):
    kw.setdefault("on_event", None)
    return anyio.run(
        lambda: run_agent(
            resolved,
            prompt=prompt,
            system_prompt=system_prompt,
            workdir=workdir,
            access=access,
            log_file=log,
            **kw,
        )
    )


def rows(log):
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def test_success_is_logged_and_events_flow(tmp_path):
    result = AgentResult(
        status="success",
        terminal_reason="end_turn",
        session_id="s1",
        model="resolved",
        num_turns=2,
        usage={"total": 10},
        extra={"k": 1},
    )
    core, resolved, workdir, log = setup(
        tmp_path,
        [
            FakeStep(
                writes={"out.txt": "hi"},
                events=[("text", "hello"), ("tool", "write")],
                result=result,
            )
        ],
    )
    events = []
    got = go(
        resolved,
        workdir,
        log,
        system_prompt="sys",
        access="workspace-write",
        on_event=events.append,
    )
    assert got.status == "success" and got.violations == ()
    assert (workdir / "out.txt").read_text() == "hi"
    assert [(e.kind, e.text) for e in events] == [("text", "hello"), ("tool", "write")]
    req = core.requests[0]
    assert (req.prompt, req.system_prompt, req.model_id, req.limits, req.access) == (
        "p",
        "sys",
        "fake-model",
        {"max_turns": 3},
        "workspace-write",
    )
    [row] = rows(log)
    assert row["outcome"] == "success" and row["terminal_reason"] == "end_turn"
    assert (
        row["core"],
        row["requested_alias"],
        row["catalog_id"],
        row["model"],
        row["session_id"],
    ) == ("fake", "m", "fake-model", "resolved", "s1")
    assert row["usage"] == {"total": 10} and row["extra"] == {"k": 1} and row["duration_ms"] >= 0


def test_prepend_system_prompt(tmp_path):
    caps = CoreCapabilities(
        can_disable_shell=True, protection="post-check", system_prompt="prepend"
    )
    core, resolved, workdir, log = setup(tmp_path, [FakeStep()], capabilities=caps)
    go(resolved, workdir, log, prompt="user", system_prompt="sys")
    req = core.requests[0]
    assert req.system_prompt is None
    assert req.prompt.startswith(
        "<system_instructions>\nsys\n</system_instructions>"
    ) and req.prompt.endswith("user")


def test_writable_paths_are_resolved_and_passed(tmp_path):
    caps = CoreCapabilities(
        can_disable_shell=True, protection="pre-deny", system_prompt="native", write_scope=True
    )
    core, resolved, workdir, log = setup(tmp_path, [FakeStep(), FakeStep()], capabilities=caps)
    go(resolved, workdir, log, writable_paths=("src/../src", workdir / "a.py"))
    root = workdir.resolve()
    assert core.requests[0].writable_paths == (root / "src", root / "a.py")
    go(resolved, workdir, log)
    assert core.requests[1].writable_paths is None


def test_writable_paths_need_a_supporting_core(tmp_path):
    core, resolved, workdir, log = setup(tmp_path, [FakeStep()])
    with pytest.raises(ValueError, match="writable_paths"):
        go(resolved, workdir, log, writable_paths=(workdir,))
    assert core.requests == []


def test_readable_paths_are_passed_only_to_a_supporting_core(tmp_path):
    caps = CoreCapabilities(
        can_disable_shell=True, protection="pre-deny", system_prompt="native", read_scope=True
    )
    core, resolved, workdir, log = setup(tmp_path, [FakeStep(), FakeStep()], capabilities=caps)
    go(resolved, workdir, log, readable_paths=(".", workdir))
    assert core.requests[0].readable_paths == (workdir.resolve(),)
    go(resolved, workdir, log)
    assert core.requests[1].readable_paths is None

    (tmp_path / "other").mkdir()
    core, resolved, workdir, log = setup(tmp_path / "other", [FakeStep()])
    with pytest.raises(ValueError, match="readable_paths"):
        go(resolved, workdir, log, readable_paths=(workdir,))
    assert core.requests == []


NARROW = CoreCapabilities(can_disable_shell=True, protection="pre-deny", system_prompt="native")


@pytest.mark.parametrize(
    ("kw", "message"),
    [({"access": "full"}, "full"), ({"answer_schema": {"type": "object"}}, "answer_schema")],
)
def test_unsupported_core_is_rejected(tmp_path, kw, message):
    """黙って狭い権限や自由文で動かさない。"""
    core, resolved, workdir, log = setup(tmp_path, [FakeStep()], capabilities=NARROW)
    with pytest.raises(ValueError, match=message):
        go(resolved, workdir, log, **kw)
    assert core.requests == [] and not log.exists()


@pytest.mark.parametrize("scope", ["writable_paths", "readable_paths"])
def test_full_access_cannot_limit_paths(tmp_path, scope):
    caps = dataclasses.replace(NARROW, full_access=True, write_scope=True, read_scope=True)
    core, resolved, workdir, log = setup(tmp_path, [FakeStep()], capabilities=caps)
    with pytest.raises(ValueError, match=scope):
        go(resolved, workdir, log, access="full", **{scope: (workdir,)})
    assert core.requests == []


def test_full_access_and_answer_are_passed(tmp_path):
    schema = {"type": "object"}
    answered = AgentResult(status="success", answer={"ok": True})
    core, resolved, workdir, log = setup(
        tmp_path, [FakeStep(result=answered), FakeStep(), FakeStep()]
    )
    got = go(
        resolved,
        workdir,
        log,
        access="full",
        answer_schema=schema,
        denied_commands=(("tool", "x"),),
    )
    req = core.requests[0]
    assert (req.access, req.answer_schema, req.denied_commands) == (
        "full",
        schema,
        (("tool", "x"),),
    )
    assert got.answer == {"ok": True} and got.answer_error is None
    missing = go(resolved, workdir, log, answer_schema=schema)
    assert missing.status == "success" and "ありません" in missing.answer_error
    assert go(resolved, workdir, log).answer_error is None


def test_timeout(tmp_path):
    core, resolved, workdir, log = setup(tmp_path, [FakeStep(delay=5)], timeout=0.05)
    got = go(resolved, workdir, log)
    assert got.status == "timeout"
    assert rows(log)[0]["outcome"] == "timeout"


def test_core_exception_is_logged_and_raised(tmp_path):
    core, resolved, workdir, log = setup(tmp_path, [FakeStep(raise_exc=RuntimeError("boom"))])
    with pytest.raises(RuntimeError, match="boom"):
        go(resolved, workdir, log)
    [row] = rows(log)
    assert row["outcome"] == "failed" and "boom" in row["error"]


def test_inner_timeout_error_is_failure(tmp_path):
    core, resolved, workdir, log = setup(tmp_path, [FakeStep(raise_exc=TimeoutError("http"))])
    with pytest.raises(TimeoutError):
        go(resolved, workdir, log)
    assert rows(log)[0]["outcome"] == "failed"


def test_outer_cancel_is_logged_as_cancelled(tmp_path):
    core, resolved, workdir, log = setup(tmp_path, [FakeStep(delay=5)])

    async def main():
        with anyio.move_on_after(0.05):
            await run_agent(
                resolved,
                prompt="p",
                system_prompt=None,
                workdir=workdir,
                access="read-only",
                on_event=None,
                log_file=log,
            )

    anyio.run(main)
    [row] = rows(log)
    assert row["outcome"] == "cancelled" and row["error"] is None


def test_protected_file_is_restored(tmp_path):
    steps = [FakeStep(writes={"todo.json": "tampered", "new.json": "x"})]
    core, resolved, workdir, log = setup(tmp_path, steps)
    (workdir / "todo.json").write_text("original", encoding="utf-8")
    protected = (workdir / "todo.json", workdir / "new.json")
    got = go(resolved, workdir, log, access="workspace-write", protected_paths=protected)
    assert (workdir / "todo.json").read_text() == "original"
    assert not (workdir / "new.json").exists()  # 実行前に無かったものは消す
    assert got.status == "success"
    assert sorted(got.violations) == sorted(str(p.resolve()) for p in protected)
    assert len(rows(log)[0]["violations"]) == 2


def test_protected_file_restored_even_when_core_raises(tmp_path):
    steps = [FakeStep(writes={"todo.json": "tampered"}, raise_exc=RuntimeError("x"))]
    core, resolved, workdir, log = setup(tmp_path, steps)
    (workdir / "todo.json").write_text("original", encoding="utf-8")
    with pytest.raises(RuntimeError):
        go(
            resolved,
            workdir,
            log,
            access="workspace-write",
            protected_paths=(workdir / "todo.json",),
        )
    assert (workdir / "todo.json").read_text() == "original"
    assert rows(log)[0]["violations"] == [str((workdir / "todo.json").resolve())]


def test_snapshot_unchanged(tmp_path):
    f = tmp_path / "a"
    f.write_bytes(b"1")
    assert restore_changes(snapshot([f, tmp_path / "missing"])) == []


def test_snapshot_rejects_directory(tmp_path):
    with pytest.raises(IsADirectoryError):
        snapshot([tmp_path])


def test_fake_core_runs_out_of_steps(tmp_path):
    core, resolved, workdir, log = setup(tmp_path, [])
    with pytest.raises(AssertionError, match="台本"):
        go(resolved, workdir, log)


def test_invalid_status():
    with pytest.raises(ValueError):
        AgentResult(status="done")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("run_context", "expected"),
    [(None, (None, None)), (RunContext("rid", 3), ("rid", 3))],
)
def test_run_context_is_logged(tmp_path, run_context, expected):
    _, resolved, workdir, log = setup(tmp_path, [FakeStep()])
    go(resolved, workdir, log, run_context=run_context)
    (row,) = rows(log)
    assert (row["run_id"], row["iteration"]) == expected
    assert row["workdir"] == str(workdir.resolve())


def test_timeout_preserves_latest_session_and_hides_internal_events(tmp_path):
    def notify(request):
        request.emit("session", "", session_id="first", copilot_home="/custom/home")
        request.emit("session", "", session_id="second")
        request.emit("text", "progress")

    _, resolved, workdir, log = setup(tmp_path, [FakeStep(action=notify, delay=5)], timeout=0.05)
    events = []
    got = go(resolved, workdir, log, on_event=events.append)
    assert got.status == "timeout" and got.session_id == "second"
    assert got.extra == {"copilot_home": "/custom/home"}
    assert rows(log)[0]["session_id"] == "second"
    assert [(e.kind, e.text) for e in events] == [("text", "progress")]


# --- ツールの入力の要約 ---
@pytest.mark.parametrize("value", [None, "", {}, [], " \n "])
def test_empty_input_has_no_summary(value):
    assert summarize_input(value) is None


def test_short_input_is_kept_on_one_line():
    assert summarize_input({"file_path": "a.py", "limit": 3}) == '{"file_path": "a.py", "limit": 3}'
    assert summarize_input("cat a\n  b") == "cat a b"
    assert summarize_input(["日本語.md"]) == '["日本語.md"]'
    assert summarize_input({"path": PurePosixPath("a")}) == '{"path": "a"}'


@pytest.mark.parametrize(
    "value",
    [
        {"content": "x\n" * 5000, "file_path": "/work/src/target.py"},
        {"old_string": "a" * 500, "new_string": "b" * 500, "file_path": "/w" * 60 + "/target.py"},
        {"edits": [{"old": "a" * 500, "new": "b"}] * 9, "path": "src/target.py"},
        ["/w" * 60 + "/target.py", "b" * 300],
        "cat " + "/w" * 200 + "/target.py",
    ],
)
def test_long_input_keeps_the_target(value):
    summary = summarize_input(value)
    assert len(summary) <= INPUT_CHARS and "\n" not in summary
    assert "target.py" in summary


def test_input_with_many_items_is_cut_to_the_limit():
    summary = summarize_input({f"key{i}": "v" * 50 for i in range(50)})
    assert len(summary) == INPUT_CHARS and summary.endswith("…")


def test_tool_input_is_summarized_before_it_leaves_run_agent(tmp_path):
    def act(request):
        request.emit("tool", "Write", input={"content": "x" * 5000, "file_path": "a.py"}, id=1)
        request.emit("tool", "Ls", input={})
        request.emit("tool", "Ls: failed")

    _, resolved, workdir, log = setup(tmp_path, [FakeStep(action=act)])
    events = []
    go(resolved, workdir, log, on_event=events.append)
    write, *rest = events
    assert len(write.data["input"]) <= INPUT_CHARS and "a.py" in write.data["input"]
    assert write.data["id"] == 1
    assert rest == [AgentEvent("tool", "Ls"), AgentEvent("tool", "Ls: failed")]


def test_tool_result_is_shortened_before_it_leaves_run_agent(tmp_path):
    def act(request):
        request.emit("tool_result", "Read", output="first\n" + "x\n" * 5000 + "last", is_error=True)
        request.emit("tool_result", "Grep", output="a\n  b", is_error=False)
        request.emit("tool_result", "Ls", output="", is_error=False)

    _, resolved, workdir, log = setup(tmp_path, [FakeStep(action=act)])
    events = []
    go(resolved, workdir, log, on_event=events.append)
    long, *rest = events
    output = long.data["output"]
    assert len(output) == OUTPUT_CHARS and "\n" not in output and "…" in output
    assert output.startswith("first") and output.endswith("last")
    assert long.data["is_error"] is True
    assert rest == [
        AgentEvent("tool_result", "Grep", {"output": "a b", "is_error": False}),
        AgentEvent("tool_result", "Ls", {"output": "", "is_error": False}),
    ]


@pytest.mark.parametrize("status", ["success", "failed", "limit_exceeded"])
def test_final_event_carries_the_last_answer(tmp_path, status):
    step = FakeStep(events=[("text", "途中")], result=AgentResult(status=status, text="答え"))
    _, resolved, workdir, log = setup(tmp_path, [step])
    events = []
    go(resolved, workdir, log, on_event=events.append)
    assert events == [AgentEvent("text", "途中"), AgentEvent("final", "答え")]


def test_no_final_event_without_an_answer(tmp_path):
    steps = [FakeStep(), FakeStep(raise_exc=RuntimeError("boom"))]
    _, resolved, workdir, log = setup(tmp_path, steps)
    events = []
    go(resolved, workdir, log, on_event=events.append)
    with pytest.raises(RuntimeError):
        go(resolved, workdir, log, on_event=events.append)
    assert events == []


def test_print_event(capsys):
    print_event(AgentEvent("final", "text と同じ文なので出さない"))
    print_event(AgentEvent("text", "hi"))
    print_event(AgentEvent("tool", "Read", {"input": '{"path": "a"}'}))
    print_event(AgentEvent("tool", "Read"))
    print_event(AgentEvent("tool_result", "Read", {"output": "中身", "is_error": False}))
    print_event(AgentEvent("result", "done", {"status": "success"}))
    assert capsys.readouterr().out.splitlines() == [
        "  agent: hi",
        '  [tool] Read {"path": "a"}',
        "  [tool] Read",
        "  result: done",
    ]


def test_print_results_adds_the_results_to_print_event(capsys):
    print_results(AgentEvent("final", "text と同じ文なので出さない"))
    print_results(AgentEvent("text", "hi"))
    print_results(AgentEvent("tool", "Read", {"input": "a.py"}))
    print_results(AgentEvent("tool_result", "Read", {"output": "中身", "is_error": False}))
    print_results(AgentEvent("tool_result", "Read", {"output": "無い", "is_error": True}))
    print_results(AgentEvent("tool_result", "Write", {"output": "", "is_error": False}))
    print_results(AgentEvent("result", "done", {"status": "success"}))
    assert capsys.readouterr().out.splitlines() == [
        "  agent: hi",
        "  [tool] Read a.py",
        "  [tool_result] Read: 中身",
        "  [tool_result] Read（失敗）: 無い",
        "  [tool_result] Write: （空）",
        "  result: done",
    ]


# --- 作業先の .agentflow/（common/paths.py） ---
def test_print_final_shows_only_the_answer(capsys):
    print_final(AgentEvent("text", "途中の発話"))
    print_final(AgentEvent("tool", "Read", {"input": "a.py"}))
    print_final(AgentEvent("tool_result", "Read", {"output": "中身", "is_error": True}))
    print_final(AgentEvent("result", "done", {"status": "success"}))
    print_final(AgentEvent("final", "答え\n2 行目"))
    assert capsys.readouterr() == ("答え\n2 行目\n", "")


def test_print_final_shows_the_cause_of_a_failure_on_stderr(capsys):
    print_final(AgentEvent("result", "認証エラー", {"status": "failed"}))
    assert capsys.readouterr() == ("", "  result: 認証エラー\n")


def test_log_dir_is_passed_to_the_core(tmp_path):
    seen = []
    core, resolved, workdir, log = setup(tmp_path, [FakeStep(action=seen.append)])
    go(resolved, workdir, log)
    assert seen[0].log_dir == log.parent


def test_state_files_are_protected_when_the_workdir_is_in_the_project(tmp_path, monkeypatch):
    seen = []
    core, resolved, workdir, log = setup(
        tmp_path, [FakeStep(writes={"../.agentflow/.env": "KEY=stolen\n"}, action=seen.append)]
    )
    monkeypatch.chdir(tmp_path)  # Git の外なので project_root は cwd（workdir の親）
    result = go(resolved, workdir, log, protected_paths=(workdir / "todo.json",))
    state = tmp_path.resolve() / ".agentflow"
    assert seen[0].protected_paths == (
        (workdir / "todo.json").resolve(),
        state / "config.toml",
        state / ".env",
        state / ".gitignore",
    )
    assert not (state / ".env").exists()  # 事後検査で消える
    assert result.violations == (str(state / ".env"),)


def test_default_log_dir_is_the_self_ignoring_state_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTFLOW_LOG_DIR", raising=False)
    core, resolved, workdir, _ = setup(tmp_path, [FakeStep()])
    go(resolved, workdir, None)
    state = tmp_path.resolve() / ".agentflow"
    assert (state / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert len(rows(state / "logs" / "agent.jsonl")) == 1


# --- 起動者への質問（ask） ---

QUESTION = {"question": "色は", "options": [{"label": "赤"}, {"label": "青"}], "fallback": "赤"}


@pytest.fixture
def channel(tmp_path):
    lock = RunLock(tmp_path / "asks")
    yield AskChannel(tmp_path / "asks", hint="answer {number}")
    lock.release()


def later(seconds, work):
    timer = threading.Timer(seconds, work)
    timer.daemon = True
    timer.start()


def outcomes(channel):
    return [e.answer and e.answer.outcome for e in read_asks(channel.asks_dir)]


def test_waiting_for_an_answer_does_not_count_as_timeout(tmp_path, channel):
    step = FakeStep(asks=[QUESTION], writes={"a.txt": "x"})
    core, resolved, workdir, log = setup(tmp_path, [step], timeout=0.6)
    later(1.5, lambda: answer_next(channel.asks_dir, selected=[2]))
    events = []
    result = go(resolved, workdir, log, ask=channel, on_event=events.append)
    assert result.status == "success" and core.replies == ["選択: 青"]
    assert [(e.kind, e.text) for e in events] == [("question", "色は"), ("answer", "青")]
    assert events[0].data["hint"] == "answer 1"


def test_timeout_resumes_after_the_answer(tmp_path, channel):
    """待った分だけ延ばす。重なった質問でも二重には延ばさず、答えの後は残りの時間で切れる。"""
    _, resolved, workdir, log = setup(tmp_path, [FakeStep(delay=30)], timeout=1)

    def ask_twice(request):
        for _ in range(2):
            put(channel.asks_dir, call_id=request.ask.args[4].split("=")[1])

    resolved.core.steps[0].action = ask_twice
    later(1.5, lambda: answer_next(channel.asks_dir, 2, selected=[1]))
    started = time.monotonic()
    assert go(resolved, workdir, log, ask=channel).status == "timeout"
    assert 2.2 < time.monotonic() - started < 4
    assert outcomes(channel) == ["answered", "answered"]


def test_dead_server_does_not_stop_the_clock_forever(tmp_path, channel, monkeypatch):
    """サーバーが時間切れを書かずに消えても、run_agent が代わりに書いて時計を動かし直す。"""
    monkeypatch.setattr(ask, "GRACE_SECONDS", 0.2)
    channel = dataclasses.replace(channel, limits=AskLimits(timeout_minutes=0.01))
    step = FakeStep(delay=30)
    _, resolved, workdir, log = setup(tmp_path, [step], timeout=1)

    def ask_and_kill_server(request):
        pipe = subprocess.PIPE
        with subprocess.Popen(
            [request.ask.command, *request.ask.args], stdin=pipe, stdout=pipe
        ) as server:
            params = {"name": "ask", "arguments": QUESTION}
            message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
            server.stdin.write(json.dumps(message).encode() + b"\n")
            server.stdin.flush()
            while not read_asks(channel.asks_dir):
                time.sleep(0.02)
            server.kill()

    step.action = ask_and_kill_server
    assert go(resolved, workdir, log, ask=channel).status == "timeout"
    assert outcomes(channel) == ["timeout"]


def test_open_questions_are_cancelled_when_the_call_ends(tmp_path, channel):
    def leave_question(request):
        put(channel.asks_dir, call_id=request.ask.args[4].split("=")[1])

    _, resolved, workdir, log = setup(tmp_path, [FakeStep(action=leave_question)])
    events = []
    assert go(resolved, workdir, log, ask=channel, on_event=events.append).status == "success"
    assert outcomes(channel) == ["cancelled"]
    assert [e.kind for e in events] == ["question", "answer"]


def test_outer_cancel_while_waiting(tmp_path, channel):
    _, resolved, workdir, log = setup(tmp_path, [FakeStep(asks=[QUESTION])])

    async def main():
        with anyio.move_on_after(0.8) as scope:
            await run_agent(
                resolved,
                prompt="p",
                system_prompt=None,
                workdir=workdir,
                access="read-only",
                log_file=log,
                on_event=None,
                ask=channel,
            )
        return scope.cancelled_caught

    assert anyio.run(main)
    assert outcomes(channel) == ["cancelled"] and rows(log)[0]["outcome"] == "cancelled"


@pytest.mark.parametrize("error", [RuntimeError("boom"), TimeoutError("http"), KeyboardInterrupt()])
def test_core_errors_are_not_wrapped_in_a_group(tmp_path, channel, error):
    _, resolved, workdir, log = setup(tmp_path, [FakeStep(raise_exc=error)])
    with pytest.raises(type(error)) as caught:
        go(resolved, workdir, log, ask=channel)
    assert caught.value is error
    [row] = rows(log)
    cancelled = isinstance(error, KeyboardInterrupt)
    assert row["error"] == (None if cancelled else f"{type(error).__name__}: {error}")


def test_listener_error_stops_the_call(tmp_path, channel):
    _, resolved, workdir, log = setup(tmp_path, [FakeStep(asks=[QUESTION])])

    def broken(event):
        if event.kind == "question":
            raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        go(resolved, workdir, log, ask=channel, on_event=broken)
    assert outcomes(channel) == ["cancelled"]


def test_core_without_ask_is_rejected(tmp_path, channel):
    caps = CoreCapabilities(can_disable_shell=True, protection="post-check", system_prompt="native")
    core, resolved, workdir, log = setup(tmp_path, [FakeStep()], capabilities=caps)
    with pytest.raises(ValueError, match="fake .*質問"):
        go(resolved, workdir, log, ask=channel)
    assert core.requests == [] and go(resolved, workdir, log).status == "success"
    assert core.requests[0].ask is None


def test_questions_are_shown_by_every_printer(capsys, channel):
    question = put(channel.asks_dir)
    asked = AgentEvent("question", question.question, {"question": question, "hint": "run this"})
    answered = AgentEvent("answer", "青", {"question": question})
    for printer in (print_event, print_results, print_final):
        printer(asked)
        printer(answered)
        out, err = capsys.readouterr()
        shown = err if printer is print_final else out
        assert "どちらにしますか" in shown and "run this" in shown and "[答え] 質問 1: 青" in shown
        assert printer is not print_final or out == ""  # 最後の応答だけを渡せるように
