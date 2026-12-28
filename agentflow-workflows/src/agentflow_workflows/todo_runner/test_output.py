"""todo_runner の標準出力を改行まで固定する。"""

from agentflow.common.fake_core import FakeStep
from agentflow.common.interface import AgentResult
from agentflow.common.run import print_final, print_results
from agentflow_workflows.todo_runner.todo_runner import run

_HEADER = """作業ディレクトリ: <workdir>
モデル: standard（コア claude）
実行 ID: <run_id>（記録: <run_dir>）
"""
_FINISH_TASK = FakeStep(
    writes={"todo.json": '{"tasks": [{"id": 1, "title": "t1", "status": "done"}]}'},
    events=[("text", "t1 を完了しました")],
)


def test_completion_output(run_workflow, capture_stdout):
    code, _ = run_workflow("todo_runner", run, [_FINISH_TASK], goal="goal")

    assert code == 0
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===
  agent: t1 を完了しました

全タスクが完了しました（1 タスク）。
実行 ID: <run_id> 終了（exit_code=0 stop_reason=all_done）
"""
    )


def test_stagnation_output(run_workflow, capture_stdout):
    pending = FakeStep(
        writes={"todo.json": '{"tasks": [{"id": 1, "title": "t1", "status": "pending"}]}'},
    )
    code, _ = run_workflow("todo_runner", run, [pending, FakeStep()], goal="goal")

    assert code == 1
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===

=== イテレーション 2 (done=0/1) ===

2 回連続でタスクが完了しませんでした。中断します。（<todo.json> を確認してください）
実行 ID: <run_id> 終了（exit_code=1 stop_reason=stagnant）
"""
    )


def test_iteration_limit_output(run_workflow, capture_stdout):
    half_done = FakeStep(
        writes={
            "todo.json": '{"tasks": [{"id": 1, "title": "t1", "status": "done"},'
            ' {"id": 2, "title": "t2", "status": "pending"}]}'
        },
        events=[("text", "t1 を完了しました")],
    )
    code, _ = run_workflow("todo_runner", run, [half_done], goal="goal", max_iterations=1)

    assert code == 1
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===
  agent: t1 を完了しました

イテレーション上限（1 回）に達しました。中断します。
残り 1 / 2 タスク（<todo.json>）。todo.json を残したまま同じ目標・同じ --workdir で起動し直すと続きから始まります（--max-iterations は残りの分でよい）。
実行 ID: <run_id> 終了（exit_code=1 stop_reason=max_iterations）
"""
    )


def test_all_done_on_last_iteration_output(run_workflow, capture_stdout):
    """上限の回に最後のタスクを終えたら、上限ではなく全完了で終わる。"""
    code, _ = run_workflow("todo_runner", run, [_FINISH_TASK], goal="goal", max_iterations=1)

    assert code == 0
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===
  agent: t1 を完了しました

全タスクが完了しました（1 タスク）。
実行 ID: <run_id> 終了（exit_code=0 stop_reason=all_done）
"""
    )


def test_failure_output(run_workflow, capture_stdout):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))
    code, _ = run_workflow("todo_runner", run, [failed], goal="goal")

    assert code == 1
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===

エージェントが異常終了しました（status=failed reason=error）。中断します。
実行 ID: <run_id> 終了（exit_code=1 stop_reason=agent_failed）
"""
    )


def test_show_results_output(run_workflow, capture_stdout):
    """ツールの結果は、呼び出しの行の下に 1 行で出る。"""

    def act(request):
        request.emit("tool", "Read", input="a.py")
        request.emit("tool_result", "Read", output="無い", is_error=True)

    step = FakeStep(writes=_FINISH_TASK.writes, action=act)
    code, _ = run_workflow("todo_runner", run, [step], goal="goal", on_event=print_results)

    assert code == 0
    assert "\n  [tool] Read a.py\n  [tool_result] Read（失敗）: 無い\n" in capture_stdout()


def test_show_final_output(run_workflow, capture_stdout):
    """最後の応答だけを出し、反復の見出しと終了の行は残す。"""
    step = FakeStep(
        writes=_FINISH_TASK.writes,
        events=[("text", "途中の発話"), ("tool", "Read")],
        result=AgentResult(status="success", text="t1 を完了しました"),
    )
    code, _ = run_workflow("todo_runner", run, [step], goal="goal", on_event=print_final)

    assert code == 0
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===
t1 を完了しました

全タスクが完了しました（1 タスク）。
実行 ID: <run_id> 終了（exit_code=0 stop_reason=all_done）
"""
    )
