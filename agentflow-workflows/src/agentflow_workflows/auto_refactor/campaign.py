"""キャンペーン: サイクル・節目・終了・再開。"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from agentflow_workflows.auto_refactor import ledger, measure
from agentflow_workflows.auto_refactor.agents import Agents, CycleFailed, Stop
from agentflow_workflows.auto_refactor.checkpoint import (
    Checkpoint,
    EnvironmentBroken,
    Snapshot,
    totals_of,
)
from agentflow_workflows.auto_refactor.config import GateConfig, Scope
from agentflow_workflows.auto_refactor.cycle import Runner
from agentflow_workflows.auto_refactor.picker import Picker
from agentflow_workflows.auto_refactor.report import write_report
from agentflow_workflows.auto_refactor.settings import Settings
from agentflow_workflows.auto_refactor.state import (
    ADOPTED,
    ANYWHERE,
    DISCARDED,
    REVERTED,
    RUN,
    SKIPPED,
    Cycle,
    Focus,
    State,
    Store,
    write_json,
)
from agentflow_workflows.auto_refactor.workspace import Workspace, WorkspaceError, fingerprint

# AI を使わない最後の検査まで進めてよい終わり方。ほかは、途中の状態のまま残して再開を待つ。
_SETTLE_ON_STOP = frozenset(
    {
        "max_cycles",
        "max_cost",
        "max_minutes",
        "no_candidates",
        "consecutive_discards",
        "auth",
        "overloaded",
        "agent_failed",
    }
)


class Campaign:
    def __init__(
        self,
        ws: Workspace,
        store: Store,
        scope: Scope,
        gate: GateConfig,
        settings: Settings,
        *,
        focus: Focus = ANYWHERE,
        shared: Path = ledger.SHARED,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ):
        self.ws, self.store, self.scope, self.gate = ws, store, scope, gate
        self.settings, self.shared, self.clock = settings, shared, clock
        self.checkpoint = Checkpoint(ws, scope, gate)
        if store.exists():
            self.state = store.load()
            if self.state.kind != RUN:
                raise WorkspaceError(f"run ではないので続けられません: {self.state.id}")
            self._recover()
        else:
            commits = dict(ws.commits)
            self.state = State(ws.id, commits, dict(commits), dict(commits), focus=focus)
        self.agents = Agents(settings, ws, store, self.state, sleep=sleep, clock=clock)
        self.runner = Runner(ws, scope, gate, self.agents, store, ws.id)

    def _recover(self) -> None:
        """強制終了したところから続けられるようにする。途中のサイクルは最初からやり直す。"""
        state = self.state
        state.stop_reason = state.stop_detail = ""
        if state.inflight is not None:
            current = state.current
            calls = state.scout_calls if state.inflight["role"] == "scout" else None
            if calls is None:
                calls = current.calls if current else state.scout_calls
            calls.append(
                {
                    **state.inflight,
                    "status": "killed",
                    "model": None,
                    "estimated": True,
                    "denied": [],
                }
            )
            state.inflight = None
        if (current := state.current) is not None:
            # 残すのは費用だけ。中断した回の注意や不合格は、やり直した回のものと見分けられない。
            fresh = Cycle(current.number, current.candidate, calls=current.calls)
            state.cycles[state.cycles.index(current)] = fresh
        self.store.save(state)

    # --- 全体 ---
    def run(self) -> State:
        reason, detail = "error", ""
        try:
            self.ws.reset(self.state.heads)
            self.before = self._snapshot()
            self.picker = Picker(
                self.ws,
                self.store,
                self.scope,
                self.gate,
                self.state,
                self.agents,
                shared=self.shared,
                lines=self.before.lines,
                save=self._save,
            )
            self._loop()
        except Stop as stop:
            reason, detail = stop.reason, stop.detail
        except KeyboardInterrupt:
            reason, detail = "interrupted", "Ctrl+C"
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self._close(reason, detail)
        return self.state

    def _close(self, reason: str, detail: str) -> None:
        state = self.state
        try:
            if reason in _SETTLE_ON_STOP:
                current = state.current
                if current is not None:
                    current.notes.append(f"途中で止めた（{reason}）。再開すると最初からやり直す")
                if state.unchecked() and not self._settle():
                    reason, detail = "checkpoint_failed", state.stop_detail
                self.ws.reset(state.heads)
                state.totals["after"] = totals_of(measure.measure(self.ws, self.gate), self.gate)
        except Stop as stop:
            reason, detail = stop.reason, stop.detail
        except Exception as exc:
            reason, detail = "error", f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self.agents.tick()
            state.stop_reason, state.stop_detail = reason, detail
            self.agents.finish(reason, detail)
            self._save()
            print(f"終了: {reason} {detail}", flush=True)

    def _save(self) -> None:
        self.store.save(self.state)
        write_report(self.ws, self.store, self.state)

    def _snapshot(self) -> Snapshot:
        path = self.store.home / "baseline.json"
        if path.is_file():
            return Snapshot.load(path, self.checkpoint.commands())
        focus = self.state.focus
        paths = [f"{package}/_" for package in focus.packages]
        paths += [focus.function.partition("::")[0]] if focus.function else []
        print(
            f"変更前の{'対象と利用者の' if paths else '全'}テストと全解析を流します（数分）",
            flush=True,
        )
        snapshot = self.checkpoint.snapshot(paths, path)
        self.state.totals = {"before": snapshot.totals}
        self.state.uncompared = snapshot.uncompared()
        self._save()
        return snapshot

    def _loop(self) -> None:
        state = self.state
        while True:
            if len(state.unchecked()) >= self.settings.checkpoint_every and not self._settle():
                raise Stop("checkpoint_failed", state.stop_detail)
            cycle = state.current
            if cycle is None:
                self._check_end()
                cycle = Cycle(len(state.cycles) + 1, self.picker.next())
                state.cycles.append(cycle)
            self._save()
            self._run_cycle(cycle)

    def _check_end(self) -> None:
        state, settings = self.state, self.settings
        if len(state.finished) >= settings.max_cycles:
            raise Stop("max_cycles", f"{settings.max_cycles} サイクル")
        self.agents.check_limits()
        streak = 0
        for cycle in reversed([c for c in state.finished if c.outcome != SKIPPED]):
            if cycle.outcome not in (DISCARDED, REVERTED):
                break
            streak += 1
        if streak >= settings.max_consecutive_discards:
            raise Stop("consecutive_discards", f"{streak} 件続けて破棄")

    # --- サイクル ---
    def _run_cycle(self, cycle: Cycle) -> None:
        state = self.state
        print(f"サイクル {cycle.number}: {cycle.candidate['title']}", flush=True)
        origin = fingerprint(self.ws.origin)
        self.agents.tick()
        started = state.seconds
        self.ws.reset(state.heads)
        try:
            self.runner.run(cycle)
        except CycleFailed as exc:
            self._check_environment(str(exc))
            cycle.outcome, cycle.reason = DISCARDED, str(exc)
        if cycle.outcome == ADOPTED:
            state.heads = {**state.heads, cycle.repo: cycle.commits[-1]}
        else:
            cycle.commits = []
            self.ws.reset(state.heads)
            self._record(cycle)
        self._note_side_effects(cycle, origin)
        self.agents.tick()
        cycle.seconds = round(state.seconds - started, 1)
        write_json(self.store.cycle_dir(cycle.number) / "result.json", asdict(cycle))
        self._save()
        print(f"  → {cycle.outcome}: {cycle.reason[:200]}", flush=True)

    def _check_environment(self, failure: str) -> None:
        """採用済みの状態でも解析が動かなければ、候補のせいではない。破棄にせず、再開でやり直す。"""
        self.ws.reset(self.state.heads)
        if problems := measure.environment_problems(self.ws, self.gate):
            raise Stop(
                "environment",
                f"クローンが壊れている: {'; '.join(problems)}（起きたこと: {failure}）",
            )

    def _note_side_effects(self, cycle: Cycle, origin: dict[str, str]) -> None:
        """元のチェックアウトの変化は、人の編集かもしれないので破棄にはせず、書いて残す。"""
        now = fingerprint(self.ws.origin)
        moved = sorted(k for k in origin.keys() | now if origin.get(k) != now.get(k))
        if moved:
            cycle.notes.append(
                "サイクル中に元のチェックアウトが変わった（人の編集でなければ、テストの書き込みを疑う）: "
                + ", ".join(moved[:10])
            )
        denied = [
            f"{call['role']}: {', '.join(sorted(set(call['denied'])))}"
            for call in cycle.calls
            if call.get("denied")
        ]
        if denied:
            cycle.notes.append(f"許可していない操作を拒否した: {'; '.join(denied)}")

    def _record(self, cycle: Cycle) -> None:
        decision = ledger.decide(
            cycle.candidate,
            cycle.outcome,
            cycle.reason,
            campaign=self.state.id,
            cycle=cycle.number,
        )
        ledger.append(self.store.decisions, [decision])

    def _settle(self) -> bool:
        print("節目の検査を流します", flush=True)
        try:
            removed, failures = self.checkpoint.settle(self.state, self.before)
        except EnvironmentBroken as exc:
            raise Stop("environment", str(exc)) from exc
        finally:
            self.state.uncompared = self.checkpoint.uncompared(self.before)
        for cycle in removed:
            self._record(cycle)
            write_json(self.store.cycle_dir(cycle.number) / "result.json", asdict(cycle))
            print(f"  サイクル {cycle.number} を外しました: {cycle.reason[:200]}", flush=True)
        self.state.stop_detail = "; ".join(failures.problems)[:1000]
        self._save()
        return not failures
