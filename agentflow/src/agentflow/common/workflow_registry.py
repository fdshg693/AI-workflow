"""インストール済みのワークフローを entry points（グループ `agentflow.workflows`）から引く。

コアは個々のワークフローを知らない。ワークフローを持つパッケージが、自分の pyproject.toml に
`<ワークフロー名> = "<モジュール>:<WorkflowEntry の定数>"` を書く。宣言のモジュールは `agentflow list` と
設定の検証でも読むので軽く保ち、本体は `target` の文字列で指して遅延 import にする。
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points

GROUP = "agentflow.workflows"

# `agentflow` のサブコマンドとして先に使っている名前。ワークフロー名に使えない。
RESERVED_NAMES = frozenset({"list", "runs", "help"})

WorkflowMain = Callable[[Sequence[str] | None], int]


class WorkflowLoadError(ValueError):
    """ワークフローの登録が不正か、宣言を読み込めない。"""


@dataclass(frozen=True)
class WorkflowSpec:
    """ワークフローごとの設定の形。settings は `[workflows.<name>]` 直下の正の整数キー。"""

    components: frozenset[str]
    settings: frozenset[str] = frozenset()


@dataclass(frozen=True)
class WorkflowEntry:
    target: (
        str  # "パッケージ.モジュール:関数"。関数は main(argv: Sequence[str] | None = None) -> int
    )
    description: str
    spec: WorkflowSpec = field(kw_only=True)


def discover() -> dict[str, EntryPoint]:
    """名前 → entry point（名前順）。宣言はまだ import しない。予約語と、同じ名前の二重の登録はエラーにする。"""
    found: dict[str, EntryPoint] = {}
    # distributions() と違い、entry_points() は同じ配布の dist-info と egg-info を 1 つにまとめる
    for point in sorted(entry_points(group=GROUP), key=lambda p: p.name):
        if point.name in RESERVED_NAMES:
            raise WorkflowLoadError(
                f"ワークフロー名 {point.name!r} は予約語なので使えません（登録元: {point.value}）"
            )
        if point.name in found:
            raise WorkflowLoadError(
                f"ワークフロー {point.name!r} が二重に登録されています: "
                f"{found[point.name].value} と {point.value}"
            )
        found[point.name] = point
    return found


def load_entry(point: EntryPoint) -> WorkflowEntry:
    """宣言を import して返す。どんな失敗も WorkflowLoadError にする（ほかのワークフローを巻き込まないため）。"""
    try:
        entry = point.load()
    except Exception as exc:
        raise WorkflowLoadError(
            f"ワークフロー {point.name!r} の宣言 {point.value} を読み込めません: {exc}"
        ) from exc
    if not isinstance(entry, WorkflowEntry):
        raise WorkflowLoadError(
            f"ワークフロー {point.name!r} の宣言 {point.value} が WorkflowEntry ではありません"
        )
    return entry


def load_main(entry: WorkflowEntry) -> WorkflowMain:
    """ワークフロー本体を import して main を返す。"""
    module_name, _, attr = entry.target.partition(":")
    main = getattr(importlib.import_module(module_name), attr)
    if not callable(main):
        raise TypeError(f"{entry.target} が呼び出せません")
    return main
