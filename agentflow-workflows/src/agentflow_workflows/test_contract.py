"""run() の公開インターフェースからワークフロー間の共通契約を確かめる。"""

import json
import shlex
import subprocess
import sys
import threading
import time
from functools import partial

import pytest

from agentflow_workflows.minimal_agent import minimal_agent
from agentflow_workflows.plan_runner import plan_runner
from agentflow_workflows.todo_detail_runner import todo_detail_runner
from agentflow_workflows.todo_runner import todo_runner
from agentflow.common.ask import AskOptions
from agentflow.common.fake_core import FakeStep
from agentflow.common.interface import AgentResult
from agentflow.common.loop import RETRY_NOTE
from agentflow.common.test_git_step import git, make_repo


def _plan_runner(*, workdir, **options):
    """コミットのあるリポジトリでだけ動くので、無ければ作る。"""
    if not (workdir / ".git").exists():
        make_repo(workdir)
    return plan_runner.run("goal", workdir, **options)


# todo.json で進める反復ワークフロー
_LOOPS = [
    pytest.param("todo_runner", partial(todo_runner.run, "goal"), id="todo_runner"),
    pytest.param(
        "todo_detail_runner", partial(todo_detail_runner.run, "goal"), id="todo_detail_runner"
    ),
]
# 状態の持ち方によらない、反復ワークフロー全部の約束
_ALL_LOOPS = [*_LOOPS, pytest.param("plan_runner", _plan_runner, id="plan_runner")]
_WORKFLOWS = [
    pytest.param("minimal_agent", minimal_agent.run, id="minimal_agent"),
    *_ALL_LOOPS,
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


@pytest.mark.parametrize("workflow, run", _ALL_LOOPS)
def test_max_turns(workflow, run, run_workflow):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))

    _, requests = run_workflow(workflow, run, [failed], max_turns=42)

    (request,) = requests
    assert request.limits["max_turns"] == 42


@pytest.mark.parametrize("workflow, run", _ALL_LOOPS)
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
def test_total_cost_stops_and_keeps_the_handoff(workflow, run, run_workflow, workdir, capsys):
    """prepare の前に止めるので、NEXT.md の引継ぎは次の起動に残る。"""
    todo = json.dumps({"tasks": [{"id": 1, "title": "a", "status": "pending", "detail": False}]})
    (workdir / "todo.json").write_text(todo, encoding="utf-8")
    step = FakeStep(
        writes={"NEXT.md": "引継ぎ"}, result=AgentResult(status="success", cost_usd=1.0)
    )

    code, requests = run_workflow(
        workflow, run, [step, FakeStep()], max_total_cost_usd=5.0, call_cost_cap_usd=4.5
    )

    assert (code, len(requests)) == (1, 1)
    assert (workdir / "NEXT.md").read_text(encoding="utf-8") == "引継ぎ"
    out = capsys.readouterr().out
    assert "stop_reason=max_cost" in out
    assert "残り 1 / 1 タスク" in out


@pytest.mark.usefixtures("no_sleep")
@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_wait_retries_with_the_handoff(workflow, run, run_workflow, workdir):
    """prepare を呼び直さないので、NEXT.md の引継ぎはやり直した回のプロンプトにも残る。"""
    todo = json.dumps({"tasks": [{"id": 1, "title": "a", "status": "pending", "detail": False}]})
    (workdir / "todo.json").write_text(todo, encoding="utf-8")
    (workdir / "NEXT.md").write_text("大事な引継ぎ", encoding="utf-8")
    failed = FakeStep(result=AgentResult(status="failed", error_kind="overloaded"))

    code, requests = run_workflow(
        workflow,
        run,
        [failed, _finish_only_task(workflow)],
        wait=True,
        max_total_minutes=60,
    )

    assert (code, len(requests)) == (0, 2)
    assert all("大事な引継ぎ" in request.prompt for request in requests)
    assert requests[1].prompt.endswith(RETRY_NOTE)


@pytest.mark.parametrize("workflow, run", _ALL_LOOPS)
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


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_commit_per_iteration(workflow, run, run_workflow, workdir, log_file):
    make_repo(workdir)
    steps = [FakeStep(writes={f"out{i}.txt": str(i)}) for i in range(5)]

    run_workflow(workflow, run, steps, max_iterations=2, max_stagnant=5, commit=True)

    run_id = json.loads(log_file.read_text(encoding="utf-8").splitlines()[0])["run_id"]
    subjects = git(workdir, "log", "--format=%s", f"--grep=Run-Id: {run_id}").splitlines()
    assert subjects == [
        f"dogfood({workflow}): iter 2 success",
        f"dogfood({workflow}): iter 1 success",
    ]


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_commit_refused_outside_dogfood_branch(workflow, run, run_workflow, workdir):
    make_repo(workdir, branch="main")

    code, requests = run_workflow(workflow, run, [FakeStep()], commit=True)

    assert code == 1
    assert requests == []


