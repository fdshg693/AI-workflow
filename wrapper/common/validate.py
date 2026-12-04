"""設定検証の小道具。共通ローダと各コアの parse_* が同じエラー形式（`<path>: <key>: <msg>`）で落とすために使う。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, NoReturn

SECRET_SUFFIXES = ("_key", "_token", "_secret")


class Checker:
    """設定ファイル 1 つ分の検証器。エラーには設定ファイルの絶対パスとキー名を入れる。"""

    def __init__(self, path: Path):
        self.path = path

    def fail(self, key: str, msg: str) -> NoReturn:
        raise ValueError(f"{self.path}: {key}: {msg}")

    def table(self, obj: Any, key: str, allowed: set[str] | frozenset[str] | None = None) -> dict:
        """テーブルであることと、allowed 以外のキーが無いことを確かめる。None は空テーブル扱いにしない。"""
        if not isinstance(obj, dict):
            self.fail(key, "テーブルが必要です")
        if allowed is not None:
            for k in sorted(obj.keys() - allowed):
                self.fail(f"{key}.{k}", "未知のキーです")
        return obj

    def string(self, obj: Any, key: str) -> str:
        if not isinstance(obj, str) or not obj.strip():
            self.fail(key, "空でない文字列が必要です")
        return obj.strip()

    def optional_string(self, obj: Any, key: str) -> str:
        if obj is None:
            return ""
        if not isinstance(obj, str):
            self.fail(key, "文字列が必要です")
        return obj.strip()

    def boolean(self, obj: Any, key: str) -> bool:
        if not isinstance(obj, bool):
            self.fail(key, "true / false が必要です")
        return obj

    def positive(self, obj: Any, key: str, integer: bool = False) -> int | float:
        kind = int if integer else (int, float)
        if isinstance(obj, bool) or not isinstance(obj, kind) or not math.isfinite(obj) or obj <= 0:
            self.fail(key, "正の整数が必要です" if integer else "正の数が必要です")
        return obj

    def string_list(self, obj: Any, key: str) -> tuple[str, ...]:
        if not isinstance(obj, list) or not obj:
            self.fail(key, "空でない文字列の配列が必要です")
        return tuple(self.string(v, f"{key}[{i}]") for i, v in enumerate(obj))

    def no_secrets(self, obj: Any, prefix: str = "") -> None:
        """`*_key` / `*_token` / `*_secret` のキーがあれば止める。コアの検証より先に設定全体へかける。"""
        if isinstance(obj, dict):
            for key, val in obj.items():
                name = f"{prefix}.{key}" if prefix else str(key)
                if str(key).lower().endswith(SECRET_SUFFIXES):
                    self.fail(
                        name,
                        "秘密情報は設定できません。.env か環境変数に置き、設定には環境変数名（*_env）を書いてください",
                    )
                self.no_secrets(val, name)
        elif isinstance(obj, list):
            for val in obj:
                self.no_secrets(val, prefix)
