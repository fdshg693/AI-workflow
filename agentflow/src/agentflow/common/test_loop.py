import json
import time
from dataclasses import fields, replace

import anyio
import pytest

from agentflow.common.ask import AskOptions, is_running, read_asks
from agentflow.common.config import WorkflowSpec, load_config
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentEvent, AgentResult
from agentflow.common.loop import (
    RETRY_NOTE,
    IterationCall,
    LoopHooks,
    LoopOptions,
    resolve_loop_options,
    run_loop,
)
from agentflow.common.registry import Registry
from agentflow.common.run import print_event
from agentflow.common.run_record import RunRecorder, read_events
from agentflow.common.test_ask import answer_next
from agentflow.common.test_git_step import git, make_repo

CONFIG = """
[models]
default = "m"
[models.m]
core = "fake"
id = "fake-model"
note = "テスト"
[workflows.test_loop]
max_iterations = 5
max_stagnant = 2
[workflows.test_loop.components.worker]
limits.timeout_seconds = 5
limits.fake.max_turns = 3
"""


@pytest.fixture
def loop_setup(tmp_path):
    core = FakeCore()
    config_path = tmp_path / "config.toml"
    config_path.write_text(CONFIG, encoding="utf-8")
    config = load_config(
        config_path,
        registry=Registry(modules={}, cores={"fake": core}),
        workflows={
            "test_loop": WorkflowSpec(
                frozenset({"worker"}), frozenset({"max_iterations", "max_stagnant"})
            )
        },
    )
    call = IterationCall(
        resolved=config.resolve_component("test_loop", "worker"),
        prompt="user",
        system_prompt="system",
        access="workspace-write",
    )
    return core, config, call


def run_test_loop(workdir, prepare, *, fix_final_verify=None, **overrides):
    """引数を LoopOptions・LoopHooks・run_loop() に振り分けて動かす。

    fix_final_verify には修正反復の IterationCall を作る関数を渡す（渡せば有効になる）。
    """
    values = {
        "prepare": prepare,
        "fix_final_verify": fix_final_verify is not None,
        "fix_call": fix_final_verify,
        "max_iterations": 5,
        "max_stagnant": 2,
        "after_run": lambda result: result,
        "made_progress": lambda _: True,
        "stagnant_message": lambda count: f"\n{count} 回連続で停滞しました。",
        "on_event": None,
        "log_file": workdir / "agent.jsonl",
    }
    values.update(overrides)
    options, hooks = (
        cls(**{f.name: values.pop(f.name) for f in fields(cls) if f.name in values})
        for cls in (LoopOptions, LoopHooks)
    )
    return anyio.run(lambda: run_loop(workdir, options, hooks, **values))


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, (5, 2)),
        ({"max_iterations": 3}, (3, 2)),
        ({"max_stagnant": 4}, (5, 4)),
        ({"max_iterations": 3, "max_stagnant": 4}, (3, 4)),
        ({"max_iterations": 0, "max_stagnant": 0}, (5, 2)),
    ],
)
def test_resolve_loop_options_limits(loop_setup, overrides, expected):
    _, config, _ = loop_setup
    options = resolve_loop_options(config, "test_loop", **overrides)
    assert (options.max_iterations, options.max_stagnant) == expected


def test_resolve_loop_options_takes_branches_from_config(loop_setup):
    _, config, _ = loop_setup
    config = replace(config, commit_branch_prefixes=("agent/",))
    options = resolve_loop_options(config, "test_loop", commit=True, verify=None)
    assert options == LoopOptions(5, 2, commit=True, commit_branch_prefixes=("agent/",))
    chosen = resolve_loop_options(config, "test_loop", commit_branch_prefixes=("x/",))
    assert chosen.commit_branch_prefixes == ("x/",)


def test_fix_final_verify_without_fix_call_is_rejected(tmp_path, loop_setup):
    """選択と関数が分かれているので、渡し忘れを黙って無視しない。"""
    core, _, call = loop_setup
    with pytest.raises(ValueError, match="fix_call"):
        anyio.run(
            lambda: run_loop(
                tmp_path,
                LoopOptions(5, 2, verify=("true",), fix_final_verify=True),
                LoopHooks(lambda _: call, unexpected_callback, unexpected_callback, str),
            )
        )
    assert core.requests == []


@pytest.mark.parametrize(
    ("chosen", "message"),
    [
        ({"max_total_cost_usd": 10.0}, "call_cost_cap_usd が必要"),
        ({"max_total_cost_usd": 4.0, "call_cost_cap_usd": 5.0}, "より小さい"),
        ({"wait": True}, "max_total_minutes が必要"),
    ],
)
def test_total_cost_that_cannot_be_kept_is_rejected(chosen, message):
    with pytest.raises(ValueError, match=message):
        LoopOptions(5, 2, **chosen)


def unexpected_callback(_):
    pytest.fail("このコールバックは呼ばれない")


