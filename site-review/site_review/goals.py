"""訪問者の目的を決める。達成とみなす画面は、記録に実在し、入口から歩いて着けるものに限る。"""

from __future__ import annotations

from typing import Any

from site_review.ai import Ai, OutputError, text_of
from site_review.material import Material

MAX_LISTED = 80  # 一覧に載せる画面の数


def task(mat: Material, wanted: tuple[str, ...], limit: int, past: list[str]) -> str:
    lines = [
        "# 画面の一覧",
        "",
        "番号、名前、入口からの移動の回数、見出し。",
        "",
    ]
    pages = mat.summary["pages"]
    ids = sorted(mat.urls, key=lambda i: (pages[mat.urls[i]]["depth"] is None, i))
    for id_ in ids[:MAX_LISTED]:
        page = pages[mat.urls[id_]]
        headings = " / ".join(h["text"] for h in page["headings"][:6] if h["text"])
        depth = "入口" if page["depth"] == 0 else f"{page['depth']} 回"
        lines.append(f"- {id_}「{mat.name(id_)}」（{depth}）{headings or page['title']}")
    similar = [g for g in mat.summary["groups"] if len(g["urls"]) > g["opened"]]
    if similar:
        lines += ["", "次の画面には、同じ形の画面がほかにもある。上の一覧にあるのは見本だけ。", ""]
        for group in similar:
            if shown := [mat.ids[u] for u in group["urls"] if u in mat.ids]:
                lines.append(f"- {'、'.join(shown)} と同じ形: 全部で {len(group['urls'])} 件")
    lines += ["", "入口の画面は `screen-1.jpg`。", "", "# 決める数", ""]
    lines.append(f"目的は、全部で {limit} 件まで。似た目的しか残らなければ、少なくてよい。")
    if past:
        lines += [
            "",
            "# 前の評価で確かめた目的",
            "",
            "自分で決める目的は、これと言い換えただけのものにしない。まだ確かめていない画面や、"
            "別の訪問者の目的を選ぶ。",
            "",
            *(f"- {goal}" for goal in past),
        ]
    if wanted:
        lines += [
            "",
            "# サイトの持ち主が決めた目的",
            "",
            "次を先頭に、同じ順番で、言葉を変えずに `goal` に入れる。果たせる画面が一覧に無ければ、"
            "`success` を空にする。残りの数だけ、自分で決めた目的を足す。",
            "",
            *(f"- {goal}" for goal in wanted),
        ]
    return "\n".join(lines) + "\n"


def parse(data: Any, mat: Material, wanted: tuple[str, ...], limit: int) -> list[dict]:
    raw = data.get("goals") if isinstance(data, dict) else None
    if not isinstance(raw, list) or not raw:
        raise OutputError("goals は 1 件以上の配列にしてください")
    if len(raw) > limit:
        raise OutputError(f"goals は {limit} 件までにしてください")
    goals = []
    for index, item in enumerate(raw):
        goal = {key: text_of(item, key) for key in ("visitor", "goal", "why")}
        success = item.get("success")
        if not isinstance(success, list) or (not success and index >= len(wanted)):
            raise OutputError(f"「{goal['goal']}」の success に、画面の番号を入れてください")
        if unknown := [s for s in success if s not in mat.urls]:
            raise OutputError(f"success に、一覧に無い番号があります: {unknown}")
        goals.append(goal | {"success": success})
    if [g["goal"] for g in goals[: len(wanted)]] != list(wanted):
        raise OutputError("サイトの持ち主が決めた目的を、先頭に同じ順番・同じ言葉で入れてください")
    return goals


def decide(
    ai: Ai, mat: Material, wanted: tuple[str, ...], limit: int, past: list[str]
) -> tuple[list, list]:
    """歩ける目的と、外した目的（理由つき）。"""
    wanted = tuple(dict.fromkeys(goal.strip() for goal in wanted))
    limit = max(limit, len(wanted))
    first = mat.ids[mat.start]
    images = {"screen-1.jpg": mat.shots(first, "desktop", 1)[0]}
    answer = ai.ask(
        "goals",
        task(mat, wanted, limit, past),
        images,
        lambda data: parse(data, mat, wanted, limit),
    )
    goals, dropped = [], []
    for goal in answer:
        path = mat.shortest(set(goal["success"]))
        if not goal["success"]:
            dropped.append(goal | {"dropped": "果たせる画面が、開いた画面の中に見つかりません"})
        elif path is None:
            dropped.append(goal | {"dropped": "入口からリンクをたどって着けません"})
        elif len(path) == 1:
            dropped.append(goal | {"dropped": "入口の画面だけで済むので、移動を確かめられません"})
        else:
            goals.append(goal | {"shortest": path})
    return goals, dropped
