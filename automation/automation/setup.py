"""``automation init``: 時刻トリガーの設定を、見本から作る。

設定を自動で探すことはしない。違う YAML を拾って同期すると、動いているジョブの登録が消えるため、
どのコマンドも YAML のパスを受け取る。ここでも置き場所を知らせるだけで、同期はしない。
"""

from __future__ import annotations

import os
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
"""clone の中の見本の場所。エディタブルインストールでも clone を指す。"""
TIMER = "timer.yaml"
TIMER_EXAMPLE = "timer.example.yaml"


def user_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base).expanduser() / "automation"


def init(directory: Path | None = None) -> tuple[Path, list[Path]]:
    """見本を写す。返すのは、作った YAML と、ほかの標準の場所に既にある ``timer.yaml``。

    既にあれば上書きせず ``FileExistsError`` を送出する。
    """
    path = (directory or user_dir()).expanduser().resolve() / TIMER
    text = (CONFIG_DIR / TIMER_EXAMPLE).read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as file:
            file.write(text)
    except FileExistsError:
        raise FileExistsError(f"設定が既にあります。上書きしません: {path}") from None
    known = {(place / TIMER).resolve() for place in (user_dir(), CONFIG_DIR)}
    return path, sorted(other for other in known - {path} if other.is_file())