@pytest.mark.parametrize("exit_code", [0, 1])
def test_prepare_can_stop_before_agent_call(tmp_path, capsys, loop_setup, exit_code):
    core, _, _ = loop_setup

    def prepare(iteration):
        assert iteration == 1
        return exit_code

    assert (
        run_test_loop(
            tmp_path, prepare, after_run=unexpected_callback, made_progress=unexpected_callback
        )
        == exit_code
    )
    assert core.requests == []
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("status", "reason"),
    [("failed", "error"), ("timeout", "timeout"), ("limit_exceeded", "max_turns")],
)
def test_agent_failure_skips_post_run(tmp_path, capsys, loop_setup, status, reason):
    core, _, call = loop_setup
    core.steps.append(FakeStep(result=AgentResult(status=status, terminal_reason=reason)))

    assert (
        run_test_loop(
            tmp_path,
            lambda _: call,
            after_run=unexpected_callback,
            made_progress=unexpected_callback,
        )
        == 1
    )
    assert len(core.requests) == 1
    assert capsys.readouterr().out == (
        f"\nエージェントが異常終了しました（status={status} reason={reason}）。中断します。\n"
    )


@pytest.mark.parametrize(
    ("progress", "expected_preparations", "exit_code", "output"),
    [
        ([False, False], [1, 2], 1, "\n2 回連続で停滞しました。\n"),
        ([False, True, False], [1, 2, 3, 4], 0, ""),
    ],
)
def test_stagnation_counts_consecutive_iterations(
    tmp_path, capsys, loop_setup, progress, expected_preparations, exit_code, output
):
    core, _, call = loop_setup
    core.steps.extend(
        FakeStep(result=AgentResult(status="success", text="advanced" if advanced else "unchanged"))
        for advanced in progress
    )
    preparations = []

    def prepare(iteration):
        preparations.append(iteration)
        return call if iteration <= len(progress) else 0

    assert (
        run_test_loop(
            tmp_path,
            prepare,
            after_run=lambda result: result.text,
            made_progress=lambda outcome: outcome == "advanced",
        )
        == exit_code
    )
    assert preparations == expected_preparations
    assert len(core.requests) == len(progress)
    assert capsys.readouterr().out == output


def test_last_iteration_runs_post_processing_without_another_preparation(
    tmp_path, capsys, loop_setup
):
    core, _, call = loop_setup
    core.steps.append(FakeStep())
    complete = False

    def prepare(iteration):
        assert iteration == 1
        return 0 if complete else call

    def after_run(_):
        nonlocal complete
        complete = True

    assert run_test_loop(tmp_path, prepare, max_iterations=1, after_run=after_run) == 1
    assert complete
    assert len(core.requests) == 1
    assert capsys.readouterr().out == "\nイテレーション上限（1 回）に達しました。中断します。\n"


def test_forwards_call_options_and_protection_violations(tmp_path, loop_setup):
    core, _, call = loop_setup
    protected = tmp_path / "protected.txt"
    protected.write_text("original", encoding="utf-8")
    call = replace(call, protected_paths=(protected,))
    core.steps.append(FakeStep(writes={protected.name: "tampered"}, events=[("text", "working")]))
    events = []
    results = []

    assert (
        run_test_loop(
            tmp_path,
            lambda iteration: call if iteration == 1 else 0,
            after_run=results.append,
            on_event=events.append,
        )
        == 0
    )
    [request] = core.requests
    assert request.prompt == call.prompt
    assert request.system_prompt == call.system_prompt
    assert request.workdir == tmp_path.resolve()
    assert request.access == call.access
    assert request.alias == call.resolved.alias
    assert request.protected_paths == (protected.resolve(),)
    assert events == [AgentEvent("text", "working")]
    assert protected.read_text(encoding="utf-8") == "original"
    [result] = results
    assert result.violations == (str(protected.resolve()),)
    record = json.loads((tmp_path / "agent.jsonl").read_text(encoding="utf-8"))
    assert record["violations"] == list(result.violations)


# --- recorder（実行記録） ---


def make_recorder(tmp_path):
    return RunRecorder(
        "test_loop",
        goal="goal",
        workdir=tmp_path,
        state_files=("state.txt",),
        log_file=tmp_path / "agent.jsonl",
    )


def read_meta(recorder):
    return json.loads((recorder.run_dir / "meta.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("steps", "prepared", "exit_code", "stop_reason"),
    [
        ([], 0, 0, "all_done"),
        ([], 1, 1, "prepare_stopped"),
        ([FakeStep(result=AgentResult(status="failed"))], None, 1, "agent_failed"),
        ([FakeStep(), FakeStep()], None, 1, "stagnant"),
    ],
)
def test_recorder_stop_reasons(tmp_path, loop_setup, steps, prepared, exit_code, stop_reason):
    core, _, call = loop_setup
    core.steps.extend(steps)
    recorder = make_recorder(tmp_path)

    code = run_test_loop(
        tmp_path,
        lambda _: call if prepared is None else prepared,
        made_progress=lambda _: False,
        recorder=recorder,
    )

    assert code == exit_code
    meta = read_meta(recorder)
    assert (meta["exit_code"], meta["stop_reason"]) == (exit_code, stop_reason)


@pytest.mark.parametrize(("prepared", "reason"), [(0, "all_done"), (1, "prepare_stopped")])
def test_recorder_writes_stop_when_prepare_stops(tmp_path, loop_setup, prepared, reason):
    recorder = make_recorder(tmp_path)

    assert run_test_loop(tmp_path, lambda _: prepared, recorder=recorder) == prepared
    stop = json.loads((recorder.iteration_dir(1) / "stop.json").read_text(encoding="utf-8"))
    assert stop == {"reason": reason}


def test_finished_on_last_iteration_ends_all_done(tmp_path, loop_setup, capsys):
    """上限の回に全完了したら max_iterations ではなく all_done（exit 0）。次の反復は作らない。"""
    core, _, call = loop_setup
    core.steps.append(FakeStep())
    recorder = make_recorder(tmp_path)
    order = []

    def finished():
        order.append("finished")
        return True

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        max_iterations=1,
        after_run=lambda _: order.append("after_run"),
        made_progress=unexpected_callback,
        finished=finished,
        recorder=recorder,
    )

    assert code == 0
    assert order == ["after_run", "finished"]
    assert read_meta(recorder)["stop_reason"] == "all_done"
    assert not (recorder.iteration_dir(1) / "stop.json").exists()
    assert not recorder.iteration_dir(2).exists()
    assert "イテレーション上限" not in capsys.readouterr().out


