"""歩いた記録とデザインの指摘を、番号つきの 1 つの一覧にまとめる。"""

from __future__ import annotations

from site_review.material import Material
from site_review.walk import moves

ORDER = {"high": 0, "medium": 1, "low": 2}
TOP = 5


def _from_walks(mat: Material, walks: list[dict]) -> list[dict]:
    """迷った所を 1 件ずつ。迷ったと言わずに失敗したときは、その失敗を 1 件にする。"""
    result = []
    for number, walk in enumerate(walks, 1):
        goal, outcome = walk["goal"], walk["outcome"]
        if outcome in ("", "failed"):
            continue
        base = {
            "kind": "移動",
            "goals": [number],
            "who": f"「{goal['goal']}」をしに来た{goal['visitor']}",
            "top": None,
            "bottom": None,
            "quote": "",
            "quoted": None,
        }
        lost = outcome != "reached"
        detour = moves(walk) > len(goal["shortest"]) - 1
        confused = [step for step in walk["steps"] if step["confusion"]]
        for step in confused:
            result.append(
                base
                | {
                    # 着いた画面で困ったのは、道に迷ったのではなく、説明が足りない
                    "kind": "説明" if step["page"] in goal["success"] else "移動",
                    "page": step["page"],
                    "image": f"{step['page']}-desktop-1.jpg",
                    "problem": step["confusion"]["what"],
                    "fix": step["confusion"]["better"],
                    "severity": "high" if lost else "medium" if detour else "low",
                }
            )
        last = walk["steps"][-1]
        target = f"「{mat.name(goal['shortest'][-1])}」"
        if outcome == "wrong_end":
            problem = f"「{mat.name(last['page'])}」で目的を果たせたと判断した。想定は{target}"
            fix = (
                "2 つの画面の役割の違いが、見出しや案内で分かるかを確かめる。"
                "この画面でも果たせるなら、目的の決め方の誤りで、サイトの問題ではない"
            )
        elif lost and not confused:
            problem = f"{len(walk['steps'])} 回画面を見ても、{target}に着けなかった"
            fix = "下の道のりを見て、最短の道のリンクが選ばれなかった理由を確かめる"
        else:
            continue
        result.append(
            base
            | {
                "page": last["page"],
                "image": f"{last['page']}-desktop-1.jpg",
                "problem": problem,
                "fix": fix,
                "severity": "medium" if outcome == "wrong_end" else "high",
            }
        )
    return result


def _broken(mat: Material) -> list[dict]:
    """壊れたリンクは、AI に頼らず 1 件にまとめる。"""
    broken = [b for b in mat.summary["broken"] if any(u in mat.ids for u in b["from"])]
    if not broken:
        return []
    id_ = next(mat.ids[u] for u in broken[0]["from"] if u in mat.ids)
    urls = {b["url"] for b in broken}
    texts = dict.fromkeys(
        link["text"]
        for page in mat.summary["pages"].values()
        for link in page["links"]
        if link["to"] in urls and link["text"]
    )
    names = "、".join(f"「{text}」" for text in list(texts)[:3])
    return [
        {
            "kind": "事実",
            "goals": [],
            "page": id_,
            "image": f"{id_}-desktop-1.jpg",
            "top": None,
            "bottom": None,
            "quote": "",
            "quoted": None,
            "problem": f"開けないページへのリンクが {len(broken)} 件ある"
            + (f"（{names}{'など' if len(texts) > 3 else ''}）" if names else ""),
            "who": "そのリンクを押した人",
            "fix": "リンク先を直すか、リンクを外す。一覧は下の地図の「壊れたリンク」にある",
            "severity": "medium",
        }
    ]


def collect(mat: Material, state: dict) -> list[dict]:
    """重い順に並べる。"""
    design = [f | {"kind": "デザイン", "goals": []} for f in state["design"]["findings"]]
    every = [*_from_walks(mat, state["walks"]), *_broken(mat), *design]
    return sorted(every, key=lambda f: ORDER[f["severity"]])


def number(findings: list[dict]) -> list[dict]:
    """重さの順に番号を振る。同じ重さの中では、渡された順（確かめた役が決めた順）のまま。"""
    ranked = sorted(findings, key=lambda f: ORDER[f["severity"]])
    return [f | {"no": n} for n, f in enumerate(ranked, 1)]


def headline(mat: Material, state: dict) -> list[str]:
    """3 行の要約。"""
    summary, walks = mat.summary, [w for w in state["walks"] if w["outcome"] not in ("", "failed")]
    lines = [
        f"{summary['found']} ページ、{len(summary['groups'])} 種類の画面を見つけ、"
        f"{len(mat.urls)} ページの画像を評価の対象にしました。"
    ]
    if walks:
        reached = [w for w in walks if w["outcome"] == "reached"]
        direct = [w for w in reached if moves(w) <= len(w["goal"]["shortest"]) - 1]
        lines.append(
            f"移動: 訪問者の目的 {len(walks)} 件のうち {len(reached)} 件を達成し、"
            f"{len(direct)} 件は最短の道でした。"
        )
    else:
        lines.append("移動: 確かめられた目的はありません。")
    findings = state["findings"]
    if findings:
        heavy = sum(f["severity"] == "high" for f in findings)
        lines.append(f"指摘は {len(findings)} 件で、重いものは {heavy} 件です。")
    else:
        lines.append("指摘はありません。")
    return lines
