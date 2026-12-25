"""地図の HTML を書き出す。外部のファイルを読まない 1 枚で、画像だけを相対パスで指す。"""

from __future__ import annotations

import json
from pathlib import Path

from site_review.store import Run, Site, write_atomic
from site_review.summary import summarize

TEMPLATE = Path(__file__).parent / "map.html"


def embed(data: dict) -> str:
    """HTML の中に JSON を埋め込む。

    サイトの文字列は信用しない。</script> で抜けられないように < を逃がし、画面では textContent だけを使う。
    """
    text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render(run: Run, images: str) -> str:
    data = summarize(run) | {"images": images}
    return TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", embed(data))


def write_map(site: Site, run: Run) -> Path:
    write_atomic(site.map_file, render(run, f"runs/{run.id}/pages"))
    return site.map_file