def test_finished_is_checked_before_stagnation(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps.append(FakeStep())

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        max_stagnant=1,
        made_progress=lambda _: False,
        finished=lambda: True,
    )

    assert code == 0


def test_finished_is_not_checked_after_agent_failure(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps.append(FakeStep(result=AgentResult(status="failed")))

    code = run_test_loop(tmp_path, lambda _: call, finished=lambda: pytest.fail("呼ばれない"))

    assert code == 1


def test_recorder_max_iterations(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps.append(FakeStep())
    recorder = make_recorder(tmp_path)

    assert run_test_loop(tmp_path, lambda _: call, max_iterations=1, recorder=recorder) == 1
    assert read_meta(recorder)["stop_reason"] == "max_iterations"


def test_recorder_records_iteration(tmp_path, loop_setup):
    core, _, call = loop_setup
    (tmp_path / "state.txt").write_text("before", encoding="utf-8")
    core.steps.append(
        FakeStep(
            writes={"state.txt": "agent"},
            events=[("text", "working")],
            result=AgentResult(status="success", session_id="s1", cost_usd=0.5),
        )
    )
    recorder = make_recorder(tmp_path)

    def after_run(_):
        (tmp_path / "state.txt").write_text("after", encoding="utf-8")

    code = run_test_loop(
        tmp_path,
        lambda iteration: call if iteration == 1 else 0,
        after_run=after_run,
        recorder=recorder,
    )

    assert code == 0
    directory = recorder.run_dir / "iterations" / "01"
    for name in ("before", "agent", "after"):
        assert (directory / name / "state.txt").read_text(encoding="utf-8") == name
    assert (directory / "prompt.md").read_text(encoding="utf-8") == "user"
    assert (directory / "system_prompt.md").read_text(encoding="utf-8") == "system"
    assert json.loads((directory / "result.json").read_text(encoding="utf-8"))["session_id"] == "s1"
    assert (recorder.run_dir / "iterations" / "02" / "before").is_dir()  # prepare が 0 を返した回
    event = json.loads((recorder.run_dir / "events.jsonl").read_text(encoding="utf-8"))
    assert (event["iteration"], event["kind"], event["text"]) == (1, "text", "working")
    row = json.loads((tmp_path / "agent.jsonl").read_text(encoding="utf-8"))
    assert (row["run_id"], row["iteration"]) == (recorder.run_id, 1)
    meta = read_meta(recorder)
    assert meta["totals"]["iterations"] == 1 and meta["totals"]["cost_usd"] == 0.5
    assert meta["components"] == {"worker": {"alias": "m", "core": "fake"}}


def test_recorder_failed_iteration_skips_after_run_but_snapshots(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps.append(FakeStep(result=AgentResult(status="failed")))
    recorder = make_recorder(tmp_path)

    run_test_loop(tmp_path, lambda _: call, after_run=unexpected_callback, recorder=recorder)

    assert (recorder.run_dir / "iterations" / "01" / "after").is_dir()


@pytest.mark.parametrize(
    ("exc", "stop_reason", "error"),
    [
        (KeyboardInterrupt(), "cancelled", None),
        (RuntimeError("boom"), "error", "RuntimeError: boom"),
    ],
)
def test_recorder_finishes_on_exception(tmp_path, loop_setup, exc, stop_reason, error):
    core, _, call = loop_setup
    core.steps.append(FakeStep(raise_exc=exc))
    recorder = make_recorder(tmp_path)

    with pytest.raises(type(exc)):
        run_test_loop(tmp_path, lambda _: call, recorder=recorder)

    meta = read_meta(recorder)
    assert (meta["exit_code"], meta["stop_reason"], meta["error"]) == (None, stop_reason, error)
    directory = recorder.run_dir / "iterations" / "01"
    assert (directory / "prompt.md").exists() and not (directory / "result.json").exists()


# --- commit（--commit） ---


def make_commit_setup(tmp_path):
    """workdir を一時リポジトリ（dogfood/ ブランチ）にし、記録はその外に置く。"""
    workdir = make_repo(tmp_path / "repo")
    recorder = RunRecorder(
        "test_loop",
        goal="goal",
        workdir=workdir,
        state_files=("state.json",),
        log_file=tmp_path / "logs" / "agent.jsonl",
    )
    return workdir, recorder


def run_commit_loop(workdir, recorder, prepare, **overrides):
    return run_test_loop(
        workdir,
        prepare,
        log_file=recorder.run_dir.parent.parent / "agent.jsonl",
        recorder=recorder,
        commit=True,
        **overrides,
    )


def test_commit_each_iteration_with_trailers(tmp_path, loop_setup, capsys):
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    core.steps.extend(
        [
            FakeStep(writes={"a.txt": "a\n", "state.json": "1"}),
            FakeStep(writes={"state.json": "2"}),  # state だけ = 差分なし
        ]
    )

    code = run_commit_loop(
        workdir, recorder, lambda i: call if i <= 2 else 0, commit_titles=lambda *_: ["write a"]
    )

    assert code == 0
    log = git(workdir, "log", "--format=%s%n%b%x00", f"--grep=Run-Id: {recorder.run_id}")
    (entry,) = [e.strip() for e in log.split("\0") if e.strip()]
    assert entry.splitlines()[0] == "dogfood(test_loop): iter 1 write a"
    assert f"Run-Id: {recorder.run_id}" in entry
    for trailer in ("Iteration: 1", "Component: worker", "Model: m", "Outcome: success"):
        assert trailer in entry
    first = json.loads((recorder.iteration_dir(1) / "commit.json").read_text(encoding="utf-8"))
    assert first["hash"] == git(workdir, "rev-parse", "HEAD")
    assert first["insertions"] == 1
    assert json.loads((recorder.iteration_dir(2) / "commit.json").read_text("utf-8")) is None
    assert git(workdir, "status", "--porcelain") == "?? state.json"
    out = capsys.readouterr().out
    assert "コミット: 差分なし" in out


def test_commit_titles_get_snapshots_and_go_into_subject_and_body(tmp_path, loop_setup):
    """コアは state の中身を読まず、写しの before/ と after/ を渡して返った名前を載せる。"""
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    (workdir / "state.json").write_text("old", encoding="utf-8")
    core.steps.append(FakeStep(writes={"a.txt": "a\n", "state.json": "new"}))
    seen = []

    def commit_titles(before, after):
        seen.append([(d / "state.json").read_text(encoding="utf-8") for d in (before, after)])
        return ["設計する", "実装する", "テストを書く"]

    code = run_commit_loop(
        workdir, recorder, lambda i: call if i == 1 else 0, commit_titles=commit_titles
    )

    assert code == 0
    assert seen == [["old", "new"]]
    assert (
        git(workdir, "log", "-1", "--format=%s") == "dogfood(test_loop): iter 1 設計する ほか 2 件"
    )
    body = git(workdir, "log", "-1", "--format=%b")
    assert body.startswith("完了タスク:\n- 設計する\n- 実装する\n- テストを書く")
    assert f"Run-Id: {recorder.run_id}" in body


def test_finished_runs_after_commit(tmp_path, loop_setup):
    """完了の回の差分もコミットしてから all_done で終える。"""
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    core.steps.append(FakeStep(writes={"a.txt": "a\n"}))

    assert run_commit_loop(workdir, recorder, lambda _: call, finished=lambda: True) == 0

    commit = json.loads((recorder.iteration_dir(1) / "commit.json").read_text(encoding="utf-8"))
    assert commit["hash"] == git(workdir, "rev-parse", "HEAD")
    assert read_meta(recorder)["stop_reason"] == "all_done"


def test_commit_failed_iteration_before_stopping(tmp_path, loop_setup):
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    core.steps.append(FakeStep(writes={"half.txt": "x"}, result=AgentResult(status="failed")))

    assert run_commit_loop(workdir, recorder, lambda _: call) == 1

    assert git(workdir, "log", "-1", "--format=%s") == "dogfood(test_loop): iter 1 failed"
    assert read_meta(recorder)["stop_reason"] == "agent_failed"


def test_commit_refused_on_other_branch_without_record(tmp_path, loop_setup, capsys):
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    git(workdir, "switch", "-q", "main")

    assert run_commit_loop(workdir, recorder, lambda _: call) == 1

    assert core.requests == []
    assert not recorder.run_dir.exists()
    assert "--commit で起動できません" in capsys.readouterr().out


def test_commit_failure_stops_run(tmp_path, loop_setup):
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    git(workdir, "config", "commit.gpgsign", "true")
    git(workdir, "config", "gpg.program", "false")
    core.steps.extend([FakeStep(writes={"a.txt": "a"}), FakeStep()])

    assert run_commit_loop(workdir, recorder, lambda _: call) == 1

    assert len(core.requests) == 1
    assert read_meta(recorder)["stop_reason"] == "commit_failed"


def test_commit_requires_recorder(tmp_path, loop_setup):
    _, _, call = loop_setup
    with pytest.raises(ValueError, match="recorder"):
        run_test_loop(tmp_path, lambda _: call, commit=True)


# --- verify（--verify） ---


def _py(code):
    import shlex
    import sys

    return shlex.join([sys.executable, "-c", code])


FAIL_UNLESS_FIXED = _py(
    "import os, sys; ok = os.path.exists('fixed.txt'); print('ok' if ok else 'boom'); sys.exit(0 if ok else 1)"
)


def test_verify_failure_is_injected_into_next_prompt_only(tmp_path, loop_setup, capsys):
    core, _, call = loop_setup
    workdir = tmp_path / "work"
    workdir.mkdir()
    recorder = RunRecorder(
        "test_loop",
        goal="goal",
        workdir=workdir,
        state_files=(),
        log_file=tmp_path / "logs" / "a.jsonl",
    )
    core.steps.extend([FakeStep(), FakeStep(writes={"fixed.txt": "y"}), FakeStep()])

    code = run_test_loop(
        workdir,
        lambda i: call if i <= 3 else 0,
        recorder=recorder,
        verify=(FAIL_UNLESS_FIXED,),
    )

    assert code == 0
    prompts = [r.prompt for r in core.requests]
    assert "前回の検証結果（失敗）" not in prompts[0]
    assert "前回の検証結果（失敗）" in prompts[1] and "boom" in prompts[1]
    assert "前回の検証結果（失敗）" not in prompts[2]  # 直ったら持ち越さない
    saved = (recorder.iteration_dir(2) / "prompt.md").read_text(encoding="utf-8")
    assert "前回の検証結果（失敗）" in saved
    first = json.loads((recorder.iteration_dir(1) / "verify.json").read_text(encoding="utf-8"))
    assert first["ok"] is False and first["tail"] == "boom"
    assert "boom" in (recorder.iteration_dir(1) / "verify.log").read_text(encoding="utf-8")
    second = json.loads((recorder.iteration_dir(2) / "verify.json").read_text(encoding="utf-8"))
    assert second["ok"] is True
    out = capsys.readouterr().out
    assert "検証: fail" in out and "検証: pass" in out


def test_verify_does_not_affect_progress_or_stop(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps.extend([FakeStep() for _ in range(3)])

    code = run_test_loop(tmp_path, lambda i: call if i <= 3 else 0, verify=(FAIL_UNLESS_FIXED,))

    assert code == 0
    assert len(core.requests) == 3


def test_verify_runs_on_failed_iteration_and_goes_into_trailer(tmp_path, loop_setup):
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    core.steps.append(FakeStep(writes={"half.txt": "x"}, result=AgentResult(status="failed")))

    assert run_commit_loop(workdir, recorder, lambda _: call, verify=(FAIL_UNLESS_FIXED,)) == 1

    body = git(workdir, "log", "-1", "--format=%b")
    assert "Verify: fail (1/1: 終了コード 1)" in body
    assert (recorder.iteration_dir(1) / "verify.json").is_file()


def test_verify_output_formatter_change_is_committed(tmp_path, loop_setup):
    """検証コマンドの書き換え（ruff format の代わり）は直後のコミットに入る。"""
    core, _, call = loop_setup
    workdir, recorder = make_commit_setup(tmp_path)
    core.steps.append(FakeStep(writes={"a.txt": "a"}))

    run_commit_loop(
        workdir,
        recorder,
        lambda i: call if i == 1 else 0,
        verify=(_py("open('formatted.txt', 'w').write('f')"),),
    )

    files = git(workdir, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert sorted(files) == ["a.txt", "formatted.txt"]
    assert "Verify: pass (1)" in git(workdir, "log", "-1", "--format=%b")


@pytest.mark.parametrize("remaining", ["残り 2 件", None])
def test_max_iterations_shows_remaining_message(tmp_path, loop_setup, capsys, remaining):
    core, _, call = loop_setup
    core.steps.append(FakeStep())

    code = run_test_loop(
        tmp_path, lambda _: call, max_iterations=1, remaining_message=lambda: remaining
    )

    assert code == 1
    limit = "\nイテレーション上限（1 回）に達しました。中断します。\n"
    assert capsys.readouterr().out == limit + (f"{remaining}\n" if remaining else "")


# --- 最後の検証が失敗したままの全完了（--require-verify） ---

ALWAYS_FAIL = _py("import sys; print('lint error'); sys.exit(3)")
ALWAYS_PASS = _py("print('ok')")


@pytest.mark.parametrize(("require_verify", "exit_code"), [(False, 0), (True, 1)])
def test_all_done_with_failed_last_verify_warns(
    tmp_path, loop_setup, capsys, require_verify, exit_code
):
    core, _, call = loop_setup
    core.steps.append(FakeStep())
    recorder = make_recorder(tmp_path)

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        finished=lambda: True,
        recorder=recorder,
        verify=(ALWAYS_FAIL,),
        require_verify=require_verify,
    )

    assert code == exit_code
    meta = read_meta(recorder)
    assert (meta["exit_code"], meta["stop_reason"]) == (exit_code, "all_done")
    out = capsys.readouterr().out
    assert "警告: 最後の検証が失敗したまま全タスクが完了しました" in out
    assert "終了コード 3" in out
    assert ("--require-verify のため終了コードは 1 です" in out) is require_verify


def test_all_done_with_passing_verify_has_no_warning(tmp_path, loop_setup, capsys):
    core, _, call = loop_setup
    core.steps.append(FakeStep())

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        finished=lambda: True,
        verify=(ALWAYS_PASS,),
        require_verify=True,
    )

    assert code == 0
    assert "警告" not in capsys.readouterr().out


@pytest.mark.parametrize(("command", "exit_code"), [(ALWAYS_FAIL, 1), (ALWAYS_PASS, 0)])
def test_require_verify_runs_verify_when_all_done_at_start(
    tmp_path, loop_setup, command, exit_code
):
    """起動時点で全完了でも、--require-verify なら検証を 1 回走らせて終了コードを決める（0 に化けない）。"""
    core, _, _ = loop_setup
    recorder = make_recorder(tmp_path)

    code = run_test_loop(
        tmp_path, lambda _: 0, recorder=recorder, verify=(command,), require_verify=True
    )

    assert code == exit_code
    assert core.requests == []
    assert read_meta(recorder)["stop_reason"] == "all_done"
    assert (recorder.iteration_dir(1) / "stop.json").is_file()
    assert (recorder.iteration_dir(1) / "verify.json").is_file()


def test_without_require_verify_all_done_at_start_skips_verify(tmp_path, loop_setup, capsys):
    recorder = make_recorder(tmp_path)

    code = run_test_loop(tmp_path, lambda _: 0, recorder=recorder, verify=(ALWAYS_FAIL,))

    assert code == 0
    assert not (recorder.iteration_dir(1) / "verify.json").exists()


def test_require_verify_needs_verify(tmp_path, loop_setup):
    with pytest.raises(ValueError, match="verify"):
        run_test_loop(tmp_path, lambda _: 0, require_verify=True)


# --- 最後の検証の修正反復（--fix-final-verify） ---


def fix_setup(tmp_path, loop_setup):
    """反復 1 で全完了し（finished は反復の後に真）、修正反復のプロンプトを "fix" にする。"""
    core, _, call = loop_setup
    fix_numbers = []

    def fix_call(number):
        fix_numbers.append(number)
        return replace(call, prompt="fix", protected_paths=(tmp_path / "state.json",))

    return core, call, fix_call, fix_numbers


def test_fix_final_verify_runs_one_fix_iteration_and_passes(tmp_path, loop_setup, capsys):
    core, call, fix_call, fix_numbers = fix_setup(tmp_path, loop_setup)
    core.steps.extend([FakeStep(), FakeStep(writes={"fixed.txt": "y"})])
    recorder = make_recorder(tmp_path)
    posts = []

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        after_run=posts.append,
        finished=lambda: True,
        recorder=recorder,
        verify=(FAIL_UNLESS_FIXED,),
        require_verify=True,
        fix_final_verify=fix_call,
    )

    assert code == 0
    assert fix_numbers == [2]
    assert len(core.requests) == 2 and len(posts) == 1  # 修正反復では after_run を呼ばない
    fix_request = core.requests[1]
    assert (
        fix_request.prompt.startswith("fix\n\n前回の検証結果（失敗）")
        and "boom" in fix_request.prompt
    )
    assert (tmp_path / "state.json").resolve() in fix_request.protected_paths
    result = json.loads((recorder.iteration_dir(2) / "result.json").read_text(encoding="utf-8"))
    assert result["fix_final_verify"] is True
    assert "fix_final_verify" not in json.loads(
        (recorder.iteration_dir(1) / "result.json").read_text(encoding="utf-8")
    )
    verify = json.loads((recorder.iteration_dir(2) / "verify.json").read_text(encoding="utf-8"))
    assert verify["ok"] is True
    assert (read_meta(recorder)["exit_code"], read_meta(recorder)["stop_reason"]) == (0, "all_done")
    out = capsys.readouterr().out
    assert "=== イテレーション 2（最後の検証の修正） ===" in out
    assert "警告" not in out


@pytest.mark.parametrize(("require_verify", "exit_code"), [(False, 0), (True, 1)])
def test_fix_final_verify_still_failing_ends_as_before(
    tmp_path, loop_setup, capsys, require_verify, exit_code
):
    core, call, fix_call, fix_numbers = fix_setup(tmp_path, loop_setup)
    core.steps.extend([FakeStep(), FakeStep()])

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        finished=lambda: True,
        verify=(ALWAYS_FAIL,),
        require_verify=require_verify,
        fix_final_verify=fix_call,
    )

    assert code == exit_code
    assert fix_numbers == [2]  # 1 回だけ
    assert len(core.requests) == 2
    assert "警告: 最後の検証が失敗したまま全タスクが完了しました" in capsys.readouterr().out


def test_fix_final_verify_needs_remaining_iteration(tmp_path, loop_setup, capsys):
    core, call, fix_call, fix_numbers = fix_setup(tmp_path, loop_setup)
    core.steps.append(FakeStep())

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        max_iterations=1,
        finished=lambda: True,
        verify=(ALWAYS_FAIL,),
        require_verify=True,
        fix_final_verify=fix_call,
    )

    assert code == 1
    assert fix_numbers == [] and len(core.requests) == 1
    assert (
        "イテレーション上限（1 回）に達しているため修正の反復はしません" in capsys.readouterr().out
    )


