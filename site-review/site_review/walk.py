"""目的を持って、記録した画面の上を歩く。

歩く AI には地図も URL も見せず、画面の画像とリンクの表示名だけを渡す。選んだリンクの先へ進めるのも、
達成したかを決めるのも、このプログラムがする。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from site_review.ai import Ai, CallFailed, OutputError, text_of
from site_review.material import Choice, Material

REGIONS = {
    "header": "ヘッダー",
    "nav": "メニュー",
    "main": "本文",
    "aside": "横の欄",
    "footer": "フッター",
}
MAX_CHOICES = 300
# 押しても画面が変わらなかったとき、歩く AI に伝えること
NOT_OPENED = {
    "hidden": "この先は見せられない画面だった。元の画面に戻った",
    "unopened": "この先は記録が無く、見られなかった。元の画面に戻った",
    "broken": "ページが見つからないというエラーになった。元の画面に戻った",
    "outside": "別のサイトかファイルだった。元の画面に戻った",
}


def task(goal: dict, choices: list[Choice], trail: list[str], can_back: bool, parts: int) -> str:
    lines = ["# 目的", "", f"{goal['visitor']}として: {goal['goal']}", "", "# 今の画面", ""]
    lines.append(f"`screen-1.jpg`{f' から `screen-{parts}.jpg`' if parts > 1 else ''}。")
    lines += ["", "# これまでの道のり", ""]
    lines += [f"{n}. {line}" for n, line in enumerate(trail, 1)] or ["開いたばかり。"]
    lines += ["", f"前の画面に{'戻れる' if can_back else 'は戻れない（最初の画面）'}。", ""]
    lines += ["# 押せるリンク", "", "番号、表示名、場所、写っている画像。", ""]
    for number, choice in enumerate(choices, 1):
        where = f"screen-{choice.part}" if choice.part else "画像には写っていない"
        text = f"「{choice.text}」" if choice.text else "（文字の無いリンク）"
        lines.append(f"{number}. {text} {REGIONS.get(choice.region, '本文')}、{where}")
    if not choices:
        lines.append("無い。")
    return "\n".join(lines) + "\n"


def parse(data: Any, count: int, can_back: bool) -> dict:
    action = text_of(data, "action")
    if action not in ("link", "back", "done", "give_up"):
        raise OutputError("action は link / back / done / give_up のどれかにしてください")
    link = data.get("link")
    if action == "link" and (type(link) is not int or not 1 <= link <= count):
        raise OutputError(f"link は 1 から {count} の番号にしてください")
    if action == "back" and not can_back:
        raise OutputError("最初の画面なので back は選べません")
    confusion = data.get("confusion")
    if confusion is not None:
        confusion = {key: text_of(confusion, key) for key in ("what", "better")}
    elif action == "give_up":
        raise OutputError("give_up のときは confusion を書いてください")
    return {
        "action": action,
        "link": link if action == "link" else None,
        "reason": text_of(data, "reason"),
        "expected": text_of(data, "expected", empty=True) if action == "link" else "",
        "confusion": confusion,
    }


def walk(ai: Ai, mat: Material, record: dict, max_steps: int, save: Callable[[], None]) -> None:
    """``record`` に 1 歩ずつ書き足す。途中で止まっても、そこまでの道のりが残る。

    outcome: reached（達成）/ wrong_end（違う画面で達成したと思った）/ gave_up / too_long / failed
    / hidden（見せない設定の画面に当たって失敗した。サイトのせいとは言えない）
    """
    _walk(ai, mat, record, max_steps, save)
    if record["outcome"] in ("wrong_end", "gave_up", "too_long"):
        if any(step.get("kind") == "hidden" for step in record["steps"]):
            record["outcome"] = "hidden"
        elif record["outcome"] == "too_long":
            record["passed"] = arrival(record) is not None


def _walk(ai: Ai, mat: Material, record: dict, max_steps: int, save: Callable[[], None]) -> None:
    goal, steps = record["goal"], record["steps"]
    here = mat.ids[mat.start]
    history: list[str] = []
    trail: list[str] = []
    for _ in range(max_steps):
        choices = mat.choices(here)[:MAX_CHOICES]
        shots = mat.shots(here, "desktop")
        images = {f"screen-{n}.jpg": path for n, path in enumerate(shots, 1)}
        text = task(goal, choices, trail, bool(history), len(shots))
        try:
            answer = ai.ask(
                "walker",
                text,
                images,
                lambda data, n=len(choices), back=bool(history): parse(data, n, back),
            )
        except CallFailed as exc:
            record |= {"outcome": "failed", "note": str(exc)}
            return
        step = {"page": here, "name": mat.name(here), **answer}
        steps.append(step)
        if answer["action"] == "done":
            # 目的の画面に着いてから、さらに詳しい画面へ進んで終えてもよい
            record["outcome"] = "wrong_end" if arrival(record) is None else "reached"
        elif answer["action"] == "give_up":
            record["outcome"] = "gave_up"
        if record["outcome"]:
            save()
            return
        title = f"「{mat.name(here)}」の画面で、"
        if answer["action"] == "back":
            here = history.pop()
            trail.append(f"{title}前の画面に戻った。理由: {answer['reason']}")
            step["to"] = here
        else:
            choice = choices[answer["link"] - 1]
            step |= {"text": choice.text, "part": choice.part, "kind": choice.kind}
            line = f"{title}「{choice.text}」を押した。期待: {answer['expected']}"
            if choice.kind == "page":
                history.append(here)
                here = mat.ids[choice.target]
                step["to"] = here
                trail.append(f"{line} → 「{mat.name(here)}」に移った")
            else:
                trail.append(f"{line} → {NOT_OPENED[choice.kind]}")
        save()
    record["outcome"] = "too_long"


def arrival(record: dict) -> int | None:
    """目的の画面に初めて着いたのは、何歩目か（0 から）。"""
    success = record["goal"]["success"]
    return next((n for n, s in enumerate(record["steps"]) if s["page"] in success), None)


def moves(record: dict) -> int:
    """画面が変わった回数。目的の画面に着いていれば、着くまでの回数。最短と比べる。"""
    return sum(1 for step in record["steps"][: arrival(record)] if step.get("to"))
