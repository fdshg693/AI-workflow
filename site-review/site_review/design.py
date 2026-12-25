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


def representatives(mat: Material, goals: list[dict], limit: int) -> tuple[list[str], list[str]]:
    """見る画面と、上限で見なかった画面。入口、目的の画面、そのほか、埋め込みの順に選ぶ。"""
    success = {id_ for goal in goals for id_ in goal["success"]}
    ranked = []
    for order, group in enumerate(mat.summary["groups"]):
        shown = [mat.ids[url] for url in group["urls"] if url in mat.ids]
        if not shown:
            continue
        wanted = [id_ for id_ in shown if id_ in success]
        if mat.start in group["urls"]:
            rank, id_ = 0, mat.ids.get(mat.start, shown[0])
        elif wanted:
            rank, id_ = 1, wanted[0]
        else:
            rank, id_ = 2, shown[0]
        if mat.summary["pages"][mat.urls[id_]]["embedded"]:
            rank = 3
        ranked.append((rank, order, id_))
    ids = [id_ for _, _, id_ in sorted(ranked)]
    return ids[:limit], ids[limit:]


def task(mat: Material, batch: dict[str, dict[str, int]], seen: list[dict]) -> str:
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
    lines += [f"- {finding['problem']}" for finding in seen] or ["無い。"]
    return "\n".join(lines) + "\n"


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


def look(ai: Ai, mat: Material, ids: list[str], record: dict, save: Callable[[], None]) -> None:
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
                task(mat, batch, record["findings"]),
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