def test_fix_final_verify_skipped_when_verify_passes(tmp_path, loop_setup):
    core, call, fix_call, fix_numbers = fix_setup(tmp_path, loop_setup)
    core.steps.append(FakeStep())

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        finished=lambda: True,
        verify=(ALWAYS_PASS,),
        fix_final_verify=fix_call,
    )

    assert code == 0
    assert fix_numbers == [] and len(core.requests) == 1


def test_fix_final_verify_not_used_when_all_done_at_start(tmp_path, loop_setup):
    core, _, fix_call, fix_numbers = fix_setup(tmp_path, loop_setup)

    code = run_test_loop(
        tmp_path, lambda _: 0, verify=(ALWAYS_FAIL,), require_verify=True, fix_final_verify=fix_call
    )

    assert code == 1
    assert fix_numbers == [] and core.requests == []


def test_fix_final_verify_agent_failure(tmp_path, loop_setup):
    core, call, fix_call, _ = fix_setup(tmp_path, loop_setup)
    core.steps.extend([FakeStep(), FakeStep(result=AgentResult(status="failed"))])
    recorder = make_recorder(tmp_path)

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        finished=lambda: True,
        recorder=recorder,
        verify=(ALWAYS_FAIL,),
        fix_final_verify=fix_call,
    )

    assert code == 1
    assert read_meta(recorder)["stop_reason"] == "agent_failed"


