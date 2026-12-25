"""評価の進行。目的を決め、デザインを見て、歩き、指摘を確かめ、レポートを書く。

デザインを歩くより先にするのは、歩くだけで費用の上限を使い切らないようにするため。
途中で止まっても、そこまでの結果でレポートを出す。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from site_review import check, design, findings, goals, walk
from site_review.ai import Ai, CallFailed, Stop
from site_review.material import Material
from site_review.report import write_report
from site_review.settings import Settings, SiteSettings
from site_review.store import Run, Site, write_json


def new_home(site: Site) -> Path:
    while True:
        home = site.home / "reviews" / datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            home.mkdir(parents=True)
            return home
        except FileExistsError:
            time.sleep(0.2)


class Review:
    def __init__(
        self,
        site: Site,
        run: Run,
        settings: Settings,
        site_settings: SiteSettings,
        log: Callable[[str], None] = print,
        **ai_options: object,
    ):
        self.site, self.run_record, self.settings, self.log = site, run, settings, log
        self.home = new_home(site)
        self.wanted = site_settings.goals
        self.mat = Material(
            run, site.run_dir(run.id) / "pages", self.home / "images", site_settings
        )
        self.state: dict = {
            "id": self.home.name,
            "site": site.name,
            "run": run.id,
            "status": "running",  # done / limit / interrupted / error
            "reason": "",
            "cost_usd": 0.0,
            "seconds": 0.0,
            "goals_note": "",
            "dropped": [],
            "design": {"pages": {}, "findings": [], "good": [], "failed": [], "left": []},
            "walks": [],
            "check": {"done": False, "note": "そこまで進まなかった", "dropped": []},
            "calls": [],
            "findings": [],
        }
        self.ai = Ai(settings, self.home, self.state, self.save, log, **ai_options)  # type: ignore[arg-type]

    def save(self) -> None:
        write_json(self.home / "review.json", self.state)

    def go(self) -> Path:
        state = self.state
        self.save()
        try:
            self._evaluate()
            state["status"] = "done"
        except Stop as exc:
            state |= {"status": exc.status, "reason": str(exc)}
        except KeyboardInterrupt:
            state |= {"status": "interrupted", "reason": "中断しました"}
        if not state["check"]["done"]:
            state["findings"] = findings.collect(self.mat, state)
        state["findings"] = findings.number(state["findings"])
        self.save()
        self.ai.finish()
        return write_report(self.site, self.run_record, self.mat, state, self.home)

    def _evaluate(self) -> None:
        state, mat = self.state, self.mat
        if mat.start not in mat.ids:
            raise Stop("error", "入口の画面を AI に見せられません（画像が無いか、hide の対象です）")
        self.log("訪問者の目的を決めます")
        chosen: list[dict] = []
        try:
            chosen, state["dropped"] = goals.decide(
                self.ai, mat, self.wanted, self.settings.max_goals
            )
        except CallFailed as exc:
            state["goals_note"] = str(exc)
        # 上限で歩けなくても、何が残ったかがレポートで分かるように、先に全部書いておく
        state["walks"] = [
            {"goal": goal, "steps": [], "outcome": "", "passed": False, "note": ""}
            for goal in chosen
        ]
        self.save()

        ids, state["design"]["left"] = design.representatives(
            mat, chosen, self.settings.max_design_pages
        )
        self.log(f"{len(ids)} 画面のデザインを見ます")
        design.look(self.ai, mat, ids, state["design"], self.save)

        for number, record in enumerate(state["walks"], 1):
            self.log(f"歩きます（{number}/{len(chosen)}）: {record['goal']['goal']}")
            walk.walk(self.ai, mat, record, self.settings.max_steps, self.save)
            self.save()

        self.log("指摘を確かめます")
        result = check.check(self.ai, mat, findings.collect(mat, state))
        state["findings"] = result.pop("findings")
        state["check"] = result