_VERIFY_FAIL = shlex.join([sys.executable, "-c", "import sys; print('verify-boom'); sys.exit(1)"])
_VERIFY_PASS = shlex.join([sys.executable, "-c", "print('verify-ok')"])


@pytest.mark.parametrize("workflow, run", _ALL_LOOPS)
@pytest.mark.parametrize(
    "command, injected",
    [pytest.param(_VERIFY_FAIL, True, id="fail"), pytest.param(_VERIFY_PASS, False, id="pass")],
)
def test_verify_failure_injected_into_next_prompt(workflow, run, command, injected, run_workflow):
    steps = [FakeStep() for _ in range(5)]

    _, requests = run_workflow(
        workflow, run, steps, max_iterations=2, max_stagnant=5, verify=(command,)
    )

    assert len(requests) == 2
    assert "前回の検証結果（失敗）" not in requests[0].prompt
    assert ("verify-boom" in requests[1].prompt) is injected
    assert ("前回の検証結果（失敗）" in requests[1].prompt) is injected


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_verify_commands_in_system_prompt(workflow, run, run_workflow):
    _, with_verify = run_workflow(
        workflow, run, [FakeStep()], max_iterations=1, verify=(_VERIFY_PASS,)
    )
    _, without = run_workflow(workflow, run, [FakeStep()], max_iterations=1)

    assert f"- `{_VERIFY_PASS}`" in with_verify[0].system_prompt
    assert "検証（アプリが実行する）" not in without[0].system_prompt


@pytest.mark.parametrize("workflow, run", _LOOPS)
@pytest.mark.parametrize(
    "command, expected_code",
    [pytest.param(_VERIFY_FAIL, 1, id="fail"), pytest.param(_VERIFY_PASS, 0, id="pass")],
)
def test_require_verify_when_all_done_at_start(
    workflow, run, command, expected_code, run_workflow, workdir, log_file
):
    """起動時点で全完了でも、--require-verify なら検証の結果で終了コードが決まる（stop_reason は all_done）。"""
    (workdir / "todo.json").write_text(
        '{"tasks": [{"id": 1, "title": "t1", "status": "done"}]}', encoding="utf-8"
    )

    code, requests = run_workflow(workflow, run, [], verify=(command,), require_verify=True)

    assert code == expected_code
    assert requests == []
    (run_dir,) = (log_file.parent / "runs").iterdir()
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert (meta["exit_code"], meta["stop_reason"]) == (expected_code, "all_done")


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_commit_branch_prefixes_from_config(workflow, run, run_workflow, workdir, log_file):
    """config.toml の [git] commit_branch_prefixes が run_loop の起動時検査に渡る。"""
    make_repo(workdir, branch="agent/x")

    _, requests = run_workflow(
        workflow,
        run,
        [FakeStep()],
        max_iterations=1,
        commit=True,
        config_extra='[git]\ncommit_branch_prefixes = ["agent/"]',
    )

    assert requests  # 起動できた
    _, refused = run_workflow(workflow, run, [FakeStep()], max_iterations=1, commit=True)
    assert refused == []


_VERIFY_UNLESS_FIXED = shlex.join(
    [
        sys.executable,
        "-c",
        "import os, sys; ok = os.path.exists('fixed.txt'); print('ok' if ok else 'verify-boom'); "
        "sys.exit(0 if ok else 1)",
    ]
)


def _finish_only_task(workflow):
    """1 件だけの未完了タスクを終わらせる 1 回目の台本（todo_runner は todo.json、detail は RESULT.json）。"""
    if workflow == "todo_runner":
        done = '{"tasks": [{"id": 1, "title": "t1", "status": "done"}]}'
        return FakeStep(writes={"todo.json": done})
    return FakeStep(writes={"RESULT.json": '{"action": "complete"}'})


@pytest.mark.parametrize("workflow, run", _LOOPS)
@pytest.mark.parametrize(
    "fix_writes, expected_code",
    [pytest.param({"fixed.txt": "y"}, 0, id="fixed"), pytest.param({}, 1, id="still_failing")],
)
def test_fix_final_verify(
    workflow, run, fix_writes, expected_code, run_workflow, workdir, log_file
):
    """--fix-final-verify: 反復の中で全完了したとき最後の検証が失敗していれば、直すだけの反復を 1 回足す。"""
    (workdir / "todo.json").write_text(
        '{"tasks": [{"id": 1, "title": "t1", "status": "pending", "detail": false}]}',
        encoding="utf-8",
    )
    steps = [_finish_only_task(workflow), FakeStep(writes=fix_writes), FakeStep()]

    code, requests = run_workflow(
        workflow,
        run,
        steps,
        verify=(_VERIFY_UNLESS_FIXED,),
        require_verify=True,
        fix_final_verify=True,
    )

    assert code == expected_code
    assert len(requests) == 2
    fix = requests[1]
    assert "検証の失敗を直すことだけ" in fix.prompt and "verify-boom" in fix.prompt
    assert (workdir / "todo.json").resolve() in fix.protected_paths
    (run_dir,) = (log_file.parent / "runs").iterdir()
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert (meta["exit_code"], meta["stop_reason"]) == (expected_code, "all_done")
    result = json.loads((run_dir / "iterations" / "02" / "result.json").read_text(encoding="utf-8"))
    assert result["fix_final_verify"] is True


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_fix_final_verify_off_keeps_old_ending(workflow, run, run_workflow, workdir):
    (workdir / "todo.json").write_text(
        '{"tasks": [{"id": 1, "title": "t1", "status": "pending", "detail": false}]}',
        encoding="utf-8",
    )

    code, requests = run_workflow(
        workflow,
        run,
        [_finish_only_task(workflow), FakeStep()],
        verify=(_VERIFY_UNLESS_FIXED,),
        require_verify=True,
    )

    assert code == 1
    assert len(requests) == 1


