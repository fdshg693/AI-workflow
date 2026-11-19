"""Cursor wrapper configuration and model catalog."""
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
    variant: dict[str, str]

@dataclass(frozen=True)
class Limits:
    max_turns: int
    timeout_seconds: float
    max_total_tokens: int

@dataclass(frozen=True)
class Config:
    default: str
    models: dict[str, Model]
    limits: Limits

    def select(self, cli: str | None, env: str | None) -> tuple[str, Model]:
        alias = (cli or "").strip() or (env or "").strip() or self.default
        if alias not in self.models:
            raise ValueError(f"不明なモデルエイリアス {alias!r}（許可: {', '.join(self.models)}）")
        return alias, self.models[alias]

def load_config(path: Path = CONFIG_FILE) -> Config:
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"設定がありません: {path}。cp config.example.toml config.toml を実行してください")
    try:
        with path.open('rb') as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: TOML: {exc}") from exc
    def fail(key, message):
        raise ValueError(f"{path}: {key}: {message}")
    def table(value, key, allowed=None):
        if not isinstance(value, dict): fail(key, "テーブルが必要です")
        if allowed is not None:
            for name in value.keys() - allowed: fail(f"{key}.{name}", "未知のキーです")
        return value
    def string(value, key):
        if not isinstance(value, str) or not value.strip(): fail(key, "空でない文字列が必要です")
        return value.strip()
    def secrets(value, key=''):
        if isinstance(value, dict):
            for name, item in value.items():
                full = f'{key}.{name}' if key else name
                if name.lower().endswith(('_key', '_token', '_secret')): fail(full, '秘密情報は設定できません')
                secrets(item, full)
        elif isinstance(value, list):
            for item in value: secrets(item, key)
    secrets(data)
    table(data, 'config', {'models', 'limits'})
    raw = table(data.get('models'), 'models')
    default = string(raw.get('default'), 'models.default')
    models = {}
    for alias, entry in raw.items():
        if alias == 'default': continue
        string(alias, 'models')
        key = f'models.{alias}'
        table(entry, key, {'id', 'note', 'variant'})
        variant = table(entry.get('variant', {}), f'{key}.variant')
        variant = {string(k, f'{key}.variant'): string(v, f'{key}.variant.{k}') for k, v in variant.items()}
        models[alias] = Model(string(entry.get('id'), f'{key}.id'), string(entry.get('note'), f'{key}.note'), variant)
    if default not in models: fail('models.default', '存在しないエイリアスです')
    raw_limits = table(data.get('limits'), 'limits', {'max_turns', 'timeout_seconds', 'max_total_tokens'})
    values = {}
    for name in ('max_turns', 'timeout_seconds', 'max_total_tokens'):
        value = raw_limits.get(name)
        integer = name != 'timeout_seconds'
        if isinstance(value, bool) or not isinstance(value, int if integer else (int, float)) or not math.isfinite(value) or value <= 0:
            fail(f'limits.{name}', '正の整数が必要です' if integer else '正の数が必要です')
        values[name] = value
    return Config(default, models, Limits(**values))
