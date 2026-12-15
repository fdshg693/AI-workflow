"""保護ファイルの事後検査。実行前の内容を覚え、実行後に変わっていたら元に戻す。

フックで事前に拒否できるコアでも重ねてかける（保険）。読み取りは検出できないので、読み取りの禁止は pre-deny のコアでだけ効く。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


def _digest(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _read(path: Path) -> bytes | None:
    if path.is_dir():
        raise IsADirectoryError(f"保護対象はファイルだけです: {path}")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@dataclass(frozen=True)
class Snapshot:
    """パス → 実行前の内容（無ければ None）。"""

    contents: dict[Path, bytes | None]


def snapshot(paths: tuple[Path, ...] | list[Path]) -> Snapshot:
    return Snapshot({Path(p).resolve(): _read(Path(p).resolve()) for p in paths})


def restore_changes(snap: Snapshot) -> list[Path]:
    """変わっていたファイルを実行前の状態に戻し、そのパスを返す（実行前に無かったものは削除する）。"""
    changed: list[Path] = []
    for path, before in snap.contents.items():
        try:
            now = _read(path)
        except IsADirectoryError:
            now = b""  # ディレクトリに置き換えられた。戻せないので違反としてだけ報告する
            changed.append(path)
            continue
        if _digest(now) == _digest(before):
            continue
        changed.append(path)
        if before is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(before)
    return changed