def test_fix_final_verify_commit_has_trailer(tmp_path, loop_setup):
    core, call, fix_call, _ = fix_setup(tmp_path, loop_setup)
    workdir, recorder = make_commit_setup(tmp_path)
    core.steps.extend([FakeStep(writes={"a.txt": "a"}), FakeStep(writes={"fixed.txt": "y"})])

    code = run_commit_loop(
        workdir,
        recorder,
        lambda _: call,
        finished=lambda: True,
        verify=(FAIL_UNLESS_FIXED,),
        fix_final_verify=fix_call,
    )

    assert code == 0
    subject = git(workdir, "log", "-1", "--format=%s")
    assert subject == "dogfood(test_loop): iter 2 最後の検証の修正 success"
    body = git(workdir, "log", "-1", "--format=%b")
    assert "Fix-Final-Verify: yes" in body and "Verify: pass (1)" in body
    assert "Fix-Final-Verify" not in git(workdir, "log", "-1", "--skip=1", "--format=%b")


def test_fix_final_verify_needs_verify(tmp_path, loop_setup):
    _, _, fix_call, _ = fix_setup(tmp_path, loop_setup)
    with pytest.raises(ValueError, match="verify"):
        run_test_loop(tmp_path, lambda _: 0, fix_final_verify=fix_call)


