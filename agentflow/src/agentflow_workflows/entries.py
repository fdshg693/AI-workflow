"""ワークフローの宣言。pyproject.toml の entry points（`agentflow.workflows`）がここの定数を指す。

`agentflow list` と設定の検証はこのモジュールだけを読むので、ワークフロー本体は import しない。
"""

from agentflow.common.workflow_registry import WorkflowEntry, WorkflowSpec

_LOOP_SETTINGS = frozenset({"max_iterations", "max_stagnant"})

MINIMAL_AGENT = WorkflowEntry(
    target="agentflow_workflows.minimal_agent.minimal_agent:main",
    description="一回限りのクエリを送る最小動作確認（読み取り専用）",
    spec=WorkflowSpec(frozenset({"agent"})),
)
TODO_RUNNER = WorkflowEntry(
    target="agentflow_workflows.todo_runner.todo_runner:main",
    description="todo.json / NEXT.md 駆動の自律タスク実行ループ",
    spec=WorkflowSpec(frozenset({"worker"}), _LOOP_SETTINGS),
)
TODO_DETAIL_RUNNER = WorkflowEntry(
    target="agentflow_workflows.todo_detail_runner.todo_detail_runner:main",
    description="detail・タスクごとの model 付きの todo.json 駆動ループ",
    spec=WorkflowSpec(frozenset({"plan", "execute", "split"}), _LOOP_SETTINGS),
)
