"""取り込みの前の検査: 複数の run の採用を、いまのアンブレラから作った 1 つのクローンに集めて確かめる。

AI は呼ばない。落ちた原因の探し方・外し方は、run の中の節目と同じ（``Checkpoint.settle``）。
取り込んでよいのは、ここを通ったブランチだけ。
"""

from __future__ import annotations

import time
from collections.abc import Collection
from dataclasses import dataclass, replace
from pathlib import Path

from agentflow_workflows.auto_refactor import ledger, measure
from agentflow_workflows.auto_refactor.checkpoint import (
    Checkpoint,
    EnvironmentBroken,
    Snapshot,
    totals_of,
)
from agentflow_workflows.auto_refactor.config import GateConfig, Scope
from agentflow_workflows.auto_refactor.report import write_report
from agentflow_workflows.auto_refactor.state import (
    ADOPTED,
    COMBINE,
    COMBINED,
    RUN,
    Cycle,
    State,
    Store,
)
from agentflow_workflows.auto_refactor.workspace import Workspace, WorkspaceError, verify_marker


@dataclass(frozen=True)
class Source:
    """集める元の run。クローンからは読むだけ。"""

    root: Path  # クローンの repo/
    state: State

    @classmethod
    def load(cls, store: Store, home: Path) -> Source:
        state = store.load()
        if state.kind != RUN:
            raise WorkspaceError(f"combine の結果は集められません。元の run を渡します: {state.id}")
        verify_marker(home)
        return cls(home / "repo", state)


def select(sources: list[Source], excluded: Collection[tuple[str, int]] = ()) -> list[Cycle]:
    """集める採用。番号を振り直し、元の run と番号を残す。excluded は（run, 番号）。"""
    adopted = [
        (source.state.id, cycle)
        for source in sources
        for cycle in source.state.cycles
        if cycle.outcome == ADOPTED
    ]
    if unknown := set(excluded) - {(run, cycle.number) for run, cycle in adopted}:
        names = ", ".join(f"{run}:{number}" for run, number in sorted(unknown))
        raise WorkspaceError(f"外す指定に当たる採用がありません: {names}")
    chosen = [(run, cycle) for run, cycle in adopted if (run, cycle.number) not in excluded]
    if not chosen:
        raise WorkspaceError("集める採用がありません")
    return [
        replace(cycle, number=i, source={"campaign": run, "cycle": cycle.number})
        for i, (run, cycle) in enumerate(chosen, 1)
    ]


def stack(ws: Workspace, sources: list[Source], cycles: list[Cycle]) -> None:
    """採用を順に積み、記録のコミットを積んだ後のものに変える。積めなければ、外さずに止める。"""
    clones = {source.state.id: source for source in sources}
    for cycle in cycles:
        source = clones[cycle.source["campaign"]]
        ws.fetch(cycle.repo, source.root / cycle.repo, cycle.commits[-1])
        picked = ws.cherry_pick(cycle.repo, cycle.commits)
        if picked is None:
            raise WorkspaceError(
                f"{source.state.id} のサイクル {cycle.source['cycle']}（{cycle.title}）を積めません。"
                "前の採用か取り込み先とぶつかるか、もう取り込まれています。"
                "run の順番を変えるか、--exclude で外してください"
            )
        cycle.commits = picked