def test_recorder_keeps_limits_after_cli_override(tmp_path, loop_setup):
    """--max-turns と同じ with_limit の上書きが、result.json の limits に残る。"""
    core, _, call = loop_setup
    core.steps += [FakeStep(), FakeStep()]
    overridden = replace(call, resolved=call.resolved.with_limit("fake", "max_turns", 9))
    recorder = RunRecorder(
        "test_loop",
        goal="goal",
        workdir=tmp_path,
        state_files=(),
        log_file=tmp_path / "logs" / "agent.jsonl",
    )
    run_test_loop(
        tmp_path,
        lambda iteration: {1: call, 2: overridden}.get(iteration, 0),
        recorder=recorder,
        log_file=tmp_path / "logs" / "agent.jsonl",
    )
    results = [
        json.loads((recorder.iteration_dir(n) / "result.json").read_text(encoding="utf-8"))
        for n in (1, 2)
    ]
    assert [r["limits"] for r in results] == [{"max_turns": 3}, {"max_turns": 9}]


# --- 起動者への質問（ask） ---

QUESTION = {"question": "色は", "options": [{"label": "赤"}, {"label": "青"}], "fallback": "赤"}


def run_ask_loop(tmp_path, call, steps_core, *, answers=1, **overrides):
    recorder = RunRecorder(
        "test_loop", goal="g", workdir=tmp_path, state_files=(), log_file=tmp_path / "agent.jsonl"
    )
    thread = answer_next(recorder.asks_dir, answers, selected=[2])
    options = {"ask": AskOptions(), "max_iterations": 2, **overrides}
    code = run_test_loop(tmp_path, lambda _: call, recorder=recorder, **options)
    thread.join(20)
    return recorder, code


