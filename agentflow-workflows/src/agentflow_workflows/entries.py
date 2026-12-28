"""ワークフローの一覧。`agentflow-workflows <name>` と設定の検証は、どちらもここを見る。

一覧の表示や設定の検証で本体を import しないよう、起動対象は `target` の文字列で指す。
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from agentflow.common.config import WorkflowSpec

WorkflowMain = Callable[[Sequence[str] | None], int]


@dataclass(frozen=True)
class WorkflowEntry:
    target: (
        str  # "パッケージ.モジュール:関数"。関数は main(argv: Sequence[str] | None = None) -> int
    )
    description: str
    # 共有の config.toml に置く設定の形。None なら、専用の設定ファイルをワークフローが自分で読む
    spec: WorkflowSpec | None = field(kw_only=True)

    def load_main(self) -> WorkflowMain:
        """ワークフロー本体を import して main を返す。"""
        module_name, _, attr = self.target.partition(":")
        return getattr(importlib.import_module(module_name), attr)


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
PLAN_RUNNER = WorkflowEntry(
    target="agentflow_workflows.plan_runner.plan_runner:main",
    description="依頼からプランを作り、承認を取って、実装の完了まで進める（スキルとシェルを使う）",
    spec=WorkflowSpec(
        frozenset({"propose", "write", "review", "execute", "finish"}), _LOOP_SETTINGS
    ),
)
AUTO_REFACTOR = WorkflowEntry(
    target="agentflow_workflows.auto_refactor.cli:main",
    description="アンブレラのコードの自動リファクタ（ほかのリポジトリでは使わない）",
    spec=None,
)

# 名前（`[workflows.<name>]` とサブコマンド）→ 宣言。cli.py の RESERVED_NAMES は使えない。
WORKFLOWS: dict[str, WorkflowEntry] = {
    "auto_refactor": AUTO_REFACTOR,
    "minimal_agent": MINIMAL_AGENT,
    "plan_runner": PLAN_RUNNER,
    "todo_detail_runner": TODO_DETAIL_RUNNER,
    "todo_runner": TODO_RUNNER,
}


def workflow_specs() -> dict[str, WorkflowSpec]:
    """load_config に渡す設定の形。config.toml を共有するワークフローの全部を、常に渡す。"""
    return {name: entry.spec for name, entry in WORKFLOWS.items() if entry.spec is not None}
