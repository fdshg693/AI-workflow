"""``config.toml``（モデル・役割ごとの上限・キャンペーンの上限）の読み込み。

形式と検証は agentflow の ``load_config`` に任せ、``[workflows.auto_refactor]`` だけを足す。
ほかのワークフローの ``config.toml`` は使わない。費用の上限を、ふだんの設定と混ぜないため。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentflow.common.config import Config, Resolved, WorkflowSpec, load_config
from agentflow.common.registry import Registry

from agentflow_workflows.auto_refactor.config import PROJECT_DIR, ConfigError

WORKFLOW = "auto_refactor"
ROLES = ("scout", "spec", "test", "refactor", "review")
WRITERS = frozenset({"test", "refactor"})
LIMITS = (
    "max_cycles",
    "max_cost_usd",
    "max_minutes",
    "max_consecutive_discards",
    "checkpoint_every",
)
DEFAULT_CONFIG = PROJECT_DIR / "config.toml"


@dataclass
class Settings:
    config: Config
    max_cycles: int
    max_cost_usd: float
    max_minutes: float
    max_consecutive_discards: int
    checkpoint_every: int

    def resolve(self, role: str) -> Resolved:
        return self.config.resolve_component(WORKFLOW, role)


def call_cap(resolved: Resolved) -> float:
    """1 回の呼び出しの費用の上限。合計の上限は、これが分からないと守れない。"""
    limits: Any = resolved.limits
    value = (
        limits.get("max_budget_usd")
        if isinstance(limits, dict)
        else getattr(limits, "max_budget_usd", None)
    )
    if value is None:
        raise ConfigError(
            f"{resolved.component}: コア {resolved.core.name} は 1 回の費用の上限"
            "（max_budget_usd）を持たないので使えません"
        )
    return float(value)


def load_settings(path: Path | None = None, *, registry: Registry | None = None) -> Settings:
    path = path or DEFAULT_CONFIG
    if not path.is_file():
        raise ConfigError(
            f"設定がありません: {path}。{PROJECT_DIR / 'config.example.toml'} をコピーして作ってください"
        )
    spec = WorkflowSpec(frozenset(ROLES), frozenset(LIMITS))
    config = load_config(path, registry=registry, workflows={WORKFLOW: spec})
    settings = Settings(config, **config.workflow(WORKFLOW).settings)
    for role in ROLES:
        resolved = settings.resolve(role)
        call_cap(resolved)
        if role in WRITERS and not resolved.core.capabilities.write_scope:
            raise ConfigError(
                f"{role}: コア {resolved.core.name} は書き込み先を制限できないので使えません"
            )
    return settings
