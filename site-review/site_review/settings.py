"""評価の設定。

- ``config.toml`` — モデルと上限。形式と検証は agentflow の ``load_config`` に任せる
- ``data/<サイト名>/site.toml`` — サイトごとの設定（目的、AI に見せない画面）。無くてよい
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from agentflow.common.config import Config, Resolved, WorkflowSpec, load_config
from agentflow.common.registry import Registry

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT / "config.toml"
WORKFLOW = "site_review"
ROLES = ("goals", "design", "compare", "walker", "checker")
LIMITS = ("max_cost_usd", "max_minutes", "max_goals", "max_steps", "max_design_pages")


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    config: Config
    max_cost_usd: int
    max_minutes: int
    max_goals: int
    max_steps: int
    max_design_pages: int

    def resolve(self, role: str) -> Resolved:
        return self.config.resolve_component(WORKFLOW, role)


def call_cap(resolved: Resolved) -> float:
    """1 回の呼び出しの費用の上限。これが分からないと、合計の上限を守れない。"""
    limits: Any = resolved.limits
    get = limits.get if isinstance(limits, dict) else lambda key: getattr(limits, key, None)
    if (value := get("max_budget_usd")) is None:
        raise ConfigError(
            f"{resolved.component}: コア {resolved.core.name} は費用の上限（max_budget_usd）を"
            "持たないので使えません"
        )
    return float(value)


def load_settings(path: Path | None = None, registry: Registry | None = None) -> Settings:
    path = path or DEFAULT_CONFIG
    if not path.is_file():
        raise ConfigError(
            f"設定がありません: {path}\n{PROJECT / 'config.example.toml'} をコピーして作ってください"
        )
    spec = WorkflowSpec(frozenset(ROLES), frozenset(LIMITS))
    try:
        config = load_config(path, registry=registry, workflows={WORKFLOW: spec})
        settings = Settings(config, **config.workflow(WORKFLOW).settings)
    except (ValueError, KeyError, TypeError) as exc:
        raise ConfigError(str(exc)) from exc
    for role in ROLES:
        resolved = settings.resolve(role)
        call_cap(resolved)
        if not resolved.core.capabilities.read_scope:
            raise ConfigError(
                f"{role}: コア {resolved.core.name} は読み取り範囲を制限できないので使えません"
            )
    return settings


@dataclass(frozen=True)
class SiteSettings:
    goals: tuple[str, ...] = ()
    hide: tuple[str, ...] = field(default=())

    def hides(self, url: str) -> bool:
        """``/admin`` と書けば、``/admin`` とその下のすべて。"""
        path = unquote(urlsplit(url).path).rstrip("/") + "/"
        return any(path.startswith("/" + h.strip("/") + "/") for h in self.hide if h.strip("/"))


def load_site_settings(home: Path) -> SiteSettings:
    path = home / "site.toml"
    if not path.is_file():
        return SiteSettings()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"設定を読めません: {path}: {exc}") from exc
    if unknown := data.keys() - {"goals", "hide"}:
        raise ConfigError(f"{path}: 未知のキーです: {', '.join(sorted(unknown))}")
    for key, value in data.items():
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            raise ConfigError(f"{path}: {key} は、空でない文字列の配列にしてください")
    # 「/」だけの指定は、何も隠さないまま通ってしまうので止める
    if any(not h.startswith("/") or not h.strip("/") for h in data.get("hide", [])):
        raise ConfigError(f"{path}: hide は /admin のように、/ で始まるパスで書いてください")
    return SiteSettings(tuple(data.get("goals", [])), tuple(data.get("hide", [])))
