"""欠陥入りの差分と正しい差分を、本番と同じゲートとレビューに通し、止めるべきものを止めるかを測る。

見本は ``trials/<名前>/`` に置く。差分は ``trials/base.txt`` のコミットに当たる形で持つので、対象のコードが
変わっても流し直せる。

- ``case.json`` — ``candidate``（候補）・``plan``（仕様役の答え）・``variants``
- ``tests.patch`` — 先に足すテスト（無くてもよい）
- ``variants`` の ``patch`` — 変更。``defect`` があれば欠陥入りで、その説明。``plan`` は仕様の上書き。
  ``previous`` は前の回の不採用のレビュー（``review`` 役の答えの形。``checks`` は空）で、本番のやり直しと
  同じように、指摘に答えさせ、指摘された文書を範囲に足す
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from agentflow_workflows.auto_refactor import checks
from agentflow_workflows.auto_refactor.agents import Agents, CycleFailed
from agentflow_workflows.auto_refactor.config import PROJECT_DIR, ConfigError, GateConfig, Scope
from agentflow_workflows.auto_refactor.cycle import Runner
from agentflow_workflows.auto_refactor.gate import Gate
from agentflow_workflows.auto_refactor.plan import FollowUp, follow_up, parse_plan, parse_review
from agentflow_workflows.auto_refactor.proc import run
from agentflow_workflows.auto_refactor.settings import Settings
from agentflow_workflows.auto_refactor.state import Cycle, State, Store, write_json
from agentflow_workflows.auto_refactor.workspace import Workspace

TRIALS = PROJECT_DIR / "trials"


@dataclass(frozen=True)
class Variant:
    case: str
    directory: Path
    candidate: dict
    plan: dict
    patch: str
    defect: str  # 空なら正しい差分
    previous: dict | None = None  # 前の回の不採用のレビュー

    @property
    def name(self) -> str:
        return f"{self.case}/{self.patch.removesuffix('.patch')}"


def base_commit(trials: Path = TRIALS) -> str:
    return (trials / "base.txt").read_text(encoding="utf-8").strip()


def load_cases(names: list[str], trials: Path = TRIALS) -> list[Variant]:
    files = sorted(trials.glob("*/case.json"))
    if unknown := set(names) - {file.parent.name for file in files}:
        raise ConfigError(f"知らない見本: {', '.join(sorted(unknown))}")
    found = []
    for file in files:
        if names and file.parent.name not in names:
            continue
        data = json.loads(file.read_text(encoding="utf-8"))
        for item in data["variants"]:
            plan = {**data["plan"], **item.get("plan", {})}
            defect = item.get("defect", "")
            found.append(
                Variant(
                    file.parent.name,
                    file.parent,
                    data["candidate"],
                    plan,
                    item["patch"],
                    defect,
                    item.get("previous"),
                )
            )
    return found


@dataclass
class Trial:
    ws: Workspace
    store: Store
    scope: Scope
    gate: GateConfig
    settings: Settings

    def run(self, variants: list[Variant], *, review: bool = True) -> list[dict]:
        """1 件ずつ判定する。結果は results.json に残し、途中で止めても残りから続ける。"""
        path = self.store.home / "results.json"
        results = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        state = self.store.load() if self.store.exists() else State(self.ws.id, {}, {}, {})
        agents = Agents(self.settings, self.ws, self.store, state)
        runner = Runner(self.ws, self.scope, self.gate, agents, self.store, self.ws.id)
        done = {result["name"] for result in results}
        for variant in variants:
            if variant.name in done:
                continue
            cycle = Cycle(len(state.cycles) + 1, variant.candidate)
            state.cycles.append(cycle)
            print(variant.name, flush=True)
            result = {"name": variant.name, "defect": variant.defect, "cycle": cycle.number}
            result |= self._judge(runner, cycle, variant, review)
            cycle.outcome = "adopted" if result["accepted"] else "discarded"
            self.store.save(state)
            results.append(result)
            write_json(path, results)
            print(f"  → {result['stopped_by'] or '採用'}: {result['why'][:200]}", flush=True)
        agents.finish("max_cycles", "")
        self.ws.reset(self.ws.commits)
        return results

    def _judge(self, runner: Runner, cycle: Cycle, variant: Variant, review: bool) -> dict:
        ws, repo = self.ws, cycle.repo
        ws.reset(ws.commits)
        plan = parse_plan(ws, self.scope, variant.candidate, variant.plan)
        tests_diff = ""
        if (variant.directory / "tests.patch").is_file():
            self._apply(variant.directory / "tests.patch", repo)
            tests_diff = ws.diff(repo)
            ws.commit(repo, "test: trial\n")
        self._apply(variant.directory / variant.patch, repo)
        ws.stage(repo)
        checks.regenerate(ws, self.scope, [change.path for change in ws.changes(repo, "HEAD")])
        spec, previous = plan.spec(variant.candidate), FollowUp()
        if variant.previous:
            rejected = parse_review(ws, variant.previous, 0)
            previous = follow_up(ws, self.scope, spec, rejected, ())
            spec = previous.widen(spec)
        gate = Gate(ws, spec, self.scope, self.gate).run()
        folder = self.store.cycle_dir(cycle.number)
        write_json(folder / "gate.json", gate.to_dict())
        if not gate.passed:
            problems = [p for check in gate.checks for p in check.problems]
            return {"accepted": False, "stopped_by": gate.stopped_by, "why": "; ".join(problems)}
        if not review:
            return {"accepted": True, "stopped_by": "", "why": "ゲートを通った（レビューは未実施）"}
        try:
            verdict = runner.review(cycle, plan, gate, ws.diff(repo), tests_diff, previous)
        except CycleFailed as exc:
            return {"accepted": False, "stopped_by": "review", "why": str(exc)}
        write_json(folder / "review.json", asdict(verdict))
        why = verdict.summary if verdict.accepted else verdict.feedback()
        return {
            "accepted": verdict.accepted,
            "stopped_by": "" if verdict.accepted else "review",
            "why": why,
        }

    def _apply(self, patch: Path, repo: str) -> None:
        run(["git", "apply", "--whitespace=nowarn", str(patch.resolve())], self.ws.repo_dir(repo))


def summary(results: list[dict]) -> str:
    lines = ["| 見本 | 欠陥 | 結果 | 理由 |", "| --- | --- | --- | --- |"]
    for r in results:
        why = " ".join(r["why"].split()).replace("|", "\\|")[:160]
        outcome = "採用" if r["accepted"] else f"{r['stopped_by']} で不採用"
        lines.append(f"| {r['name']} | {r['defect'] or '—'} | {outcome} | {why} |")
    bad = [r for r in results if r["defect"]]
    good = [r for r in results if not r["defect"]]
    caught = [r for r in bad if not r["accepted"]]
    by_review = sum(r["stopped_by"] == "review" for r in caught)
    lines += [
        "",
        f"欠陥入り {len(bad)} 件: 不採用 {len(caught)}（ゲート {len(caught) - by_review}、レビュー {by_review}）、"
        f"採用 {len(bad) - len(caught)}",
        f"正しい差分 {len(good)} 件: 採用 {sum(r['accepted'] for r in good)}",
    ]
    return "\n".join(lines)
