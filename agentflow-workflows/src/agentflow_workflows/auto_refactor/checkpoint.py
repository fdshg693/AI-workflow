"""節目の検査: 全テスト・全解析・再生成・コミット時の検査を、開始時の結果と比べる。

開始時の結果のうち、開始前に測っていないものは、要るときに開始時のコミットへ戻して測る。

1 件ごとのゲートは、変えたパッケージとその利用者しか流さない。run の途中では件数ごとに、取り込みの前には
``combine`` で必ず流す。落ちたら、前の節目より後の採用から
原因を探して外す。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from agentflow_workflows.auto_refactor import measure, testing
from agentflow_workflows.auto_refactor.config import GateConfig, Group, Scope, matches
from agentflow_workflows.auto_refactor.proc import ProcError, run
from agentflow_workflows.auto_refactor.state import ADOPTED, REVERTED, Cycle, State, write_json
from agentflow_workflows.auto_refactor.workspace import Workspace, WorkspaceError

ANALYSIS = "解析"
REGENERATE = "再生成"
MAX_ROUNDS = 20  # 揺れるテストで終わらなくなるのを防ぐ
_INCOMPLETE = "最後まで流れない"


class EnvironmentBroken(RuntimeError):
    """開始時のコミットでも、使ってきたクローンでだけ落ちる。採用のせいではない。"""


@dataclass
class Snapshot:
    """開始時の結果。まだ測っていないグループとコマンドは入っていない。"""

    tests: dict[str, testing.Baseline]
    totals: dict[str, int]
    broken: list[str]  # 開始時から通らないコマンド
    commands: list[str] = field(default_factory=list)  # 測ったコマンド
    path: Path | None = None  # 測った分を足すたびに書く場所

    @property
    def lines(self) -> dict[str, tuple[list[int], list[int]]]:
        return {path: v for b in self.tests.values() for path, v in b.lines.items()}

    def uncompared(self) -> list[str]:
        """通らない・揺れるので、節目で比べないもの。"""
        found = [f"コマンド {name}" for name in self.broken]
        for name, baseline in sorted(self.tests.items()):
            if baseline.error:
                found.append(f"{name}: 全体（{baseline.error}）")
            for label, tests in (("落ちる", baseline.failed), ("揺れる", baseline.flaky)):
                if tests:
                    shown = ", ".join(test[:120] for test in sorted(tests)[:5])
                    found.append(f"{name}: {label}テスト {len(tests)} 件（{shown}）")
        return found

    def save(self) -> None:
        if self.path is not None:
            tests = {name: baseline.to_dict() for name, baseline in self.tests.items()}
            data = {"tests": tests, "totals": self.totals, "broken": self.broken}
            write_json(self.path, {**data, "commands": self.commands})

    @classmethod
    def load(cls, path: Path, commands: list[str]) -> Snapshot:
        """commands は、節目で流す全コマンド。測ったものを書く前の版の記録は、全部を測ってある。"""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            tests = {k: testing.Baseline.from_dict(v) for k, v in data["tests"].items()}
            measured = data.get("commands", commands)
            return cls(tests, data["totals"], data["broken"], measured, path)
        except (OSError, ValueError, KeyError) as exc:
            raise WorkspaceError(f"開始時の結果を読めません: {path}: {exc}") from exc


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


def _differences(
    here: testing.GroupResult, fresh: testing.GroupResult, known: testing.Baseline | None
) -> set[str]:
    """here で落ちた（前は通ったのに通らない）もののうち、新しいクローンでは結果が違うもの。"""
    if not here.completed:
        return {_INCOMPLETE} if fresh.completed else set()
    doubtful = _doubtful(here, known)
    if not fresh.completed:
        return doubtful
    return {test for test in doubtful if fresh.outcomes.get(test) != here.outcomes.get(test)}


def _doubtful(result: testing.GroupResult, known: testing.Baseline | None) -> set[str]:
    if not result.completed:
        return {_INCOMPLETE}
    if known is None:
        return result.failed()
    return (result.failed() - known.failed) | (known.passed - result.passed())


@dataclass
class Checkpoint:
    ws: Workspace
    scope: Scope
    gate: GateConfig
    # 採用のときに認めた、変えていない行だけの重複の数。指摘の件数が増えても、この分は落とさない。
    joined: int = 0
    # 最後の検査で流さなかったグループ。読むもの（scope.toml の reads）が開始時のまま。
    skipped: list[str] = field(default_factory=list)

    def _limits(self) -> dict:
        return {"timeout": self.gate.test_timeout_seconds, "jobs": self.gate.jobs}

    def snapshot(self, paths: list[str], path: Path | None = None) -> Snapshot:
        """開始前の測定。paths を渡すと、それを含むパッケージと利用者のテストだけを流す。

        残りのグループとコマンドは、最初の節目で測る。空なら、すべてをここで測る。
        """
        measured = self._analyze_start()
        groups = testing.load_groups(self.ws, self.scope)
        if paths:
            groups = testing.affected_groups(self.ws, paths, groups)
        else:
            groups = [g for g in groups if not g.reads]  # 要るときは、節目で測る
        tests = testing.baselines(self.ws, groups, runs=self.gate.baseline_runs, **self._limits())
        commands = [] if paths else self.commands()
        broken = [name for name in commands if self._command(name)]
        before = Snapshot(tests, totals_of(measured, self.gate), broken, commands, path)
        before.save()
        return before

    def unmeasured(self, path: Path) -> Snapshot:
        """解析だけを済ませた変更前。テストとコマンドは、最初の検査のときに測る。"""
        with self.ws.at_start():
            measured = self._analyze_start()
        before = Snapshot({}, totals_of(measured, self.gate), [], [], path)
        before.save()
        return before

    def _analyze_start(self) -> measure.Measurement:
        measured = measure.measure(self.ws, self.gate)
        if measured.errors:
            raise WorkspaceError(f"開始時の解析が失敗しました: {'; '.join(measured.errors)}")
        return measured

    def uncompared(self, before: Snapshot) -> list[str]:
        """最後の検査で比べていないもの。"""
        return before.uncompared() + [
            f"{name}: 流していない（テストが読むものが開始時のまま）" for name in self.skipped
        ]

    # --- 後から測る変更前 ---
    def _complete(self, before: Snapshot, groups: list[Group], commands: list[str]) -> None:
        """まだ測っていない変更前の結果を足す。テストは 1 回だけ流す。"""
        groups = [group for group in groups if group.name not in before.tests]
        commands = [name for name in commands if name not in before.commands]
        if not groups and not commands:
            return
        print(f"変更前を測ります: テスト {len(groups)} グループ", flush=True)
        with self.ws.at_start():
            # 2 回・カバレッジ付きの結果は、1 回だけの結果の代わりになる。逆は保存しない。途中で環境が
            # 壊れて skip になったものが混ざりうるため。
            known = testing.shared_baselines(
                self.ws,
                groups,
                runs=self.gate.baseline_runs,
                timeout=self.gate.test_timeout_seconds,
            )
            before.tests |= known
            groups = [group for group in groups if group.name not in known]
            results = testing.run_groups(self.ws, groups, **self._limits())
            broken = [name for name in commands if self._command(name)]
            results, broken = self._confirm(groups, results, broken, {})
        for name, result in results.items():
            before.tests[name] = testing.summarize(name, [result])
        before.commands += commands
        before.broken += broken
        before.save()

    def _second(self, before: Snapshot, groups: list[Group]) -> None:
        """1 回しか流していない変更前を、もう 1 回流して揺れるテストを見分ける。"""
        with self.ws.at_start():
            results = testing.run_groups(self.ws, groups, **self._limits())
            results, _ = self._confirm(groups, results, [], before.tests)
        for name, result in results.items():
            before.tests[name] = before.tests[name].add(result)
        before.save()

    def _confirm(
        self,
        groups: list[Group],
        results: dict[str, testing.GroupResult],
        broken: list[str],
        known: Mapping[str, testing.Baseline],
    ) -> tuple[dict[str, testing.GroupResult], list[str]]:
        """後から測った変更前が落ちたら、環境の故障でないことを新しいクローンで確かめる。

        サイクルの途中で環境が壊れると、変更前も変更後も同じように落ち、「元から落ちる」「揺れる」として
        比較から外れてしまう。新しいクローンと結果が違うものは、たまたまかもしれないのでもう一度だけ流す。
        """
        groups = [g for g in groups if _doubtful(results[g.name], known.get(g.name))]
        if not groups and not broken:
            return results, broken
        print("変更前が落ちたので、新しいクローンで確かめます", flush=True)
        with self.ws.fresh() as clone:
            there = replace(self, ws=clone)
            fresh = testing.run_groups(clone, groups, **self._limits())
            passed = [name for name in broken if not there._command(name)]
        damage = [f"コマンド {name}" for name in passed if self._command(name)]
        differs = {
            g.name: found
            for g in groups
            if (found := _differences(results[g.name], fresh[g.name], known.get(g.name)))
        }
        retry = [g for g in groups if g.name in differs]
        kept = dict(results)
        for name, again in testing.run_groups(self.ws, retry, **self._limits()).items():
            still = {_INCOMPLETE}
            if again.completed:
                still = _differences(again, fresh[name], known.get(name))
                if results[name].completed:
                    still &= differs[name]  # 前後で違うテストが落ちたのなら、揺れているだけ
            if still:
                damage.append(f"{name}: {', '.join(sorted(still)[:5])}")
            elif not results[name].completed:
                kept[name] = again
        if damage:
            raise EnvironmentBroken(
                "開始時のコミットでも、このクローンでだけ落ちる（新しいクローンでは通る）: "
                + "; ".join(damage)
            )
        return kept, [name for name in broken if name not in passed]

    # --- 検査 ---
    def check(self, before: Snapshot, only: set[str] | None = None) -> Failures:
        """only を渡すと、その名前の検査だけを流す。"""
        failures = Failures()

        def wanted(name: str) -> bool:
            return only is None or name in only

        groups = [g for g in self._changed_groups() if wanted(g.name)]
        commands = [name for name in self.commands() if wanted(name)]
        self._complete(before, groups, commands)
        self._tests(before, groups, failures)
        if wanted(ANALYSIS):
            self._analysis(before, failures)
        for name in commands:
            if name not in before.broken and (problem := self._command(name)):
                failures.add(name, problem)
        return failures

    def _changed_groups(self) -> list[Group]:
        """流すグループ。reads を書いたものは、読むものが開始時のままなら結果も変わらないので省く。"""
        groups = testing.load_groups(self.ws, self.scope)
        self.skipped = []
        if not any(group.reads for group in groups):
            return groups
        changed = self.ws.changed_since_start()
        # 宣言が漏れていても、登録された依存から影響が分かるなら流す。
        affected = {g.name for g in testing.affected_groups(self.ws, changed, groups)}
        for group in groups:
            touched = group.name in affected or any(matches(p, group.inputs) for p in changed)
            if group.reads and not touched:
                self.skipped.append(group.name)
        return [group for group in groups if group.name not in self.skipped]

    def _tests(self, before: Snapshot, groups: list[Group], failures: Failures) -> None:
        results = testing.run_groups(self.ws, groups, **self._limits())
        bad = {name for name, result in results.items() if self._broken(before, result)}
        if not bad:
            return
        # たまたま落ちただけなら、もう一度流すと通る。
        again = testing.run_groups(self.ws, [g for g in groups if g.name in bad], **self._limits())
        once = [
            g
            for g in groups
            if g.name in again
            and before.tests[g.name].first is not None
            and self._broken(before, again[g.name])
        ]
        if once:
            self._second(before, once)
        for name, result in again.items():
            if problem := self._broken(before, result):
                failures.add(name, problem)

    @staticmethod
    def _broken(before: Snapshot, result: testing.GroupResult) -> str:
        if result.group not in before.tests:
            raise WorkspaceError(f"変更前の結果がありません: {result.group}")
        baseline = before.tests[result.group]
        if baseline.error:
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

    def commands(self) -> list[str]:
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
    def _count_joined(self, state: State) -> None:
        adopted = [cycle for cycle in state.cycles if cycle.outcome == ADOPTED]
        self.joined = sum(len(cycle.metrics.get("joined", [])) for cycle in adopted)

    def verify(self, state: State, before: Snapshot) -> Failures:
        """いまの先頭を確かめるだけで、落ちても原因を探さず、何も外さない。"""
        self._count_joined(state)
        self.ws.reset(state.heads)
        failures = self.check(before)
        if not failures:
            state.good = dict(state.heads)
        return failures

    def settle(self, state: State, before: Snapshot) -> tuple[list[Cycle], Failures]:
        """いまの採用が節目の検査を通るまで、原因を外す。外したものと、残った失敗を返す。

        通ったら ``state.good`` を進める。前に通った状態でも落ちるなら、採用のせいではない（環境か
        この仕組みの故障）ので、何も外さずに失敗を返す。
        """
        self._count_joined(state)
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
