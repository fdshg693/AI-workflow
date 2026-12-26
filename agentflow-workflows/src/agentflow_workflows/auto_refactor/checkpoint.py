"""節目の検査: 全テスト・全解析・再生成・コミット時の検査を、開始時の結果と比べる。

1 件ごとのゲートは、変えたパッケージとその利用者しか流さない。落ちたら、前の節目より後の採用から
原因を探して外す。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from agentflow_workflows.auto_refactor import measure, testing
from agentflow_workflows.auto_refactor.config import GateConfig, Scope
from agentflow_workflows.auto_refactor.proc import ProcError, run
from agentflow_workflows.auto_refactor.state import ADOPTED, REVERTED, Cycle, State, write_json
from agentflow_workflows.auto_refactor.workspace import Workspace, WorkspaceError

ANALYSIS = "解析"
REGENERATE = "再生成"
MAX_ROUNDS = 20  # 揺れるテストで終わらなくなるのを防ぐ


@dataclass
class Snapshot:
    """開始時の結果。"""

    tests: dict[str, testing.Baseline]
    totals: dict[str, int]
    broken: list[str]  # 開始時から通らないコマンド

    @property
    def lines(self) -> dict[str, tuple[list[int], list[int]]]:
        return {path: v for b in self.tests.values() for path, v in b.lines.items()}

    def save(self, path: Path) -> None:
        tests = {name: baseline.to_dict() for name, baseline in self.tests.items()}
        write_json(path, {**asdict(self), "tests": tests})

    @classmethod
    def load(cls, path: Path) -> Snapshot:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            tests = {k: testing.Baseline.from_dict(v) for k, v in data["tests"].items()}
        except (OSError, ValueError, KeyError) as exc:
            raise WorkspaceError(f"開始時の結果を読めません: {path}: {exc}") from exc
        return cls(tests, data["totals"], data["broken"])


@dataclass
class Failures:
    """落ちた検査の名前（テストのグループか、ANALYSIS・コマンド名）と理由。"""

    names: set[str] = field(default_factory=set)
    problems: list[str] = field(default_factory=list)

    def add(self, name: str, problem: str) -> None:
        self.names.add(name)
        self.problems.append(f"{name}: {problem}")

    def __bool__(self) -> bool:
        return bool(self.names)


def totals_of(measured: measure.Measurement, gate: GateConfig) -> dict[str, int]:
    """リポジトリ全体の指標。数えない指摘は ``counted_findings`` が決める。"""
    paths = {function["path"] for function in measured.functions}
    whole = measure.totals(measured.functions, paths, gate.cognitive_threshold)
    return {"findings": len(measure.counted_findings(measured, gate)), **whole}


@dataclass
class Checkpoint:
    ws: Workspace
    scope: Scope
    gate: GateConfig
    # 採用のときに認めた、変えていない行だけの重複の数。指摘の件数が増えても、この分は落とさない。
    joined: int = 0

    def _limits(self) -> dict:
        return {"timeout": self.gate.test_timeout_seconds, "jobs": self.gate.jobs}

    def snapshot(self) -> Snapshot:
        measured = measure.measure(self.ws, self.gate)
        if measured.errors:
            raise WorkspaceError(f"開始時の解析が失敗しました: {'; '.join(measured.errors)}")
        groups = testing.load_groups(self.ws, self.scope)
        tests = testing.baselines(self.ws, groups, runs=self.gate.baseline_runs, **self._limits())
        broken = [name for name in self._commands() if self._command(name)]
        return Snapshot(tests, totals_of(measured, self.gate), broken)

    # --- 検査 ---
    def check(self, before: Snapshot, only: set[str] | None = None) -> Failures:
        """only を渡すと、その名前の検査だけを流す。"""
        failures = Failures()

        def wanted(name: str) -> bool:
            return only is None or name in only

        groups = [g for g in testing.load_groups(self.ws, self.scope) if wanted(g.name)]
        self._tests(before, groups, failures)
        if wanted(ANALYSIS):
            self._analysis(before, failures)
        for name in self._commands():
            if wanted(name) and name not in before.broken and (problem := self._command(name)):
                failures.add(name, problem)
        return failures

    def _tests(self, before: Snapshot, groups: list[testing.Group], failures: Failures) -> None:
        results = testing.run_groups(self.ws, groups, **self._limits())
        bad = {name for name, result in results.items() if self._broken(before, result)}
        if not bad:
            return
        # たまたま落ちただけなら、もう一度流すと通る。
        again = testing.run_groups(self.ws, [g for g in groups if g.name in bad], **self._limits())
        for name, result in again.items():
            if problem := self._broken(before, result):
                failures.add(name, problem)

    @staticmethod
    def _broken(before: Snapshot, result: testing.GroupResult) -> str:
        baseline = before.tests.get(result.group)
        if baseline is None or baseline.error:
            return ""  # 開始時から流れないものは、比べられない
        if not result.completed:
            return f"最後まで流れない: {result.log[-600:]}"
        broken = result.failed() - baseline.unstable()
        broken |= {t for t in baseline.passed if result.outcomes.get(t) != "passed"}
        return ", ".join(sorted(broken)[:10])

    def _analysis(self, before: Snapshot, failures: Failures) -> None:
        measured = measure.measure(self.ws, self.gate)
        if measured.errors:
            failures.add(ANALYSIS, "; ".join(measured.errors))
            return
        now = totals_of(measured, self.gate)
        now["findings"] -= self.joined
        for key in ("findings", "excess"):
            if now[key] > before.totals[key]:
                failures.add(ANALYSIS, f"{key} が増えた: {before.totals[key]} → {now[key]}")

    def _commands(self) -> list[str]:
        names = [command.name for command in self.scope.checkpoints]
        return [*names, *([REGENERATE] if self.scope.generators else [])]

    def _command(self, name: str) -> str:
        """失敗したら理由を返す。"""
        if name == REGENERATE:
            return self._regenerate()
        command = next(c for c in self.scope.checkpoints if c.name == name)
        args = [arg.replace("{python}", str(self.ws.python)) for arg in command.command]
        done = run(args, self.ws.root / command.dir, env=self.ws.env(), check=False, timeout=600)
        return (done.stdout + done.stderr).strip()[-600:] or "失敗" if done.returncode else ""

    def _regenerate(self) -> str:
        """すべての生成物を作り直し、コミット済みのものと違わないか。"""
        try:
            for generator in self.scope.generators:
                command = [
                    arg.replace("{python}", str(self.ws.python)) for arg in generator.command
                ]
                run(command, self.ws.root, env=self.ws.env(), timeout=600)
            return ", ".join(path for repo in self.ws.repos() for path in self.ws.dirty(repo))
        except ProcError as exc:
            return str(exc)
        finally:
            self.ws.reset()

    # --- 原因を外す ---
    def settle(self, state: State, before: Snapshot) -> tuple[list[Cycle], Failures]:
        """いまの採用が節目の検査を通るまで、原因を外す。外したものと、残った失敗を返す。

        通ったら ``state.good`` を進める。前に通った状態でも落ちるなら、採用のせいではない（環境か
        この仕組みの故障）ので、何も外さずに失敗を返す。
        """
        adopted = [cycle for cycle in state.cycles if cycle.outcome == ADOPTED]
        self.joined = sum(len(cycle.metrics.get("joined", [])) for cycle in adopted)
        blamed = False
        removed: list[Cycle] = []
        only: set[str] | None = None
        failures = Failures()
        for _ in range(MAX_ROUNDS):
            self.ws.reset(state.heads)
            failures = self.check(before, only)
            if not failures and only is None:
                state.good = dict(state.heads)
                return removed, failures
            if not failures:
                only = None  # 絞った検査が通ったので、もう一度全部を流す
                continue
            pending = state.unchecked()
            if not pending:
                return removed, failures
            only = failures.names
            if not blamed:
                self.ws.reset(state.good)
                if broken := self.check(before, only):
                    broken.problems.insert(0, "前に通った状態でも落ちるので、採用は外していない")
                    self.ws.reset(state.heads)
                    return removed, broken
                blamed = True
            culprit = self._culprit(state, pending, before, only)
            if culprit is not None:
                removed += self._remove(state, pending, culprit, failures)
        return removed, failures or Failures({"節目"}, ["結果が流すたびに変わり、決められない"])

    def _heads(self, state: State, cycles: list[Cycle]) -> dict[str, str]:
        return {**state.good, **{cycle.repo: cycle.commits[-1] for cycle in cycles}}

    def _culprit(
        self, state: State, pending: list[Cycle], before: Snapshot, only: set[str]
    ) -> int | None:
        for index in range(len(pending)):
            self.ws.reset(self._heads(state, pending[: index + 1]))
            if self.check(before, only):
                return index
        return None  # 流し直すと通った

    def _remove(
        self, state: State, pending: list[Cycle], index: int, failures: Failures
    ) -> list[Cycle]:
        culprit = pending[index]
        culprit.outcome = REVERTED
        culprit.reason = f"節目の検査が落ちた: {'; '.join(failures.problems)[:600]}"
        kept, removed = pending[:index], [culprit]
        self.ws.reset(self._heads(state, kept))
        for cycle in pending[index + 1 :]:
            if cycle.repo == culprit.repo:
                picked = self.ws.cherry_pick(cycle.repo, cycle.commits)
                if picked is None:
                    cycle.outcome = REVERTED
                    cycle.reason = f"外したサイクル {culprit.number} の変更に依存していた"
                    removed.append(cycle)
                    continue
                cycle.commits = picked
            kept.append(cycle)
        state.heads = self._heads(state, kept)
        return removed