class Combine:
    def __init__(self, ws: Workspace, store: Store, scope: Scope, gate: GateConfig):
        self.ws, self.store, self.gate = ws, store, gate
        self.checkpoint = Checkpoint(ws, scope, gate)
        self.removed: list[Cycle] = []  # この回に外したもの

    def stack(self, sources: list[Source], excluded: Collection[tuple[str, int]] = ()) -> None:
        """作ったばかりのクローンに積み、状態を保存する。"""
        cycles = select(sources, excluded)
        stack(self.ws, sources, cycles)
        base = dict(self.ws.commits)
        heads = {repo: self.ws.rev(repo) for repo in self.ws.repos()}
        state = State(self.ws.id, base, heads, dict(base), cycles=cycles, kind=COMBINE)
        (self.store.home / "baseline.json").unlink(missing_ok=True)  # 作り直す前のもの
        self._save(state)

    def run(self) -> State:
        """積んだものを確かめる。"""
        return self._check(self.store.load())

    def recheck(self) -> State:
        """手直しのコミットを足したか、環境を直したクローンで、検査だけをやり直す。"""
        state = self.store.load()
        if state.kind != COMBINE:
            raise WorkspaceError(f"combine の結果ではありません: {state.id}")
        if dirty := [path for repo in self.ws.repos() for path in self.ws.dirty(repo)]:
            raise WorkspaceError(
                f"コミットしていない変更があります（コミットするか reset で消す）: {dirty[:5]}"
            )
        self._take_heads(state)
        return self._check(state)

    def _take_heads(self, state: State) -> None:
        """クローンに足されたコミットを、確かめる対象に入れる。"""
        for repo in self.ws.repos():
            head, known = self.ws.rev(repo), state.heads[repo]
            if head != self.ws.rev(repo, self.ws.branch):
                raise WorkspaceError(f"{repo}: ブランチ {self.ws.branch} に切り替えてください")
            if self.ws.contains(repo, head, known):
                state.heads[repo] = head
            # 検査の途中で強制終了すると、前のコミットに戻したままになる。保存した先頭から続ける。
            elif state.stop_reason or not self.ws.contains(repo, known, head):
                raise WorkspaceError(
                    f"{repo}: 確かめた採用がブランチにありません。combine を新しく作り直してください"
                )

    def _before(self) -> Snapshot:
        path = self.store.home / "baseline.json"
        if path.is_file():
            return Snapshot.load(path, self.checkpoint.commands())
        return self.checkpoint.unmeasured(path)

    def _check(self, state: State) -> State:
        """state.heads を確かめる。人のコミットがあれば、落ちても何も外さない。"""
        started, extra = time.monotonic(), state.has_extra_commits()
        adopted = [cycle for cycle in state.cycles if cycle.outcome == ADOPTED]
        reason, detail = "error", ""
        state.stop_reason = state.stop_detail = ""
        state.totals.pop("after", None)
        self._save(state)  # 強制終了しても、足されたコミットを失わない
        try:
            snapshot = self._before()
            state.totals["before"] = snapshot.totals
            try:
                if extra:
                    failures = self.checkpoint.verify(state, snapshot)
                else:
                    _, failures = self.checkpoint.settle(state, snapshot)
            finally:
                # 外したあとに環境の故障で止まることもある。
                self.removed = [cycle for cycle in adopted if cycle.outcome != ADOPTED]
                self._record(state)
                state.uncompared = self.checkpoint.uncompared(snapshot)
            if failures and extra:
                failures.problems.insert(0, "人が足したコミットがあるので、採用は外していない")
            reason = "checkpoint_failed" if failures else COMBINED
            detail = "; ".join(failures.problems)[:1000]
            if not failures:
                self.ws.reset(state.heads)
                state.totals["after"] = totals_of(measure.measure(self.ws, self.gate), self.gate)
        except EnvironmentBroken as exc:
            reason, detail = "environment", str(exc)
        except KeyboardInterrupt:
            reason, detail = "interrupted", "Ctrl+C"
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self.ws.reset(state.heads)
            state.stop_reason, state.stop_detail = reason, detail
            state.seconds += time.monotonic() - started
            self._save(state)
            print(f"終了: {reason} {detail}", flush=True)
        return state

    def _record(self, state: State) -> None:
        """外した採用を元の run の台帳に書く。``share-decisions`` で、次から選ばないようにできる。"""
        for cycle in self.removed:
            run, number = cycle.source["campaign"], cycle.source["cycle"]
            reason = f"combine {state.id} で外した: {cycle.reason}"
            decision = ledger.decide(
                cycle.candidate, cycle.outcome, reason, campaign=run, cycle=number
            )
            ledger.append(Store(self.store.home.parent / run).decisions, [decision])
            print(f"  {run} のサイクル {number} を外しました: {cycle.reason[:200]}", flush=True)

    def _save(self, state: State) -> None:
        self.store.save(state)
        write_report(self.ws, self.store, state)
