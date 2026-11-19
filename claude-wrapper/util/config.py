"""Claude wrapper の設定とモデルカタログ。"""
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_FILE = Path(__file__).resolve().parents[1] / "config.toml"

@dataclass(frozen=True)
class ModelInfo:
    alias: str
    id: str
    provider: str
    note: str
    role: str = ""

@dataclass(frozen=True)
class ModelCatalog:
    models: tuple[ModelInfo, ...]
    default_id: str

    def ids(self):
        return tuple(m.alias for m in self.models)
    def allowed(self):
        return frozenset(self.ids())
    def is_allowed(self, alias):
        return alias in self.allowed()
    def get(self, alias):
        return next((m for m in self.models if m.alias == alias), None)
    def allowed_text(self):
        return ", ".join(self.ids())
    def prompt_block(self):
        lines = ["利用可能なモデル（カタログのエイリアスだけを task.model に書く）:"]
        for m in self.models:
            mark = " [default]" if m.alias == self.default_id else ""
            role = f" role={m.role}" if m.role else ""
            lines.append(f"- `{m.alias}`{mark}{role} — {m.note}")
        return "\n".join(lines)

@dataclass(frozen=True)
class Limits:
    max_turns: int
    timeout_seconds: float
    max_budget_usd: float
    max_iterations: int | None = None
    max_stagnant: int | None = None

@dataclass(frozen=True)
class Config:
    catalog: ModelCatalog
    limits: dict[str, Limits]


def load_config(path: Path | None = None) -> Config:
    path = Path(path or CONFIG_FILE).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"設定がありません: {path}。cp config.example.toml config.toml を実行してください")
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: TOML: {exc}") from exc
    def fail(key, msg):
        raise ValueError(f"{path}: {key}: {msg}")
    def secrets(obj, prefix=""):
        if isinstance(obj, dict):
            for key, val in obj.items():
                name = f"{prefix}.{key}" if prefix else key
                if key.lower().endswith(("_key", "_token", "_secret")):
                    fail(name, "秘密情報は設定できません")
                secrets(val, name)
        elif isinstance(obj, list):
            for val in obj:
                secrets(val, prefix)
    def table(obj, key, allowed=None):
        if not isinstance(obj, dict):
            fail(key, "テーブルが必要です")
        if allowed is not None:
            for k in obj.keys() - allowed:
                fail(f"{key}.{k}", "未知のキーです")
        return obj
    def string(obj, key):
        if not isinstance(obj, str) or not obj.strip():
            fail(key, "空でない文字列が必要です")
        return obj.strip()
    def positive(obj, key, integer=False):
        if isinstance(obj, bool) or not isinstance(obj, int if integer else (int, float)) or not math.isfinite(obj) or obj <= 0:
            fail(key, "正の整数が必要です" if integer else "正の数が必要です")
        return obj
    secrets(data)
    table(data, "config", {"models", "providers", "limits"})
    providers = table(data.get("providers"), "providers")
    if not providers:
        fail("providers", "少なくとも1件必要です")
    for name, p in providers.items():
        string(name, "providers")
        table(p, f"providers.{name}", set())
    raw = table(data.get("models"), "models")
    default = string(raw.get("default"), "models.default")
    models = []
    seen = set()
    for alias, value in raw.items():
        if alias == "default":
            continue
        string(alias, "models")
        key = f"models.{alias}"
        value = table(value, key, {"id", "provider", "note", "role"})
        mid = string(value.get("id"), f"{key}.id")
        if mid in seen:
            fail(f"{key}.id", "モデル ID が重複しています")
        seen.add(mid)
        provider = string(value.get("provider"), f"{key}.provider")
        if provider not in providers:
            fail(f"{key}.provider", "存在しないプロバイダです")
        note = string(value.get("note"), f"{key}.note")
        role = value.get("role", "")
        if not isinstance(role, str):
            fail(f"{key}.role", "文字列が必要です")
        models.append(ModelInfo(alias, mid, provider, note, role.strip()))
    catalog = ModelCatalog(tuple(models), default)
    if not catalog.is_allowed(default):
        fail("models.default", "存在しないエイリアスです")
    sections = {"minimal_agent", "todo_runner", "todo_detail_runner"}
    limits = table(data.get("limits"), "limits", sections)
    result = {}
    for section in sections:
        key = f"limits.{section}"
        todo = section != "minimal_agent"
        names = {"max_turns", "timeout_seconds", "max_budget_usd"}
        if todo:
            names |= {"max_iterations", "max_stagnant"}
        entry = table(limits.get(section), key, names)
        values = {name: positive(entry.get(name), f"{key}.{name}", name in {"max_turns", "max_iterations", "max_stagnant"}) for name in names}
        result[section] = Limits(**values)
    return Config(catalog, result)


def load_catalog(path: Path | None = None) -> ModelCatalog:
    return load_config(path).catalog


def normalize_model(value: Any, fallback: str, catalog: ModelCatalog) -> tuple[str | None, str | None]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return fallback, None
    if not isinstance(value, str):
        return None, f"model は文字列である必要があります: {value!r}"
    alias = value.strip()
    if not catalog.is_allowed(alias):
        return None, f"不明な model: {alias!r}（許可: {catalog.allowed_text()}）。実 ID はカタログの id に書いてください"
    return alias, None


def resolve_task_model(task: dict | None, fallback: str, catalog: ModelCatalog):
    return normalize_model(task.get("model") if task else None, fallback, catalog)


def invalid_tasks_model_error(tasks: list, catalog: ModelCatalog) -> str | None:
    for task in tasks:
        if isinstance(task, dict):
            _, err = normalize_model(task.get("model"), catalog.default_id, catalog)
            if err:
                return f"id={task.get('id')} {err}"
    return None
