"""前に撮った画面と、今の画面が変わったか。

時刻や件数や広告のように毎回変わる部分だけの差は、変わったとみなさない。文章は数字を除いて比べ、
画像は小さくして、違う所の割合で比べる。
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from PIL import Image, ImageChops

SAME_TEXT = 0.97  # 2 文字ずつの並びが、これだけ重なれば同じ文章
SAME_HEIGHT = 0.1  # ページの高さの差
SIZE = (64, 64)
DIFFERENT = 24  # 濃さ（0〜255）の差がこれを超えた点を、違うと数える
SAME_IMAGE = 0.04  # 違う点の割合


def _pairs(text: str) -> Counter:
    text = re.sub(r"[\d\s]+", "", text)
    return Counter(zip(text, text[1:], strict=False))


def _same_text(old: dict, new: dict) -> bool:
    if old["fingerprint"] == new["fingerprint"]:
        return True
    a, b = _pairs(old["text"]), _pairs(new["text"])
    total = a.total() + b.total()
    return not total or 2 * (a & b).total() / total >= SAME_TEXT


def _same_image(old: Path, new: Path) -> bool:
    try:
        if old.read_bytes() == new.read_bytes():
            return True
        with Image.open(old) as a, Image.open(new) as b:
            small = [image.convert("L").resize(SIZE) for image in (a, b)]
    except OSError:
        return False
    counts = ImageChops.difference(*small).histogram()
    return sum(counts[DIFFERENT + 1 :]) / sum(counts) <= SAME_IMAGE


def same_screen(old: dict, old_dir: Path, new: dict, new_dir: Path) -> bool:
    """``old`` と ``new`` は巡回の記録のページ、``*_dir`` はその画像のフォルダ。"""
    if old["views"].keys() != new["views"].keys() or not _same_text(old, new):
        return False
    for view, facts in new["views"].items():
        before, after = old["views"][view]["height"], facts["height"]
        if abs(before - after) > SAME_HEIGHT * max(before, after):
            return False
        if not _same_image(old_dir / f"{view}.jpg", new_dir / f"{view}.jpg"):
            return False
    return True
