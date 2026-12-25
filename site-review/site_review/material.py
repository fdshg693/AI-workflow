"""巡回の記録から、AI に見せる材料を作る。

AI に見せるのは、開いて画像を残せた画面だけ。長い画像は縮んで文字が読めなくなるので、切って渡す
（長い辺が 2576px を超えると縮むことを確認済み）。
"""

from __future__ import annotations

import shutil
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from site_review.browser import DESKTOP, MAX_HEIGHT, MOBILE
from site_review.settings import SiteSettings
from site_review.store import Run
from site_review.summary import resolve, summarize

PART = 2000
SLIVER = 40  # これより低い切れ端は捨てる
SIZES = {"desktop": DESKTOP, "mobile": MOBILE}


@dataclass(frozen=True)
class Choice:
    """画面にあるリンク 1 つ。``kind`` は押すとどうなるか。"""

    text: str
    region: str
    part: int | None  # 何枚目の画像に写っているか
    target: str
    kind: str  # page / hidden / unopened / broken / outside


def slices(height: int, first: int) -> list[tuple[int, int]]:
    """1 枚目は最初の 1 画面。残りを同じ高さで切る。"""
    result, top = [(0, min(first, height) or first)], first
    while height - top > SLIVER:
        result.append((top, min(top + PART, height)))
        top += PART
    return result


class Material:
    def __init__(self, run: Run, pages_dir: Path, images_dir: Path, site: SiteSettings):
        self.run, self.pages_dir, self.images_dir, self.site = run, pages_dir, images_dir, site
        self.summary = summarize(run)
        self.names: dict[str, str] = self.summary["names"]
        self.start = resolve(run, run.start)
        self.urls: dict[str, str] = {}  # 画面の番号 → URL。見せてよいものだけ
        for url, page in run.pages.items():
            if page["state"] == "ok" and page["views"].get("desktop") and not site.hides(url):
                self.urls[page["id"]] = url
        self.ids = {url: id_ for id_, url in self.urls.items()}

    def page(self, id_: str) -> dict:
        return self.run.pages[self.urls[id_]]

    def name(self, id_: str) -> str:
        return self.names.get(self.urls[id_]) or self.page(id_)["title"]

    # --- 画像 ---

    def parts(self, id_: str, view: str) -> list[tuple[int, int]]:
        facts = self.page(id_)["views"].get(view)
        if not facts:
            return []
        return slices(min(facts["height"], MAX_HEIGHT), SIZES[view]["height"])

    def shots(self, id_: str, view: str, limit: int | None = None) -> list[Path]:
        """切った画像。同じものは 1 度だけ作る。"""
        self.images_dir.mkdir(parents=True, exist_ok=True)
        source = self.pages_dir / id_
        result = []
        for index, (top, bottom) in enumerate(self.parts(id_, view)[:limit], 1):
            path = self.images_dir / f"{id_}-{view}-{index}.jpg"
            if not path.is_file():
                if index == 1:
                    shutil.copyfile(source / f"{view}.jpg", path)
                else:
                    with Image.open(source / f"{view}-full.jpg") as image:
                        bottom = min(bottom, image.height)
                        if bottom - top <= SLIVER:  # 撮る間に縮んだページ
                            break
                        image.crop((0, top, image.width, bottom)).save(path, quality=85)
            result.append(path)
        return result

    # --- リンク ---

    def _kind(self, target: str) -> str:
        run = self.run
        page = run.pages.get(target)
        if target in self.ids:
            return "page"
        if (page and page["state"] == "broken") or run.checks.get(target, 0) >= 400:
            return "broken"
        if target in run.external or target in run.files:
            return "outside"
        return "hidden" if self.site.hides(target) else "unopened"

    def choices(self, id_: str) -> list[Choice]:
        """見えていて押せるリンク。同じ場所の同じ表示名は 1 つにまとめる。"""
        here = self.urls[id_]
        parts = self.parts(id_, "desktop")
        found: dict[tuple, Choice] = {}
        for link in self.page(id_)["links"]:
            target = resolve(self.run, link["url"])
            if link["kind"] != "a" or not link["visible"] or target == here:
                continue
            y = link["box"][1] if link.get("box") else None
            part = next((i for i, (a, b) in enumerate(parts, 1) if y is not None and a <= y < b), 0)
            part = 1 if link["first_view"] else part or None
            choice = Choice(link["text"], link["region"], part, target, self._kind(target))
            found.setdefault((choice.text, choice.region, target), choice)
        return list(found.values())

    def shortest(self, goals: set[str]) -> list[str] | None:
        """入口から目的の画面までの、いちばん短い道（画面の番号）。歩くときと同じリンクだけを使う。"""
        if self.start not in self.ids:
            return None
        first = self.ids[self.start]
        came: dict[str, str | None] = {first: None}
        queue = deque([first])
        while queue:
            id_ = queue.popleft()
            if id_ in goals:
                path = [id_]
                while (before := came[path[-1]]) is not None:
                    path.append(before)
                return path[::-1]
            for choice in self.choices(id_):
                if choice.kind == "page" and (to := self.ids[choice.target]) not in came:
                    came[to] = id_
                    queue.append(to)
        return None
