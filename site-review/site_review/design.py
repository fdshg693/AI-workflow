"""代表の画面のデザインを見る。似た画面は 1 枚だけを見せ、指摘は根拠の場所が実在するかを確かめる。"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from site_review import facts
from site_review.ai import Ai, CallFailed, OutputError, text_of
from site_review.material import Material

BATCH = 2  # 1 回に見せる画面の数。多いほど、そろい方を比べられるが、費用が増える
PARTS = 2  # 1 つの幅で見せる画像の数
MAX_FINDINGS = 6
SEVERITIES = ("high", "medium", "low")


def task(
    mat: Material, batch: dict[str, dict[str, int]], seen: list[str], tastes: list[str]
) -> str:
    """``batch`` は画面の番号 → 幅 → 見せる画像の数。"""
    lines = []
    for id_, views in batch.items():
        page = mat.page(id_)
        lines += [f"# 画面 {id_}「{mat.name(id_)}」", "", f"- タイトル: {page['title']}"]
        measured = facts.errors(mat, id_)
        for view, count in views.items():
            files = "、".join(f"`{id_}-{view}-{n}.jpg`" for n in range(1, count + 1))
            rest = "。続きは見せていない" if len(mat.parts(id_, view)) > count else ""
            lines.append(
                f"- {facts.VIEWS[view]}: {files}（上から順。"
                f"全体の高さ {page['views'][view]['height']}px{rest}）"
            )
            measured += facts.lines(mat, id_, view, count)
        lines += ["", "測った事実:", "", *facts.bullets(measured or ["特に無い"]), ""]
    lines += ["# すでに挙がった指摘", ""]
    lines += [f"- {text}" for text in seen] or ["無い。"]
    lines += taste_lines(tastes)
    return "\n".join(lines) + "\n"


def taste_lines(tastes: list[str]) -> list[str]:
    if not tastes:
        return []
    head = "持ち主が「好みの問題」と判断した指摘。今の形を、わざと選んでいる。"
    return ["", "# このサイトの好み", "", head, "", *[f"- {text}" for text in tastes]]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _quoted(mat: Material, id_: str, quote: str) -> bool | None:
    """写した文字が、その画面の記録にあるか。画像の中の文字などは記録に無いので、外さずに印だけ付ける。"""
    if not (quote := _squash(quote)):
        return None
    page = mat.page(id_)
    texts = [page["text"], page["title"], *page["states"], *(x["text"] for x in page["links"])]
    return quote in _squash("\n".join(texts))


def place(item: dict) -> tuple[float | None, float | None]:
    """画像の中の場所。決められないときは、両方とも None。"""
    top, bottom = item.get("top"), item.get("bottom")
    if top is None and bottom is None:
        return None, None
    if any(type(v) not in (int, float) for v in (top, bottom)) or not 0 <= top < bottom <= 100:
        raise OutputError("top と bottom は、0 から 100 の数で、top を小さくしてください")
    return top, bottom


def parse(data: Any, mat: Material, batch: dict[str, dict[str, int]]) -> dict:
    if not isinstance(data, dict):
        raise OutputError("全体をオブジェクトにしてください")
    findings, good = data.get("findings"), data.get("good")
    if not isinstance(findings, list) or not isinstance(good, list):
        raise OutputError("findings と good は配列にしてください")
    if len(findings) > MAX_FINDINGS:
        raise OutputError(f"findings は {MAX_FINDINGS} 件までにしてください")
    result = {"findings": [], "good": []}
    for item in findings:
        finding = {k: text_of(item, k) for k in ("page", "image", "problem", "who", "fix")}
        finding |= {"severity": text_of(item, "severity"), "quote": text_of(item, "quote", True)}
        id_ = finding["page"]
        images = {
            f"{id_}-{view}-{n}.jpg"
            for view, count in batch.get(id_, {}).items()
            for n in range(1, count + 1)
        }
        if finding["image"] not in images:
            raise OutputError(f"画面 {id_} に、画像 {finding['image']} はありません")
        if finding["severity"] not in SEVERITIES:
            raise OutputError(f"severity は {' / '.join(SEVERITIES)} のどれかにしてください")
        top, bottom = place(item)
        if top is None:
            raise OutputError("top と bottom を書いてください")
        finding |= {"top": top, "bottom": bottom, "quoted": _quoted(mat, id_, finding["quote"])}
        result["findings"].append(finding)
    for item in good:
        point = {key: text_of(item, key) for key in ("page", "text")}
        if point["page"] not in batch:
            raise OutputError(f"good に、見せていない画面があります: {point['page']}")
        result["good"].append(point)
    return result


def look(
    ai: Ai,
    mat: Material,
    ids: list[str],
    record: dict,
    save: Callable[[], None],
    misses: list[str],
    tastes: list[str],
) -> None:
    """``misses`` は、持ち主が前に「外れ」と判断した指摘。もう挙げさせない。"""
    for begin in range(0, len(ids), BATCH):
        images, batch = {}, {}
        for id_ in ids[begin : begin + BATCH]:
            batch[id_] = {}
            for view in facts.VIEWS:
                if shots := mat.shots(id_, view, PARTS):
                    images |= {path.name: path for path in shots}
                    batch[id_][view] = len(shots)
        try:
            answer = ai.ask(
                "design",
                task(mat, batch, [*misses, *(f["problem"] for f in record["findings"])], tastes),
                images,
                lambda data, batch=batch: parse(data, mat, batch),
            )
        except CallFailed as exc:
            record["failed"].append({"pages": list(batch), "reason": str(exc)})
        else:
            record["pages"] |= batch
            record["findings"] += answer["findings"]
            record["good"] += answer["good"]
        save()
