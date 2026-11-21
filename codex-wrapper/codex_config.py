"""Codex wrapper のモデルカタログと実行上限。"""
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_FILE = Path(__file__).resolve().parent / "config.toml"

@dataclass(frozen=True)
class Model:
    id: str
    note: str

@dataclass(frozen=True)
class Limits:
    max_items: int
    timeout_seconds: float
    max_total_tokens: int

@dataclass(frozen=True)
class Config:
    default: str
    models: dict[str, Model]
    limits: Limits

    def resolve(self, alias: str | None) -> tuple[str, Model]:
        name = self.default if alias is None else alias
        if name not in self.models:
            raise ValueError(f"不明な model: {name!r}（許可: {', '.join(self.models)}）")
        return name, self.models[name]

def load_config(path: Path | None = None) -> Config:
    path = Path(path or CONFIG_FILE).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"設定がありません: {path}。cp config.example.toml config.toml を実行してください")
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: TOML: {exc}") from exc

    def fail(key, message):
        raise ValueError(f"{path}: {key}: {message}")
    def table(value, key, allowed=None):
        if not isinstance(value, dict):
            fail(key, "テーブルが必要です")
        if allowed is not None:
            for name in value.keys() - allowed:
                fail(f"{key}.{name}", "未知のキーです")
        return value
    def string(value, key):
        if not isinstance(value, str) or not value.strip():
            fail(key, "空でない文字列が必要です")
        return value.strip()
    def secrets(value, key=""):
        if isinstance(value, dict):
            for name, child in value.items():
                full = f"{key}.{name}" if key else name
                if name.lower().endswith(("_key", "_token", "_secret")):
                    fail(full, "秘密情報は設定できません")
                secrets(child, full)
        elif isinstance(value, list):
            for child in value:
                secrets(child, key)
    secrets(data)
    table(data, "config", {"models", "limits"})
    raw = table(data.get("models"), "models")
    default = string(raw.get("default"), "models.default")
    models = {}
    seen = set()
    for alias, value in raw.items():
        if alias == "default":
            continue
        if not alias.strip() or alias != alias.strip():
            fail(f"models.{alias}", "エイリアスは空でない文字列で、前後に空白を含められません")
        key = f"models.{alias}"
        value = table(value, key, {"id", "note"})
        model = Model(string(value.get("id"), f"{key}.id"), string(value.get("note"), f"{key}.note"))
        if model.id in seen:
            fail(f"{key}.id", "モデル ID が重複しています")
        seen.add(model.id)
        models[alias] = model
    if default not in models:
        fail("models.default", "存在しないエイリアスです")
    raw_limits = table(data.get("limits"), "limits", {"max_items", "timeout_seconds", "max_total_tokens"})
    values = {}
    for key in ("max_items", "timeout_seconds", "max_total_tokens"):
        value = raw_limits.get(key)
        integer = key != "timeout_seconds"
        if isinstance(value, bool) or not isinstance(value, int if integer else (int, float)) or not math.isfinite(value) or value <= 0:
            fail(f"limits.{key}", "正の整数が必要です" if integer else "有限の正の数が必要です")
        values[key] = value
    return Config(default, models, Limits(**values))
