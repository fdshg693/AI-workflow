"""似たページを 1 つの型にまとめる。

パスの形（ID はまとめる）を主にし、同じ場所に名前違いのページが並ぶとき（``/posts/<名前>``）は、
開いたページの本文の骨組みが似ていれば、開いていないページごと 1 つの型にする。
"""

from __future__ import annotations

import os.path
from collections import defaultdict
from collections.abc import Iterable, Mapping
from urllib.parse import urlsplit

from site_review.urls import shape

MIN_SIBLINGS = 6  # これより少なければ、まとめずに全部開く
# トップの直下は、役割の違う画面が並ぶのが普通。SPA では外枠が同じで似て見えるので、多く並ぶときだけまとめる
MIN_TOP_SIBLINGS = 20
MIN_SAMPLES = 3
MIN_TOKENS = 4  # 骨組みがこれより小さいと、似ているとは言えない
SIMILAR = 0.6
DOMINANT = 0.8


def similarity(a: Iterable[str], b: Iterable[str]) -> float:
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if len(a | b) >= MIN_TOKENS else 0.0


def _alike(samples: list[str], skeletons: Mapping[str, list[str]]) -> list[str]:
    """いちばん多くのページと似ているページを中心にした集まり。"""
    clusters = (
        [other for other in samples if similarity(skeletons[url], skeletons[other]) >= SIMILAR]
        for url in samples
    )
    return max(clusters, key=len, default=[])


def group(urls: Iterable[str], skeletons: Mapping[str, list[str]]) -> dict[str, str]:
    """URL → 型の名前。``skeletons`` は開いたページだけにある。"""
    shapes = {url: shape(url) for url in urls}
    result: dict[str, str] = {}

    def collapse(members: list[str], siblings: int = MIN_SIBLINGS) -> bool:
        distinct = {shapes[url] for url in members}
        # 同じ形のページは 1 件だけを見る。何件も数えると、その形だけで「似ている」と決まってしまう
        samples = list({shapes[url]: url for url in members if url in skeletons}.values())
        if len(distinct) < siblings or len(samples) < MIN_SAMPLES:
            return False
        alike = _alike(samples, skeletons)
        if len(alike) < len(samples) * DOMINANT:
            return False
        others = {shapes[url] for url in samples} - {shapes[url] for url in alike}
        common = os.path.commonprefix(sorted(distinct))
        label = common[: common.rindex("/") + 1] + "*"
        result.update({url: shapes[url] if shapes[url] in others else label for url in members})
        return True

    def walk(prefix: str, members: list[str]) -> None:
        """``prefix`` は ``/`` で終わる。広い範囲から順に、まとめられるかを見る。"""
        below = [url for url in members if shapes[url] != prefix]
        if prefix != "/" and collapse(below):
            members = [url for url in members if url not in result]
        children: dict[str, list[str]] = defaultdict(list)
        leaves = []
        for url in members:
            if url in result:
                continue
            path = shapes[url].split("?")[0]
            head, slash, _ = path[len(prefix) :].partition("/")
            if slash:
                children[head].append(url)
            else:
                leaves.append(url)
        # 末尾が / の子（/posts/a/）は、名前だけが違う葉として並べて見る
        single = [
            url
            for group_ in children.values()
            for url in group_
            if (path := shapes[url].split("?")[0]).endswith("/")
            and path.count("/") == prefix.count("/") + 1
        ]
        if prefix == "/" or len(leaves) + len(single) < len(below):
            collapse(
                [url for url in [*leaves, *single] if shapes[url] != prefix],
                MIN_TOP_SIBLINGS if prefix == "/" else MIN_SIBLINGS,
            )
        for url in leaves:
            result.setdefault(url, shapes[url])
        for head, group_ in children.items():
            rest = [url for url in group_ if url not in result]
            if rest:
                walk(f"{prefix}{head}/", rest)

    by_origin: dict[str, list[str]] = defaultdict(list)
    for url in shapes:
        by_origin[urlsplit(url).netloc].append(url)
    for members in by_origin.values():
        walk("/", members)
    return result
