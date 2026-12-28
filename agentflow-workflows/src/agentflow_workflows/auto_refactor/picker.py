"""次の候補を選ぶ。指標は解析から、設計は ``scout`` に探させて補充する。指定（``Focus``）で範囲を絞る。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentflow_workflows.auto_refactor import candidates as cands
from agentflow_workflows.auto_refactor import ledger, measure
from agentflow_workflows.auto_refactor.agents import Agents, CycleFailed, Stop
from agentflow_workflows.auto_refactor.config import GateConfig, Scope
from agentflow_workflows.auto_refactor.cycle import as_json, copies_in, material, rules_for, section
from agentflow_workflows.auto_refactor.proc import git
from agentflow_workflows.auto_refactor.state import State, Store, write_json
from agentflow_workflows.auto_refactor.workspace import Workspace

KINDS = ("metric", "design")
MAX_SCOUTS = 2  # 1 回の候補選びで読むパッケージの数の上限
MIN_POOL_PACKAGES = (
    2  # 設計の候補を、これより少ないパッケージからは選ばない（読むものが残っている間）
)


@dataclass
class Picker:
    ws: Workspace
    store: Store
    scope: Scope
    gate: GateConfig
    state: State
    agents: Agents
    shared: Path  # 前のキャンペーンから引き継いだ台帳
    lines: Mapping[str, tuple[list[int], list[int]]]  # 開始時のテストが実行した行
    save: Callable[[], None]

    def next(self) -> dict:
        """指標と設計を交互に取る。片方が尽きたら、もう片方だけで続ける。"""
        self.ws.reset(self.state.heads)
        decisions = ledger.load(self.shared, self.store.decisions)
        if self.state.focus.function:
            return self._named_function(decisions)
        last = self.state.cycles[-1].candidate["kind"] if self.state.cycles else "design"
        order = KINDS if last == "design" else KINDS[::-1]
        for kind in order:
            if kind == "metric" and self.state.focus.problem:
                continue  # 説明文に当たる候補は scout だけが出す
            pick = self._next_metric if kind == "metric" else self._next_design
            if (candidate := pick(decisions)) is not None:
                return candidate
        if self.state.focus.problem:
            raise Stop("no_candidates", "指定した問題に当たる候補が残っていない")
        raise Stop("no_candidates", "指標・設計とも、扱える候補が残っていない")

    def _used(self) -> Counter[str]:
        """パッケージごとの、扱った候補の数。"""
        return Counter(cycle.candidate["package"] for cycle in self.state.cycles)

    def _in_focus(self, package: str) -> bool:
        chosen = self.state.focus.packages
        return not chosen or package in chosen

    def _named_function(self, decisions: list[ledger.Decision]) -> dict:
        """名指しした関数を 1 回だけ扱う。過去の見送り・破棄は、知らせるだけで止めない。"""
        function = self.state.focus.function
        if self.state.cycles:
            raise Stop("no_candidates", f"指定した関数を扱い終えた: {function}")
        found = [c for c in self._metrics() if cands.is_function(c, function)]
        if not found:
            raise Stop("no_candidates", f"指定した関数に、扱える指摘が無い: {function}")
        for past in decisions:
            if cands.is_decided(found[0], [past], self.ws):
                print(
                    f"  過去の判断（{past.campaign} の {past.cycle}、{past.outcome}）: "
                    f"{past.reason[:300]}",
                    flush=True,
                )
        return found[0]

    def _metrics(self) -> list[dict]:
        measured = measure.measure(self.ws, self.gate)
        if measured.errors:
            raise Stop("error", f"解析が失敗した: {'; '.join(measured.errors)}")
        return cands.metric_candidates(
            self.ws,
            self.scope,
            self.gate,
            measured,
            cands.revisions(self.ws),
            self.lines,
        )

    def _next_metric(self, decisions: list[ledger.Decision]) -> dict | None:
        found = [c for c in self._metrics() if self._in_focus(c["package"])]
        found = cands.spread(found, self._used())
        return next((c for c in found if not cands.is_decided(c, decisions, self.ws)), None)

    def _next_design(self, decisions: list[ledger.Decision]) -> dict | None:
        state, used = self.state, self._used()
        # 指定があるときは偏ってよいので、候補が残っている間は読み足さない。
        enough = 1 if state.focus else MIN_POOL_PACKAGES
        for scouts in range(MAX_SCOUTS + 1):
            state.pool = [c for c in state.pool if self._still_open(c, decisions)]
            if len({c["package"] for c in state.pool}) >= enough or scouts == MAX_SCOUTS:
                break
            package = self._next_package()
            if package is None:
                break
            self._scout(package)
        if not state.pool:
            return None
        chosen = min(range(len(state.pool)), key=lambda i: (used[state.pool[i]["package"]], i))
        return state.pool.pop(chosen)

    def _still_open(self, candidate: dict, decisions: list[ledger.Decision]) -> bool:
        """まだ扱える候補か。根拠の行番号も今の位置に直す。扱えないなら理由を残す。"""
        fresh = cands.refresh(candidate, self.ws)
        if fresh is None:
            self._drop(candidate["package"], candidate["title"], "根拠のコードが変わった")
            return False
        candidate.update(fresh)
        for past in decisions:
            if cands.is_decided(candidate, [past], self.ws):
                reason = f"過去に扱った（{past.campaign} の {past.cycle}）: {past.reason}"
                self._drop(candidate["package"], candidate["title"], reason)
                return False
        return True

    def _drop(self, package: str, title: str, reason: str) -> None:
        self.state.dropped.append({"package": package, "title": title, "reason": reason})

    def _tree(self, package: str) -> str:
        repo = self.ws.repo_of(f"{package}/_")
        inner = self.ws.inner(repo, package)
        return git(self.ws.repo_dir(repo), "rev-parse", f"HEAD:{inner}").strip()

    def _next_package(self) -> str | None:
        """まだ読んでいないパッケージのうち、よく変わっているもの。"""
        if self.state.focus.problem and self.state.scouted:
            return None  # 説明文を渡すのは 1 回だけ。採用で内容が変わっても読み直さない
        allowed = [
            package
            for package in cands.packages(self.ws, self.scope)
            if self._in_focus(package) and self.state.scouted.get(package) != self._tree(package)
        ]
        changes = cands.revisions(self.ws)

        def key(package: str) -> tuple[bool, int, str]:
            total = sum(n for path, n in changes.items() if path.startswith(f"{package}/"))
            return package in self.state.scouted, -total, package

        return min(allowed, key=key, default=None)

    def _scout(self, package: str) -> None:
        state, repo = self.state, self.ws.repo_of(f"{package}/_")
        print(f"設計の候補を探します: {package}", flush=True)
        excluded = [p for e in self.scope.exclusions for p in e.paths]
        copies = measure.copy_ranges(measure.measure(self.ws, self.gate))
        known = [c["title"] for c in state.pool] + [
            c.candidate["title"] for c in state.cycles if c.candidate["package"] == package
        ]
        focus = state.focus
        asked = [section("探す問題", focus.problem)] if focus.problem else []
        prompt = "\n".join(
            [
                section("読むパッケージ", f"`{package}/`"),
                *asked,
                section("対象外のパス", as_json(excluded)),
                section("意図的な複製の範囲", copies_in(copies, package)),
                section("すでに挙がった候補（挙げない）", material("known", as_json(known))),
                section("近くの規約", rules_for(self.ws, repo, [f"{package}/_"])),
            ]
        )
        try:
            found = self.agents.ask(
                "scout",
                prompt,
                state.scout_calls,
                lambda raw: self._parse(package, raw, copies),
            )
        except CycleFailed as exc:
            found = {"candidates": [], "bugs": [], "rejected": [{"title": "", "reason": str(exc)}]}
        state.scouted[package] = self._tree(package)
        added = cands.add_new(state.pool, found["candidates"])
        for candidate in found["candidates"]:
            if not any(candidate is kept for kept in added):
                self._drop(package, candidate["title"], "ほかの候補と根拠が重なる")
        for item in found["rejected"]:
            self._drop(package, item["title"], item["reason"])
        state.bugs += found["bugs"]
        name = f"{len(state.scouted):02d}-{package.replace('/', '-')}.json"
        write_json(self.store.home / "scouts" / name, found)
        self.save()
        print(f"  候補 {len(added)} 件、不具合らしいもの {len(found['bugs'])} 件", flush=True)

    def _parse(self, package: str, raw: Any, copies: measure.Ranges) -> dict:
        found = cands.parse_scout(self.ws, self.scope, package, raw, copies)
        return cands.limit_to(found, raw, self.state.focus)
