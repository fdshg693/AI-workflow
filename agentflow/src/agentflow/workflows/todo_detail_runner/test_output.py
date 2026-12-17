"""todo_detail_runner の標準出力を改行まで固定する。"""

from agentflow.common.fake_core import FakeStep
from agentflow.common.interface import AgentResult
from agentflow.workflows.todo_detail_runner.todo_detail_runner import run

_HEADER = """作業ディレクトリ: <workdir>
タスクに使えるモデル: standard, override（--model: 指定なし）
実行 ID: <run_id>（記録: <run_dir>）
"""
_PLAN_TASK = FakeStep(writes={"RESULT.json": '{"action": "plan", "tasks": [{"title": "t1"}]}'})
_FINISH_TASK = FakeStep(writes={"RESULT.json": '{"action": "complete"}'})
_PENDING_TODO = '{"tasks": [{"id": 1, "title": "t1", "status": "pending"}]}'
_TWO_PENDING_TODO = (
    '{"tasks": [{"id": 1, "title": "t1", "status": "pending"},'
    ' {"id": 2, "title": "t2", "status": "pending"}]}'
)


def test_completion_output(run_workflow, capture_stdout):
    code, _ = run_workflow("todo_detail_runner", run, [_PLAN_TASK, _FINISH_TASK], goal="goal")

    assert code == 0
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===
現在の TODO:
  (todo.json なし)
対象: 初回 plan（component=plan model=standard core=claude）
更新後の TODO:
  - id=1 status=pending detail=false model=- t1
outcome=plan (detail=-, applied_by_app=True)

=== イテレーション 2 (done=0/1) ===
現在の TODO:
  - id=1 status=pending detail=false model=- t1
対象: id=1 detail=false component=execute model=standard core=claude t1
更新後の TODO:
  - id=1 status=done detail=false model=- t1
outcome=completed (detail=false, applied_by_app=True)

全タスクが完了しました（1 タスク）。
実行 ID: <run_id> 終了（exit_code=0 stop_reason=all_done）
"""
    )


def test_stagnation_output(run_workflow, workdir, capture_stdout):
    (workdir / "todo.json").write_text(_PENDING_TODO, encoding="utf-8")
    code, _ = run_workflow("todo_detail_runner", run, [FakeStep(), FakeStep()], goal="goal")

    assert code == 1
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/1) ===
現在の TODO:
  - id=1 status=pending detail=false model=- t1
対象: id=1 detail=false component=execute model=standard core=claude t1
RESULT.json がありません。
RESULT 不正: RESULT.json がない
更新後の TODO:
  - id=1 status=pending detail=false model=- t1

=== イテレーション 2 (done=0/1) ===
現在の TODO:
  - id=1 status=pending detail=false model=- t1
対象: id=1 detail=false component=execute model=standard core=claude t1
RESULT.json がありません。
RESULT 不正: RESULT.json がない
更新後の TODO:
  - id=1 status=pending detail=false model=- t1

2 回連続で前進しませんでした。中断します。（<todo.json> を確認してください）
実行 ID: <run_id> 終了（exit_code=1 stop_reason=stagnant）
"""
    )


def test_iteration_limit_output(run_workflow, workdir, capture_stdout):
    (workdir / "todo.json").write_text(_TWO_PENDING_TODO, encoding="utf-8")
    code, _ = run_workflow("todo_detail_runner", run, [_FINISH_TASK], goal="goal", max_iterations=1)

    assert code == 1
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/2) ===
現在の TODO:
  - id=1 status=pending detail=false model=- t1
  - id=2 status=pending detail=false model=- t2
対象: id=1 detail=false component=execute model=standard core=claude t1
更新後の TODO:
  - id=1 status=done detail=false model=- t1
  - id=2 status=pending detail=false model=- t2
outcome=completed (detail=false, applied_by_app=True)

イテレーション上限（1 回）に達しました。中断します。
残り 1 / 2 タスク（<todo.json>）。todo.json を残したまま同じ目標・同じ --workdir で起動し直すと続きから始まります（--max-iterations は残りの分でよい）。
実行 ID: <run_id> 終了（exit_code=1 stop_reason=max_iterations）
"""
    )


def test_all_done_on_last_iteration_output(run_workflow, workdir, capture_stdout):
    """上限の回に最後のタスクを終えたら、上限ではなく全完了で終わる。"""
    (workdir / "todo.json").write_text(_PENDING_TODO, encoding="utf-8")
    code, _ = run_workflow("todo_detail_runner", run, [_FINISH_TASK], goal="goal", max_iterations=1)

    assert code == 0
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/1) ===
現在の TODO:
  - id=1 status=pending detail=false model=- t1
対象: id=1 detail=false component=execute model=standard core=claude t1
更新後の TODO:
  - id=1 status=done detail=false model=- t1
outcome=completed (detail=false, applied_by_app=True)

全タスクが完了しました（1 タスク）。
実行 ID: <run_id> 終了（exit_code=0 stop_reason=all_done）
"""
    )


def test_failure_output(run_workflow, capture_stdout):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))
    code, _ = run_workflow("todo_detail_runner", run, [failed], goal="goal")

    assert code == 1
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/0) ===
現在の TODO:
  (todo.json なし)
対象: 初回 plan（component=plan model=standard core=claude）

エージェントが異常終了しました（status=failed reason=error）。中断します。
実行 ID: <run_id> 終了（exit_code=1 stop_reason=agent_failed）
"""
    )


def test_protected_todo_violation_output(run_workflow, workdir, capture_stdout):
    (workdir / "todo.json").write_text(_PENDING_TODO, encoding="utf-8")
    violation = FakeStep(writes={"todo.json": "changed", "RESULT.json": '{"action": "complete"}'})
    code, _ = run_workflow("todo_detail_runner", run, [violation], goal="goal", max_stagnant=1)

    assert code == 1
    assert (
        capture_stdout()
        == _HEADER
        + """
=== イテレーション 1 (done=0/1) ===
現在の TODO:
  - id=1 status=pending detail=false model=- t1
対象: id=1 detail=false component=execute model=standard core=claude t1
契約違反: エージェントが todo.json を書き換えたため元に戻し、今回の結果を破棄しました。
更新後の TODO:
  - id=1 status=pending detail=false model=- t1

1 回連続で前進しませんでした。中断します。（<todo.json> を確認してください）
実行 ID: <run_id> 終了（exit_code=1 stop_reason=stagnant）
"""
    )
