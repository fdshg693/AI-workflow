"""agentflow/.env の読み込み（python-dotenv に依存しない最小版）。

`KEY=VALUE` の行だけを読み、既に環境変数にあるものは上書きしない。空の値は無視する（.env.example をそのまま写した場合）。
"""

from __future__ import annotations

import os
from pathlib import Path

from agentflow.common.paths import ENV_FILE


def load_dotenv(path: Path = ENV_FILE) -> list[str]:
    """読み込んだ（新たに環境変数へ入れた）キー名を返す。ファイルが無ければ何もしない。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    loaded: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded
