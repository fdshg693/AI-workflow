"""NEXT.md の読み取りと消去。"""

from __future__ import annotations

from pathlib import Path

NEXT_FILE = "NEXT.md"


def read_and_clear_handoff(workdir: Path) -> str:
    """NEXT.md を読み込み、内容を返した上で空にする。"""
    path = workdir / NEXT_FILE
    if not path.exists():
        return ""
    content = path.read_text(encoding="utf-8").strip()
    path.write_text("", encoding="utf-8")
    return content
