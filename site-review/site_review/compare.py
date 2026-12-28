"""開いた画面の文章を見比べ、食い違いを見つける。

``design`` が 1 回に見るのは 2 画面までなので、離れた画面の食い違いは見つけられない。ここでは画像を使わず、
文章だけを一度に渡す。写した文章がその画面の記録にあることは、プログラムが確かめる。
"""

from __future__ import annotations

from typing import Any

from site_review.ai import Ai, CallFailed, OutputError, text_of
from site_review.design import SEVERITIES, squash, taste_lines
from site_review.material import Material

KIND = "食い違い"
MAX_FINDINGS = 8
PAGE = 6000  # 1 画面の文字数。これを超えた分は見せない
TOTAL = 80000


def shown(mat: Material) -> tuple[dict[str, str], list[str]]:
    """画面の番号 → 見せる文章と、全部は見せなかった画面。入口に近い順に、合計の上限まで。"""
    pages = mat.summary["pages"]
    ids = sorted(mat.urls, key=lambda i: (pages[mat.urls[i]]["depth"] is None, i))
    texts, cut, total = {}, [], 0
    for id_ in ids:
        whole = mat.page(id_)["text"]
        text = whole[: min(PAGE, TOTAL - total)]
        if len(text) < len(whole):
            cut.append(id_)
        if text.strip():
            texts[id_] = text
            total += len(text)
    return texts, cut


def task(mat: Material, texts: dict[str, str], misses: list[str], tastes: list[str]) -> str:
    lines = ["# 画面の文章", ""]
    for id_, text in texts.items():
        lines += [f"## 画面 {id_}「{mat.name(id_)}」", "", text, ""]
    lines += ["# すでに挙がった指摘", "", *([f"- {text}" for text in misses] or ["無い。"])]
    return "\n".join([*lines, *taste_lines(tastes)]) + "\n"


def parse(data: Any, texts: dict[str, str]) -> list[dict]:
    raw = data.get("findings") if isinstance(data, dict) else None
    if not isinstance(raw, list) or len(raw) > MAX_FINDINGS:
        raise OutputError(f"findings は {MAX_FINDINGS} 件までの配列にしてください")
    result = []
    for item in raw:
        finding = {key: text_of(item, key) for key in ("problem", "who", "fix", "severity")}
        if finding["severity"] not in SEVERITIES:
            raise OutputError(f"severity は {' / '.join(SEVERITIES)} のどれかにしてください")
        quotes = item.get("quotes")
        if not isinstance(quotes, list) or len(quotes) < 2:
            raise OutputError("quotes に、食い違う文章を 2 つ以上入れてください")
        quotes = [{key: text_of(quote, key) for key in ("page", "text")} for quote in quotes]
        for quote in quotes:
            if squash(quote["text"]) not in squash(texts.get(quote["page"], "")):
                raise OutputError(f"画面 {quote['page']} に、「{quote['text']}」はありません")
        pages = list(dict.fromkeys(quote["page"] for quote in quotes))
        result.append(finding | {"quotes": quotes, "page": pages[0], "also": pages[1:]})
    return result


def compare(ai: Ai, mat: Material, record: dict, misses: list[str], tastes: list[str]) -> None:
    texts, record["cut"] = shown(mat)
    try:
        record["findings"] = ai.ask(
            "compare", task(mat, texts, misses, tastes), {}, lambda data: parse(data, texts)
        )
        record["done"] = True
    except CallFailed as exc:
        record["note"] = str(exc)
