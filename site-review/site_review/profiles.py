"""ログインを残すブラウザのプロファイルの置き場。

``sharing-browser-with-user`` スキルと同じ場所を使い、同じログインを共有する。
このモジュールも含め、プロファイルの中身は読まない。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def root() -> Path:
    if sys.platform == "win32":
        default = Path.home() / "AppData" / "Local"
    else:
        default = Path.home() / ".local" / "share"
    local = os.environ.get("LOCALAPPDATA") or str(default)
    configured = os.environ.get("BROWSER_PROFILES_ROOT")
    if not configured:
        return Path(local) / "claude-browser-profiles"
    expanded = configured.replace("%LOCALAPPDATA%", local).replace("$LOCALAPPDATA", local)
    return Path(expanded).expanduser().resolve()


def path(name: str) -> Path:
    return root() / name


def exists(name: str) -> bool:
    return path(name).is_dir()