_TWO_TASKS = """{"tasks": [
    {"id": 1, "title": "設計する", "status": "done", "detail": false},
    {"id": 2, "title": "実装する", "status": "pending", "detail": false}]}"""


def _finish_second_task(workflow):
    if workflow == "todo_runner":
        return {"todo.json": _TWO_TASKS.replace("pending", "done")}
    return {"RESULT.json": '{"action": "complete"}'}


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_commit_names_only_tasks_newly_done(workflow, run, run_workflow, workdir):
    make_repo(workdir)
    (workdir / "todo.json").write_text(_TWO_TASKS, encoding="utf-8")
    step = FakeStep(writes={"out.txt": "x", **_finish_second_task(workflow)})

    code, _ = run_workflow(workflow, run, [step], commit=True)

    assert code == 0
    assert git(workdir, "log", "-1", "--format=%s") == f"dogfood({workflow}): iter 1 実装する"
    assert "設計する" not in git(workdir, "log", "-1", "--format=%b")


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_restart_with_open_todo_is_linked_to_previous_run(
    workflow, run, run_workflow, workdir, log_file, capsys
):
    """未完了の todo.json を残して起動し直すと、前の実行を resumed_from に残す。"""
    (workdir / "todo.json").write_text(_TWO_TASKS, encoding="utf-8")
    assert run_workflow(workflow, run, [FakeStep()], max_iterations=1)[0] == 1
    (first,) = (log_file.parent / "runs").iterdir()
    assert json.loads((first / "meta.json").read_text(encoding="utf-8"))["resumed_from"] is None
    capsys.readouterr()

    step = FakeStep(writes=_finish_second_task(workflow))
    assert run_workflow(workflow, run, [step])[0] == 0

    (second,) = set((log_file.parent / "runs").iterdir()) - {first}
    meta = json.loads((second / "meta.json").read_text(encoding="utf-8"))
    assert meta["resumed_from"] == first.name
    assert f"続き: {first.name}（未完了の todo.json から再開）\n" in capsys.readouterr().out


# --- 質問（--ask） ---


def _asks(*argv):
    """`agentflow-workflows asks ...` を別のプロセスで動かす。"""
    command = [sys.executable, "-m", "agentflow_workflows.cli", "asks", *argv]
    done = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.parametrize("workflow, run", _LOOPS)
def test_question_is_answered_from_another_process(workflow, run, run_workflow, workdir, log_file):
    """起動者の流れ: wait が質問で返る → answer → 同じ呼び出しが続く → wait が実行の終了で返る。"""
    todo = {"tasks": [{"id": 1, "title": "t1", "status": "pending", "detail": False}]}
    (workdir / "todo.json").write_text(json.dumps(todo), encoding="utf-8")
    question = {
        "question": "色は",
        "options": [{"label": "赤"}, {"label": "青"}],
        "fallback": "赤で進める",
    }
    statuses = []

    def launcher():
        runs, limit = log_file.parent / "runs", time.time() + 20
        while not (metas := list(runs.glob("*/meta.json"))) and time.time() < limit:
            time.sleep(0.02)
        wait = ["wait", metas[0].parent.name, "--log-dir", str(log_file.parent), "--json"]
        first = json.loads(_asks(*wait))
        statuses.append(first["status"])
        _, _, *answer = shlex.split(first["questions"][0]["answer_command"])
        _asks(*answer, "--select", "2")
        statuses.append(json.loads(_asks(*wait))["status"])

    thread = threading.Thread(target=launcher)
    thread.start()
    code, requests = run_workflow(
        workflow,
        run,
        [FakeStep(asks=[question]), _finish_only_task(workflow)],
        ask=AskOptions(),
    )
    thread.join(60)

    assert (code, len(requests), statuses) == (0, 2, ["question", "finished"])
    assert "色は" not in requests[0].prompt and "答え: 青" in requests[1].prompt
