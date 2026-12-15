"""ワークフロー名 → エントリ（`module:main`）と 1 行説明の登録表。`agentflow <workflow>` はここから引く。

`common/registry.py` の `CORE_MODULES` と同じく遅延 import にする。`agentflow list` で全ワークフローを
読み込まないよう、説明文は登録表の側に持つ。新しいワークフローはここに 1 行足し、`main(argv)` を公開する。
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass

# `agentflow` のサブコマンドとして先に使っている名前。ワークフロー名に使えない。
RESERVED_NAMES = frozenset({"list", "runs", "help"})


@dataclass(frozen=True)
class WorkflowEntry:
    target: str  # "パッケージ.モジュール:関数"
    description: str


WORKFLOWS: dict[str, WorkflowEntry] = {
    "minimal_agent": WorkflowEntry(
        "agentflow.workflows.minimal_agent.minimal_agent:main",
        "一回限りのクエリを送る最小動作確認（読み取り専用）",
    ),
    "todo_runner": WorkflowEntry(
        "agentflow.workflows.todo_runner.todo_runner:main",
        "todo.json / NEXT.md 駆動の自律タスク実行ループ",
    ),
    "todo_detail_runner": WorkflowEntry(
        "agentflow.workflows.todo_detail_runner.todo_detail_runner:main",
        "detail・タスクごとの model 付きの todo.json 駆動ループ",
    ),
}

WorkflowMain = Callable[[Sequence[str] | None], int]


def load_main(name: str) -> WorkflowMain:
    """登録名からワークフローの main を import して返す。未登録なら KeyError。"""
    entry = WORKFLOWS[name]
    module_name, _, attr = entry.target.partition(":")
    main = getattr(importlib.import_module(module_name), attr)
    if not callable(main):
        raise TypeError(f"{entry.target} が呼び出せません")
    return main
