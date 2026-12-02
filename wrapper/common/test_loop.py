import json
from dataclasses import replace

import anyio
import pytest

from common.config import WorkflowSpec, load_config
from common.fake_core import FakeCore, FakeStep
from common.interface import AgentEvent, AgentResult
from common.loop import IterationCall, resolve_loop_limits, run_loop
from common.registry import Registry
from common.run_record import RunRecorder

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


def run_test_loop(workdir, prepare, **overrides):
    options = {
        "max_iterations": 5,
        "max_stagnant": 2,
        "after_run": lambda result: result,
        "made_progress": lambda _: True,
        "stagnant_message": lambda count: f"\n{count} 回連続で停滞しました。",
        "on_event": None,
        "log_file": workdir / "agent.jsonl",
    }
    options.update(overrides)
    return anyio.run(lambda: run_loop(workdir, prepare=prepare, **options))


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
def test_resolve_loop_limits(loop_setup, overrides, expected):
    _, config, _ = loop_setup
    assert resolve_loop_limits(config, "test_loop", **overrides) == expected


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
