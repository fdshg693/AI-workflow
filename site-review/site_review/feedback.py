"""レポートの指摘への、ユーザーの判断を残す。

評価のフォルダの ``feedback.json`` に、指摘の番号ごとの判断と、全体への感想を書く。
番号は評価 1 回ごとに振り直すので、評価のフォルダと切り離さない。
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from site_review.store import Site, StoreError, read_json, write_json

VERDICTS = {"hit": "当たり", "miss": "外れ", "taste": "好みの問題"}
_NAMES = {name: key for key, name in VERDICTS.items()} | {"好み": "taste"}


class FeedbackError(RuntimeError):
    pass


def parse(text: str) -> tuple[int, str, str]:
    """``3=当たり`` か ``5=外れ: 理由`` を、番号・判断・理由に分ける。"""
    match = re.fullmatch(r"\s*(\d+)\s*[=＝]\s*([^:：]+?)\s*(?:[:：]\s*(.*?)\s*)?", text, re.S)
    if not match or match[2] not in _NAMES:
        raise FeedbackError(
            f"判断を読めません: {text}\n"
            f"「3=当たり」か「5=外れ: 理由」の形で書いてください（{'・'.join(VERDICTS.values())}）"
        )
    return int(match[1]), _NAMES[match[2]], match[3] or ""


def find(site: Site, review_id: str | None) -> Path:
    """評価のフォルダ。指定が無ければ、レポートまで出た最後の評価。"""
    homes = {p.parent.name: p.parent for p in (site.home / "reviews").glob("*/report.html")}
    if not homes:
        raise FeedbackError(f"レポートがありません: {site.home}")
    home = homes.get(review_id or max(homes))
    if not home:
        raise FeedbackError(f"評価がありません: {review_id}\nあるもの: {', '.join(sorted(homes))}")
    return home


def load(home: Path) -> dict:
    path = home / "feedback.json"
    data = read_json(path) if path.is_file() else {"verdicts": {}, "notes": []}
    if not isinstance(data.get("verdicts"), dict) or not isinstance(data.get("notes"), list):
        raise StoreError(f"記録の形式が違います: {path}")
    return data


def check(home: Path, verdicts: list[str], notes: list[str]) -> list[tuple[int, str, str]]:
    known = {f["no"] for f in read_json(home / "review.json")["findings"]}
    parsed = [parse(text) for text in verdicts]
    numbers = [no for no, _, _ in parsed]
    if unknown := sorted(set(numbers) - known):
        raise FeedbackError(f"この評価に無い番号です: {', '.join(map(str, unknown))}")
    if len(numbers) != len(set(numbers)):
        raise FeedbackError("同じ番号が 2 回あります")
    if any(not note.strip() for note in notes):
        raise FeedbackError("--note が空です")
    return parsed


def add(home: Path, verdicts: list[str], notes: list[str]) -> None:
    """全部を確かめてから書く。同じ番号は、あとの判断で置き換える。"""
    parsed = check(home, verdicts, notes)
    data, now = load(home), datetime.now().isoformat(timespec="seconds")
    for no, verdict, reason in parsed:
        data["verdicts"][str(no)] = {"verdict": verdict, "reason": reason, "at": now}
    data["notes"] += [{"text": note.strip(), "at": now} for note in notes]
    write_json(home / "feedback.json", data)


def lines(home: Path) -> list[str]:
    """今までの判断の一覧。まだの指摘も出す。"""
    data = load(home)
    result = []
    for finding in read_json(home / "review.json")["findings"]:
        given = data["verdicts"].get(str(finding["no"]))
        mark = VERDICTS[given["verdict"]] if given else "まだ"
        reason = f"（{given['reason']}）" if given and given["reason"] else ""
        result.append(f"{finding['no']}. [{mark}] {finding['problem']}{reason}")
    return result + [f"感想: {note['text']}" for note in data["notes"]]
