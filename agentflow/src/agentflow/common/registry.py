"""コア名 → コアモジュールの対応表。ワークフローはコアを直接 import せず、ここから名前で引く。

コアモジュールは `CORE`（common.interface.Core を継承したクラスのインスタンス）を公開する。
登録時に common.interface.check_core で継承・name・capabilities を検査する。
SDK はコアの run() の中で遅延 import するので、ここでモジュールを import しても SDK は要らない。
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping

from agentflow.common.interface import Core, check_core

CORE_MODULES: dict[str, str] = {
    "claude": "agentflow.cores.claude",
    "codex": "agentflow.cores.codex",
    "cursor": "agentflow.cores.cursor",
    "copilot": "agentflow.cores.copilot",
    "copilot_cli": "agentflow.cores.copilot_cli",
    "cline": "agentflow.cores.cline",
    "agy": "agentflow.cores.agy",
}


class Registry:
    def __init__(
        self, modules: Mapping[str, str] | None = None, cores: Mapping[str, Core] | None = None
    ):
        self._modules = dict(CORE_MODULES if modules is None else modules)
        self._cores: dict[str, Core] = {k: check_core(v, k) for k, v in (cores or {}).items()}

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._modules.keys() | self._cores.keys()))

    def has(self, name: str) -> bool:
        return name in self._modules or name in self._cores

    def get(self, name: str) -> Core:
        if name in self._cores:
            return self._cores[name]
        if name not in self._modules:
            known = ", ".join(self.names()) or "なし"
            raise KeyError(f"未登録のコアです: {name!r}（登録済み: {known}）")
        module = importlib.import_module(self._modules[name])
        if not hasattr(module, "CORE"):
            raise TypeError(f"{self._modules[name]} が CORE を公開していません")
        core = check_core(module.CORE, name)
        self._cores[name] = core
        return core


def default_registry() -> Registry:
    return Registry()
