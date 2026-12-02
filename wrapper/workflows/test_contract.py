"""run() の公開インターフェースからワークフロー間の共通契約を確かめる。"""

import json
from functools import partial

import pytest

import minimal_agent
import todo_detail_runner
import todo_runner
from common.fake_core import FakeStep
from common.interface import AgentResult

_LOOPS = [
    pytest.param("todo_runner", partial(todo_runner.run, "goal"), id="todo_runner"),
    pytest.param(
        "todo_detail_runner", partial(todo_detail_runner.run, "goal"), id="todo_detail_runner"
    ),
]
_WORKFLOWS = [
    pytest.param("minimal_agent", minimal_agent.run, id="minimal_agent"),
    *_LOOPS,
]


@pytest.mark.parametrize("workflow, run", _WORKFLOWS)
def test_agent_failure(workflow, run, run_workflow):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))

    code, requests = run_workflow(workflow, run, [failed])

    assert code == 1
    assert len(requests) == 1


@pytest.mark.parametrize("workflow, run", _WORKFLOWS)
def test_log_file(workflow, run, run_workflow, log_file):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))

    run_workflow(workflow, run, [failed])

    (line,) = log_file.read_text(encoding="utf-8").splitlines()
    record = json.loads(line)
    assert record["workflow"] == workflow
    assert record["outcome"] == "failed"
    assert record["terminal_reason"] == "error"


@pytest.mark.parametrize("workflow, run", _WORKFLOWS)
def test_cli_model(workflow, run, run_workflow):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))

    _, requests = run_workflow(workflow, run, [failed], cli_model="override")

    (request,) = requests
    assert request.model_id == "fake-override"


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_max_turns(workflow, run, run_workflow):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))

    _, requests = run_workflow(workflow, run, [failed], max_turns=42)

    (request,) = requests
    assert request.limits["max_turns"] == 42


@pytest.mark.parametrize("workflow, run", _LOOPS)
@pytest.mark.parametrize(
    "options, expected_calls",
    [
        pytest.param({"max_stagnant": 2, "max_iterations": 5}, 2, id="stagnation"),
        pytest.param({"max_stagnant": 5, "max_iterations": 3}, 3, id="iteration_limit"),
    ],
)
def test_loop_stops(workflow, run, options, expected_calls, run_workflow):
    # どちらの上限でも、予定回数より多く成功応答を用意して台本切れと区別する。
    steps = [FakeStep() for _ in range(5)]

    code, requests = run_workflow(workflow, run, steps, **options)

    assert code == 1
    assert len(requests) == expected_calls


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_run_record(workflow, run, run_workflow, log_file):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))

    code, _ = run_workflow(workflow, run, [failed], argv=["prog", "goal"])

    (line,) = log_file.read_text(encoding="utf-8").splitlines()
    record = json.loads(line)
    assert f"-{workflow}-" in record["run_id"]
    assert record["iteration"] == 1
    meta = json.loads(
        (log_file.parent / "runs" / record["run_id"] / "meta.json").read_text(encoding="utf-8")
    )
    assert meta["run_id"] == record["run_id"]
    assert meta["workflow"] == workflow
    assert meta["argv"] == ["prog", "goal"]
    assert (meta["exit_code"], meta["stop_reason"]) == (code, "agent_failed")