def test_ask_answers_reach_the_next_iteration(tmp_path, loop_setup, capsys):
    core, _, call = loop_setup
    core.steps = [FakeStep(asks=[QUESTION]), FakeStep()]
    hints = AskOptions(start_hint="wait {run_id}", question_hint="answer {run_id} {number}")
    recorder, _ = run_ask_loop(tmp_path, call, core, ask=hints, on_event=print_event)
    first, second = core.requests
    assert first.prompt == "user" and "色は" in second.prompt and "答え: 青" in second.prompt
    assert first.system_prompt.startswith("system\n") and "質問ツール" in first.system_prompt
    saved = (recorder.iteration_dir(2) / "prompt.md").read_text(encoding="utf-8")
    assert saved == second.prompt
    out = capsys.readouterr().out
    assert f"wait {recorder.run_id}\n" in out and f"answer {recorder.run_id} 1\n" in out
    events = [e for e in read_events(recorder.run_dir) if e["kind"] in ("question", "answer")]
    assert [(e["kind"], e["ask"], e.get("outcome")) for e in events] == [
        ("question", 1, None),
        ("answer", 1, "answered"),
    ]
    assert not is_running(recorder.asks_dir)


def test_ask_answers_reach_the_retry(tmp_path, loop_setup):
    core, _, call = loop_setup
    failed = AgentResult(status="failed", terminal_reason="x", error_kind="overloaded")
    core.steps = [FakeStep(asks=[QUESTION], result=failed), FakeStep()]

    async def no_sleep(_):
        clock[0] += 3600

    clock = [time.time()]
    run_ask_loop(
        tmp_path,
        call,
        core,
        max_iterations=1,
        wait=True,
        max_total_minutes=600,
        clock=lambda: clock[0],
        sleep=no_sleep,
    )
    assert RETRY_NOTE in core.requests[1].prompt and "答え: 青" in core.requests[1].prompt


