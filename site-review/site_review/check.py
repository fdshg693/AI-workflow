"""挙がった指摘を、別のセッションが画像と事実で確かめる。

事実に反するものを外し、同じ原因のものをまとめ、重さを付け直す。外したものは理由と一緒にレポートに残す。
前の評価までの指摘と同じかどうかと、前の指摘がまだ残っているかも、ここで決める。
番号の抜けや、画像の実在はプログラムが確かめる。使えない答えなら、確かめる前の指摘をそのまま使う。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from site_review import facts
from site_review.ai import Ai, CallFailed, OutputError, text_of
from site_review.design import SEVERITIES, place, taste_lines
from site_review.ledger import Ledger, path_of
from site_review.material import Material

WALK_PARTS = 3  # 歩いて見つけた指摘は、場所の記録が無いので、画面の画像を続けて見せる


ALSO_PARTS = 2  # 前の指摘が「ほかにも」と挙げた画面で見せる画像
STATES = ("there", "gone", "unsure")


def _old_images(mat: Material, item: dict) -> dict[str, Path]:
    """残っているかを確かめる画像。前に写っていた所と、その前後。ほかの画面は上のほうだけ。"""
    view, number = item["image"].removesuffix(".jpg").split("-")[1:]
    images = {}
    for index, id_ in enumerate(item["pages"]):
        near = {1, int(number) - 1, int(number), int(number) + 1}
        wanted = set(range(1, ALSO_PARTS + 1)) if index else near
        shots = mat.shots(id_, view, max(wanted))
        images |= {p.name: p for n, p in enumerate(shots, 1) if n in wanted}
    return images


def _images(mat: Material, findings: list[dict]) -> dict[str, Path]:
    images = {}
    for finding in findings:
        view, number = finding["image"].removesuffix(".jpg").split("-")[1:]
        limit = int(number) if finding["top"] is not None else WALK_PARTS
        shots = mat.shots(finding["page"], view, limit)
        images |= {p.name: p for p in shots if finding["top"] is None or p.name == finding["image"]}
        for id_ in finding.get("also", []):  # 食い違いの、もう片方の画面
            images |= {p.name: p for p in mat.shots(id_, view, WALK_PARTS)}
    return images


def _old_lines(
    mat: Material, known: list[dict], olds: dict[str, dict[str, Path]], numbers: dict[str, int]
) -> list[str]:
    lines = ["# 前の評価までの指摘", ""]
    for item in known:
        names = "、".join(f"{id_}「{mat.name(id_)}」" for id_ in item["pages"])
        lines += [
            f"## {item['id']}（{item['kind']}、{item['severity']}）",
            "",
            f"- 画面: {names or '今回は開いていない'}",
            f"- 画面の種類: {'、'.join(str(numbers[label]) for label in item['types'])}",
            f"- 問題: {item['problem']}",
        ]
        if item["quotes"]:
            now = " / ".join(
                f"{q['page']}「{q['text']}」（{'今もある' if q['now'] else '今は無い'}）"
                for q in item["quotes"]
            )
            lines.append(f"- 前に食い違っていた文: {now}")
        if item["ask"]:
            shown = "、".join(f"`{name}`" for name in olds[item["id"]])
            lines.append(f"- **残っているかを確かめる。** 見る画像: {shown}")
        lines.append("")
    return lines if known else [*lines, "無い。", ""]


def task(
    mat: Material,
    findings: list[dict],
    images: dict[str, Path],
    known: list[dict],
    olds: dict[str, dict[str, Path]],
    tastes: list[str],
    type_of: Callable[[str], str],
) -> str:
    # 種類の名前はパスの形なので、番号に置き換えて見せる
    labels = [type_of(f["page"]) for f in findings] + [t for item in known for t in item["types"]]
    numbers = {label: n for n, label in enumerate(dict.fromkeys(labels), 1)}
    lines = ["# 指摘", "", *([] if findings else ["無い。", ""])]
    for number, f in enumerate(findings, 1):
        where = f"`{f['image']}`"
        if f["top"] is not None:
            where += f" の {f['top']}〜{f['bottom']}%"
        lines += [
            f"## 指摘 {number}（{f['kind']}、{f['severity']}）",
            "",
            f"- 画面: {f['page']}「{mat.name(f['page'])}」。根拠: {where}",
            f"- 画面の種類: {numbers[type_of(f['page'])]}",
            f"- 問題: {f['problem']}",
            f"- 困る人: {f['who']}",
            f"- 直し方: {f['fix']}",
        ]
        if f["quote"]:
            missing = "（この文字は、画面の記録には見つからない）" if f["quoted"] is False else ""
            lines.append(f"- 写した文字: 「{f['quote']}」{missing}")
        if f.get("quotes"):
            said = " / ".join(f"{q['page']}「{q['text']}」" for q in f["quotes"])
            lines.append(f"- 画面の文章にあると、プログラムが確かめた文: {said}")
        if f["kind"] == "事実":
            lines.append("- プログラムが確かめた事実なので、外せない")
        lines.append("")
    lines += _old_lines(mat, known, olds, numbers)
    lines += ["# 画面ごとに測った事実", ""]
    asked = [id_ for item in known if item["ask"] for id_ in item["pages"]]
    for id_ in dict.fromkeys([*(f["page"] for f in findings), *asked]):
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
    lines += ["# 画像", "", *[f"- `{name}`" for name in images], *taste_lines(tastes)]
    return "\n".join(lines) + "\n"


def _same_as(item: dict, known: list[dict]) -> list[str]:
    """台帳の番号。実在することを確かめる。"""
    ids = item.get("same_as", [])
    if not isinstance(ids, list) or any(not isinstance(id_, str) for id_ in ids):
        raise OutputError('same_as は、前の指摘の番号の配列にしてください（例: ["K3"]）')
    if unknown := [id_ for id_ in ids if id_ not in {k["id"] for k in known}]:
        raise OutputError(f"same_as に、前の評価までの指摘に無い番号があります: {unknown}")
    return list(dict.fromkeys(ids))


def _merge(
    item: Any,
    findings: list[dict],
    images: dict[str, Path],
    known: list[dict],
) -> tuple[list[int], dict]:
    numbers = item.get("from") if isinstance(item, dict) else None
    if not isinstance(numbers, list) or not numbers or any(type(n) is not int for n in numbers):
        raise OutputError("from は、指摘の番号の配列にしてください")
    if any(not 1 <= n <= len(findings) for n in numbers):
        raise OutputError(f"from の番号は 1 から {len(findings)} にしてください")
    sources = [findings[n - 1] for n in numbers]
    lead = sources[0]
    image = text_of(item, "image")
    page = image.split("-")[0]
    if image not in images or page not in {
        p for f in sources for p in (f["page"], *f.get("also", []))
    }:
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
        "also": [
            p
            for p in dict.fromkeys(p for f in sources for p in (f["page"], *f.get("also", [])))
            if p != page
        ],
        "quotes": [quote for f in sources for quote in f.get("quotes", [])],
        "before": [f["problem"] for f in sources],
        "fact": any(f["kind"] == "事実" for f in sources),
        "same_as": _same_as(item, known),
    }


def _duplicates(data: Any, known: list[dict]) -> list[list[str]]:
    """台帳の中で、同じ問題を指しているものの組。"""
    raw = data.get("duplicates", [])
    exist = {item["id"] for item in known}
    if not isinstance(raw, list) or any(not isinstance(group, list) for group in raw):
        raise OutputError('duplicates は、番号の配列の配列にしてください（例: [["K3", "K8"]]）')
    ids = [id_ for group in raw for id_ in group]
    if unknown := [id_ for id_ in ids if not isinstance(id_, str) or id_ not in exist]:
        raise OutputError(f"duplicates に、前の評価までの指摘に無い番号があります: {unknown}")
    if len(ids) != len(set(ids)):
        raise OutputError("duplicates に、同じ番号が 2 回あります")
    return [sorted(group, key=lambda id_: int(id_[1:])) for group in raw if len(group) > 1]


def _old_answers(data: Any, known: list[dict], matched: list[str]) -> dict[str, dict]:
    """残っているかの答え。今回の指摘と同じとしたものは、残っているので答えなくてよい。"""
    raw = data.get("known", [])
    if not isinstance(raw, list):
        raise OutputError("known は配列にしてください")
    wanted = {item["id"] for item in known if item["ask"]}
    answers = {}
    for item in raw:
        id_, state = text_of(item, "id"), text_of(item, "state")
        if id_ not in wanted or id_ in answers:
            raise OutputError(f"known の {id_} は、確かめる指摘に無いか、2 回あります")
        if state not in STATES:
            raise OutputError(f"known の state は {' / '.join(STATES)} のどれかにしてください")
        if id_ in matched and state == "gone":
            raise OutputError(f"{id_} は same_as に書いてあるので、gone にはできません")
        answers[id_] = {"state": state, "reason": text_of(item, "reason")}
    if missing := sorted(wanted - answers.keys() - set(matched)):
        raise OutputError(f"残っているかの答えが known にありません: {', '.join(missing)}")
    return answers


def parse(
    data: Any,
    findings: list[dict],
    images: dict[str, Path],
    known: list[dict],
) -> dict:
    results = data.get("findings") if isinstance(data, dict) else None
    dropped = data.get("dropped") if isinstance(data, dict) else None
    if not isinstance(results, list) or not isinstance(dropped, list):
        raise OutputError("findings と dropped は配列にしてください")
    kept, removed, used = [], [], []
    for item in results:
        numbers, finding = _merge(item, findings, images, known)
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
    groups = _duplicates(data, known)
    lead = {id_: group[0] for group in groups for id_ in group}
    for finding in kept:
        # 台帳の中で同じとされたものは、代表の 1 つとして扱う
        finding["same_as"] = list(dict.fromkeys(lead.get(i, i) for i in finding["same_as"]))
    matched = [id_ for finding in kept for id_ in finding["same_as"]]
    if twice := sorted({id_ for id_ in matched if matched.count(id_) > 1}):
        raise OutputError(
            f"{', '.join(twice)} を、2 つの指摘の same_as に書いています。"
            "同じ指摘なら 1 件にまとめ、別の問題なら、近いほうだけに書いてください"
        )
    matched += [id_ for group in groups if group[0] in matched for id_ in group]
    answers = _old_answers(data, known, matched)
    for group in groups:
        if len({answers[i]["state"] == "gone" for i in group if i in answers}) > 1:
            raise OutputError(f"{', '.join(group)} は同じ指摘なのに、known の答えが食い違います")
    return {"findings": kept, "dropped": removed, "known": answers, "duplicates": groups}


def check(ai: Ai, mat: Material, findings: list[dict], book: Ledger) -> dict:
    """確かめた結果。``done`` が偽なら、``findings`` は確かめる前のまま。"""
    known = book.known(findings)
    if not findings and not known:
        return {
            "done": True,
            "note": "",
            "findings": [],
            "dropped": [],
            "known": {},
            "duplicates": [],
        }
    olds = {item["id"]: _old_images(mat, item) for item in known if item["ask"]}
    images = _images(mat, findings)
    for shots in olds.values():
        images |= shots

    def type_of(id_: str) -> str:
        return book.type_of(path_of(mat.urls[id_]))

    try:
        answer = ai.ask(
            "checker",
            task(mat, findings, images, known, olds, book.judged("taste"), type_of),
            images,
            lambda data: parse(data, findings, images, known),
        )
    except CallFailed as exc:
        return {
            "done": False,
            "note": str(exc),
            "findings": findings,
            "dropped": [],
            "known": {},
            "duplicates": [],
        }
    return {"done": True, "note": "", **answer}
