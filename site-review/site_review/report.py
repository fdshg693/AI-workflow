"""レポートの HTML を書き出す。同じフォルダの画像と地図を、相対パスで指す。"""

from __future__ import annotations

from pathlib import Path

from site_review.findings import TOP, headline
from site_review.mapview import embed, render
from site_review.material import Material
from site_review.store import Run, Site, write_atomic
from site_review.walk import arrival, moves

TEMPLATE = Path(__file__).parent / "report.html"


def report_data(mat: Material, state: dict) -> dict:
    summary = mat.summary
    walks = []
    for walk in state["walks"]:
        goal = walk["goal"]
        walks.append(
            walk
            | {
                "moves": moves(walk),
                "arrived": arrival(walk) is not None,
                "least": len(goal["shortest"]) - 1,
                "path": [mat.name(id_) for id_ in goal["shortest"]],
                "numbers": [f["no"] for f in state["findings"] if len(walks) + 1 in f["goals"]],
            }
        )
    design = state["design"]
    buttons = [i for i, url in mat.urls.items() if summary["pages"][url]["states"]]
    hidden = [
        url for url, page in mat.run.pages.items() if page["state"] == "ok" and mat.site.hides(url)
    ]
    return {
        "site": mat.run.start,
        "id": state["id"],
        "run": state["run"],
        "status": state["status"],
        "reason": state["reason"],
        "goals_note": state["goals_note"],
        "headline": headline(mat, state),
        "top": TOP,
        "names": {id_: mat.name(id_) for id_ in mat.urls},
        "urls": mat.urls,
        "findings": state["findings"],
        "good": design["good"],
        "check": state["check"],
        "diff": state["diff"],
        "round": state["round"],
        "walks": walks,
        "dropped": state["dropped"],
        "unseen": {
            "crawl": [w for w in summary["warnings"]],
            "limited": summary["limited"],
            "unopened": len(summary["unopened"]),
            "design_left": design["left"],
            "design_failed": design["failed"],
            "compare": "" if state["compare"]["done"] else state["compare"]["note"],
            "compare_cut": state["compare"]["cut"],
            "design_cut": [
                id_
                for id_, views in design["pages"].items()
                if any(len(mat.parts(id_, view)) > count for view, count in views.items())
            ],
            "buttons": len(buttons),
            "hidden": len(hidden),
            "skipped": len(summary["skipped"]),
        },
        "cost": round(state["cost_usd"], 2),
        "estimated": any(call["estimated"] for call in state["calls"]),
        "calls": len(state["calls"]),
        "models": sorted({call["model"] for call in state["calls"] if call.get("model")}),
        "minutes": round(state["seconds"] / 60, 1),
        "crawl_minutes": round(summary["seconds"] / 60, 1),
    }


def write_report(site: Site, run: Run, mat: Material, state: dict, home: Path) -> Path:
    # あとの巡回で書き換わらないよう、評価に使った巡回の地図を一緒に残す
    write_atomic(home / "map.html", render(run, f"../../runs/{run.id}/pages"))
    for finding in state["findings"]:
        mat.shots(finding["page"], "desktop", 1)
    data = report_data(mat, state)
    page = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", embed(data))
    write_atomic(home / "report.html", page)
    return home / "report.html"
