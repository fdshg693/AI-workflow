"""評価の進行。目的を決め、デザインを見て、歩き、指摘を確かめ、レポートを書く。

デザインを歩くより先にするのは、歩くだけで費用の上限を使い切らないようにするため。
途中で止まっても、そこまでの結果でレポートを出す。上限で止まるときも、確かめる 1 回の分は残してあるので、
そこまでの指摘を確かめて台帳に入れる。確かめ終わらなかった評価は台帳に入れず、あとから続けられる。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from site_review import check, compare, design, findings, goals, ledger, walk
from site_review.ai import Ai, CallFailed, Stop
from site_review.ledger import Ledger
from site_review.material import Material
from site_review.report import write_report
from site_review.settings import Settings, SiteSettings, call_cap
from site_review.store import Run, Site, StoreError, read_json, write_json

QUIET_ROUNDS = 2  # 新しい指摘が無い回がこれだけ続いたら、続けて回すのをやめる


def new_home(site: Site) -> Path:
    while True:
        home = site.home / "reviews" / datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            home.mkdir(parents=True)
            return home
        except FileExistsError:
            time.sleep(0.2)


def one_round() -> dict:
    """続けて回すときの、何回目か。``spent_*`` は、前の回までに使った分。"""
    return {"no": 1, "of": 1, "spent_usd": 0.0, "spent_seconds": 0.0, "quiet": 0}


def unfinished(site: Site) -> Path:
    """途中から続けられる評価。最後の評価が、確かめ終わる前に止まっていれば、それ。"""
    homes = sorted(p.parent for p in (site.home / "reviews").glob("*/review.json"))
    if not homes:
        raise StoreError(f"評価がありません: {site.home}")
    if read_json(homes[-1] / "review.json").get("check", {}).get("done"):
        raise StoreError(f"最後の評価は終わっています: {homes[-1].name}")
    if not (homes[-1] / "start.json").is_file():
        raise StoreError(f"続けるための記録が無い、古い評価です: {homes[-1].name}")
    return homes[-1]


class Review:
    """``home`` を渡すと、その評価の続き。済んだ呼び出しは、残してある答えを使う。"""

    def __init__(
        self,
        site: Site,
        run: Run,
        settings: Settings,
        site_settings: SiteSettings,
        log: Callable[[str], None] = print,
        home: Path | None = None,
        round_: dict | None = None,
        first: list[str] | None = None,
        **ai_options: object,
    ):
        self.site, self.run_record, self.settings, self.log = site, run, settings, log
        old = read_json(home / "review.json") if home else {}
        # 始めたときの条件に戻す。AI に見せない画面だけは、今の設定に従う
        start = (
            read_json(home / "start.json")
            if home
            else {
                "goals": list(site_settings.goals),
                "ledger": ledger.load(site, log),
                "check": first or [],
            }
        )
        self.home = home or new_home(site)
        self.start, self.wanted = start, tuple(start["goals"])
        self.mat = Material(
            run, site.run_dir(run.id) / "pages", self.home / "images", site_settings
        )
        self.state: dict = {
            "id": self.home.name,
            "site": site.name,
            "run": run.id,
            "status": "running",  # done / limit / interrupted / error
            "reason": "",
            "round": old.get("round") or round_ or one_round(),
            "cost_usd": old.get("cost_usd", 0.0),
            "seconds": old.get("seconds", 0.0),
            "goals_note": "",
            "dropped": [],
            "design": {"pages": {}, "findings": [], "good": [], "failed": [], "left": []},
            "compare": {"done": False, "note": "そこまで進まなかった", "findings": [], "cut": []},
            "walks": [],
            "check": {"done": False, "note": "そこまで進まなかった", "dropped": []},
            "calls": old.get("calls", []),
            "findings": [],
            "diff": None,  # 前の評価との差。確かめ終わったときだけ
        }
        self.book = Ledger(site, start["ledger"], self.mat, start.get("check"))
        self.ai = Ai(settings, self.home, self.state, self.save, log, **ai_options)  # type: ignore[arg-type]

    def save(self) -> None:
        write_json(self.home / "review.json", self.state)

    def go(self) -> Path:
        state = self.state
        write_json(self.home / "start.json", self.start)
        self.save()
        try:
            self._evaluate()
            state["status"] = "done"
        except Stop as exc:
            state |= {"status": exc.status, "reason": str(exc)}
        except KeyboardInterrupt:
            state |= {"status": "interrupted", "reason": "中断しました"}
        if not state["check"]["done"]:
            state["findings"] = findings.number(findings.collect(self.mat, state))
        self.save()
        self.ai.finish()
        return write_report(self.site, self.run_record, self.mat, state, self.home)

    def _evaluate(self) -> None:
        state, mat = self.state, self.mat
        if mat.start not in mat.ids:
            raise Stop("error", "入口の画面を AI に見せられません（画像が無いか、hide の対象です）")
        limit = None
        try:
            self._look_and_walk()
        except Stop as exc:
            if exc.status != "limit":
                raise
            limit = exc
        self.log("指摘を確かめます")
        result = check.check(self.ai, mat, findings.collect(mat, state), self.book)
        if result["done"]:
            data = self.book.settle(state, result, findings.number)
            ledger.save(self.site, data)
        state["check"] = {key: result[key] for key in ("done", "note", "dropped")}
        if limit:
            raise limit

    def _look_and_walk(self) -> None:
        state, mat = self.state, self.mat
        self.log("訪問者の目的を決めます")
        chosen: list[dict] = []
        try:
            chosen, state["dropped"] = goals.decide(
                self.ai, mat, self.wanted, self.settings.max_goals, self.book.past_goals()
            )
        except CallFailed as exc:
            state["goals_note"] = str(exc)
        # 上限で歩けなくても、何が残ったかがレポートで分かるように、先に全部書いておく
        state["walks"] = [
            {"goal": goal, "steps": [], "outcome": "", "passed": False, "note": ""}
            for goal in chosen
        ]
        self.save()

        order, most = self.book.order(chosen), self.settings.max_design_pages
        ids, state["design"]["left"] = order[:most], order[most:]
        self.log(f"{len(ids)} 画面のデザインを見ます")
        misses, tastes = self.book.judged("miss"), self.book.judged("taste")
        design.look(self.ai, mat, ids, state["design"], self.save, misses, tastes)

        self.log("画面どうしの文章を見比べます")
        compare.compare(self.ai, mat, state["compare"], misses, tastes)
        self.save()

        for number, record in enumerate(state["walks"], 1):
            self.log(f"歩きます（{number}/{len(chosen)}）: {record['goal']['goal']}")
            walk.walk(self.ai, mat, record, self.settings.max_steps, self.save)
            self.save()


def next_round(state: dict, settings: Settings) -> tuple[dict | None, str]:
    """次の回の条件。続けないときは None と、その理由。"""
    now = state["round"]
    if now["no"] >= now["of"]:
        return None, ""
    if state["status"] != "done" or not state["check"]["done"]:
        return None, "途中で止まったので、続けて回すのをやめます"
    fresh = any(f["change"] == "new" for f in state["findings"])
    following = now | {
        "no": now["no"] + 1,
        "spent_usd": now["spent_usd"] + state["cost_usd"],
        "spent_seconds": now["spent_seconds"] + state["seconds"],
        "quiet": 0 if fresh else now["quiet"] + 1,
    }
    if following["quiet"] >= QUIET_ROUNDS:
        return None, f"新しい指摘が {QUIET_ROUNDS} 回続けて無かったので、終わります"
    # 目的を決め、画面を 1 組見て、確かめるところまで行けなければ、始めても得るものが無い
    least = sum(call_cap(settings.resolve(role)) for role in ("goals", "design", "checker"))
    if following["spent_usd"] + least > settings.max_cost_usd:
        return None, f"費用の上限（${settings.max_cost_usd}）に近いので、次の回は始めません"
    if following["spent_seconds"] / 60 >= settings.max_minutes:
        return None, f"時間の上限（{settings.max_minutes} 分）に達したので、次の回は始めません"
    return following, ""