def test_ask_deadline_is_capped_by_the_total_time(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps = [FakeStep(asks=[QUESTION])]
    started = time.time()
    recorder, _ = run_ask_loop(tmp_path, call, core, max_iterations=1, max_total_minutes=2)
    [entry] = read_asks(recorder.asks_dir)
    assert entry.question.deadline == pytest.approx(started + 120, abs=5)


def test_ask_needs_recorder_and_is_off_by_default(tmp_path, loop_setup):
    core, _, call = loop_setup
    with pytest.raises(ValueError, match="recorder"):
        run_test_loop(tmp_path, lambda _: call, ask=AskOptions())
    core.steps = [FakeStep()]
    recorder, _ = run_ask_loop(tmp_path, call, core, answers=0, ask=None, max_iterations=1)
    assert core.requests[0].ask is None and core.requests[0].system_prompt == "system"
    assert not recorder.asks_dir.exists()


def test_answer_schema_and_denied_commands_reach_the_agent(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps = [FakeStep(result=AgentResult(status="success", answer={"n": 1})), FakeStep()]
    call = replace(call, access="full", answer_schema={"type": "object"}, denied_commands=(("t",),))
    recorder = make_recorder(tmp_path)
    seen = []
    run_test_loop(
        tmp_path, lambda _: call, after_run=seen.append, max_iterations=2, recorder=recorder
    )
    assert core.requests[0].access == "full" and core.requests[0].denied_commands == (("t",),)
    assert seen[0].answer == {"n": 1} and seen[1].answer_error
    saved = json.loads((recorder.iteration_dir(1) / "result.json").read_text(encoding="utf-8"))
    assert saved["answer"] == {"n": 1} and saved["answer_error"] is None


# --- 1 回の上限に当たっても続ける・費用の引き継ぎ ---


@pytest.mark.parametrize("status", ["limit_exceeded", "timeout"])
def test_continue_after_limit_while_progressing(tmp_path, loop_setup, status):
    core, _, call = loop_setup
    limited = AgentResult(status=status, terminal_reason="max_turns")
    core.steps = [FakeStep(result=limited), FakeStep(result=limited)]
    seen, progress = [], [True, False]

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        continue_after_limit=True,
        after_run=lambda result: seen.append(result.status),
        made_progress=lambda _: progress.pop(0),
        recorder=(recorder := make_recorder(tmp_path)),
    )

    # 2 回目は前進が無いので、停滞の上限（2 回）を待たずに止まる
    assert (code, seen, len(core.requests)) == (1, [status, status], 2)
    assert read_meta(recorder)["stop_reason"] == "agent_failed"


@pytest.mark.parametrize(
    ("status", "options"),
    [("limit_exceeded", {}), ("failed", {"continue_after_limit": True})],
    ids=["off", "not-a-limit"],
)
def test_other_failures_still_stop(tmp_path, loop_setup, status, options):
    core, _, call = loop_setup
    core.steps = [FakeStep(result=AgentResult(status=status))]

    code = run_test_loop(tmp_path, lambda _: call, after_run=unexpected_callback, **options)

    assert (code, len(core.requests)) == (1, 1)


def test_limit_can_finish_the_last_task(tmp_path, loop_setup):
    """上限に当たった回で全部終わっていたら、次を呼ばずに完了にする。"""
    core, _, call = loop_setup
    core.steps = [FakeStep(result=AgentResult(status="limit_exceeded"))]

    code = run_test_loop(tmp_path, lambda _: call, continue_after_limit=True, finished=lambda: True)

    assert (code, len(core.requests)) == (0, 1)


def test_total_cost_counts_earlier_runs_and_the_next_call(tmp_path, loop_setup):
    core, _, call = loop_setup
    core.steps = [FakeStep(result=AgentResult(status="success", cost_usd=1.0)) for _ in range(3)]
    caps, spent = [2.0, 2.0, 5.0], []

    code = run_test_loop(
        tmp_path,
        lambda _: call,
        max_total_cost_usd=10.0,
        call_cost_cap_usd=9.0,  # 一番高いものの額では、1 回も動けない
        spent_usd=4.0,
        next_cost_cap=lambda: caps.pop(0),
        on_spent=spent.append,
        recorder=(recorder := make_recorder(tmp_path)),
    )

    assert (code, spent) == (1, [5.0, 6.0])
    assert read_meta(recorder)["stop_reason"] == "max_cost"
