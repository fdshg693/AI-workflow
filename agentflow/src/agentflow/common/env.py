""".env の読み込み（python-dotenv に依存しない最小版）。

`KEY=VALUE` の行だけを読み、既に環境変数にあるものは上書きしない。空の値は無視する（.env.example をそのまま写した場合）。
読む場所と順は common/paths.py の env_files()（作業先 → ユーザー共通 → agentflow）。先に読んだ値が優先される。
"""

from __future__ import annotations

import os
from pathlib import Path

from agentflow.common.paths import env_files


def load_dotenv(path: Path | None = None) -> list[str]:
    """読み込んだ（新たに環境変数へ入れた）キー名を返す。

    path を省くと env_files() のうち、あるものを優先順にすべて読む。ファイルが無ければ何もしない。
    """
    if path is None:
        loaded: list[str] = []
        for candidate in env_files():
            loaded += load_dotenv(candidate)
        return loaded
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
