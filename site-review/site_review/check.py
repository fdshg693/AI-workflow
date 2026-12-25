"""挙がった指摘を、別のセッションが画像と事実で確かめる。

事実に反するものを外し、同じ原因のものをまとめ、重さを付け直す。外したものは理由と一緒にレポートに残す。
番号の抜けや、画像の実在はプログラムが確かめる。使えない答えなら、確かめる前の指摘をそのまま使う。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from site_review import facts
from site_review.ai import Ai, CallFailed, OutputError, text_of
from site_review.design import SEVERITIES, place
from site_review.material import Material

WALK_PARTS = 3  # 歩いて見つけた指摘は、場所の記録が無いので、画面の画像を続けて見せる


def _images(mat: Material, findings: list[dict]) -> dict[str, Path]:
    images = {}
    for finding in findings:
        view, number = finding["image"].removesuffix(".jpg").split("-")[1:]
        limit = int(number) if finding["top"] is not None else WALK_PARTS
        shots = mat.shots(finding["page"], view, limit)
        images |= {p.name: p for p in shots if finding["top"] is None or p.name == finding["image"]}
    return images


def task(mat: Material, findings: list[dict], images: dict[str, Path]) -> str:
    lines = ["# 指摘", ""]
    for number, f in enumerate(findings, 1):
        where = f"`{f['image']}`"
        if f["top"] is not None:
            where += f" の {f['top']}〜{f['bottom']}%"
        lines += [
            f"## 指摘 {number}（{f['kind']}、{f['severity']}）",
            "",
            f"- 画面: {f['page']}「{mat.name(f['page'])}」。根拠: {where}",
            f"- 問題: {f['problem']}",
            f"- 困る人: {f['who']}",
            f"- 直し方: {f['fix']}",
        ]
        if f["quote"]:
            missing = "（この文字は、画面の記録には見つからない）" if f["quoted"] is False else ""
            lines.append(f"- 写した文字: 「{f['quote']}」{missing}")
        if f["kind"] == "事実":
            lines.append("- プログラムが確かめた事実なので、外せない")
        lines.append("")
    lines += ["# 画面ごとに測った事実", ""]
    for id_ in dict.fromkeys(f["page"] for f in findings):
        texts = facts.errors(mat, id_)
        for view in facts.VIEWS:
            if mat.parts(id_, view):
                texts += facts.lines(mat, id_, view, len(mat.parts(id_, view)))
        lines += [
            f"## 画面 {id_}「{mat.name(id_)}」",
            "",
            *facts.bullets(texts or ["特に無い"]),
            "",
        ]
    lines += ["# 画像", "", *[f"- `{name}`" for name in images]]
    return "\n".join(lines) + "\n"


def _merge(item: Any, findings: list[dict], images: dict[str, Path]) -> tuple[list[int], dict]:
    numbers = item.get("from") if isinstance(item, dict) else None
    if not isinstance(numbers, list) or not numbers or any(type(n) is not int for n in numbers):
        raise OutputError("from は、指摘の番号の配列にしてください")
    if any(not 1 <= n <= len(findings) for n in numbers):
        raise OutputError(f"from の番号は 1 から {len(findings)} にしてください")
    sources = [findings[n - 1] for n in numbers]
    lead = sources[0]
    image = text_of(item, "image")
    page = image.split("-")[0]
    if image not in images or page not in {f["page"] for f in sources}:
        raise OutputError(f"指摘 {numbers} の根拠に、画像 {image} は使えません")
    severity = text_of(item, "severity")
    if severity not in SEVERITIES:
        raise OutputError(f"severity は {' / '.join(SEVERITIES)} のどれかにしてください")
    top, bottom = place(item)
    same = next((f for f in sources if f["image"] == image), None)
    return numbers, lead | {key: text_of(item, key) for key in ("problem", "who", "fix")} | {
        "severity": severity,
        "image": image,
        "page": page,
        "top": top,
        "bottom": bottom,
        "quote": same["quote"] if same else "",
        "quoted": same["quoted"] if same else None,
        "goals": sorted({goal for f in sources for goal in f["goals"]}),
        "also": [p for p in dict.fromkeys(f["page"] for f in sources) if p != page],
        "before": [f["problem"] for f in sources],
    }


def parse(data: Any, findings: list[dict], images: dict[str, Path]) -> dict:
    results = data.get("findings") if isinstance(data, dict) else None
    dropped = data.get("dropped") if isinstance(data, dict) else None
    if not isinstance(results, list) or not isinstance(dropped, list):
        raise OutputError("findings と dropped は配列にしてください")
    kept, removed, used = [], [], []
    for item in results:
        numbers, finding = _merge(item, findings, images)
        used += numbers
        kept.append(finding)
    for item in dropped:
        number, reason = item.get("no") if isinstance(item, dict) else None, text_of(item, "reason")
        if type(number) is not int or not 1 <= number <= len(findings):
            raise OutputError(f"dropped の no は 1 から {len(findings)} の番号にしてください")
        if findings[number - 1]["kind"] == "事実":
            raise OutputError(f"指摘 {number} は確かめた事実なので、外せません")
        used.append(number)
        removed.append(findings[number - 1] | {"reason": reason})
    if sorted(used) != list(range(1, len(findings) + 1)):
        raise OutputError(
            f"1 から {len(findings)} の指摘を、findings の from か dropped に 1 回ずつ入れてください。"
            f"入っていた番号: {sorted(used)}"
        )
    return {"findings": kept, "dropped": removed}


def check(ai: Ai, mat: Material, findings: list[dict]) -> dict:
    """確かめた結果。``done`` が偽なら、``findings`` は確かめる前のまま。"""
    if not findings:
        return {"done": True, "note": "", "findings": [], "dropped": []}
    images = _images(mat, findings)
    try:
        answer = ai.ask(
            "checker",
            task(mat, findings, images),
            images,
            lambda data: parse(data, findings, images),
        )
    except CallFailed as exc:
        return {"done": False, "note": str(exc), "findings": findings, "dropped": []}
    return {"done": True, "note": "", **answer}
