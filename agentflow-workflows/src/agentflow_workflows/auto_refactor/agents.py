"""エージェントの呼び出し。費用と時間の上限・利用上限の待ち・記録をここに集める。

1 回の呼び出しを agentflow の RunRecorder の 1 反復として残す。どのサイクルのものかは、返した記録を
呼び出し側の台帳（``Cycle.calls``）に入れて結ぶ。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, TypeVar

import anyio
from agentflow.common.interface import AgentResult
from agentflow.common.run import run_agent
from agentflow.common.run_record import RunRecorder

from agentflow_workflows.auto_refactor.config import PROJECT_DIR
from agentflow_workflows.auto_refactor.settings import WORKFLOW, WRITERS, Settings, call_cap
from agentflow_workflows.auto_refactor.state import State, Store
from agentflow_workflows.auto_refactor.workspace import Workspace

PROMPTS = PROJECT_DIR / "prompts"
OVERLOAD_WAITS = (30, 60, 120, 300, 600)
FAILURE_WAITS = (30,)  # 理由の分からない失敗は 1 回だけやり直す
UNKNOWN_RESET_WAIT = 900  # 利用上限が解ける時刻が分からないとき
RESET_MARGIN = 60
CONNECTORS = "ENABLE_CLAUDEAI_MCP_SERVERS"
T = TypeVar("T")


@contextlib.contextmanager
def without_connectors() -> Iterator[None]:
    """アカウントに繋いだ claude.ai のコネクタ（Gmail など）を、エージェントに見せない。

    ``setting_sources=[]`` では外れず、ツールの定義だけで 1 回の費用が倍になった。テストを流す子プロセスには
    漏らさないよう、呼び出しの間だけ設定する。
    """
    before = os.environ.get(CONNECTORS)
    os.environ[CONNECTORS] = "false"
    try:
        yield
    finally:
        if before is None:
            del os.environ[CONNECTORS]
        else:
            os.environ[CONNECTORS] = before


class Stop(Exception):
    """キャンペーンを終える。reason は report.md に書く値。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason, self.detail = reason, detail


class CycleFailed(Exception):
    """この候補を破棄する。"""


class OutputError(ValueError):
    """エージェントの出力が決めた形になっていない。"""


# RunRecorder に渡せる終わり方は決まっている。詳しい理由は report.md に書く。
_RECORDED = {
    "no_candidates": "all_done",
    "max_cycles": "max_iterations",
    "max_cost": "max_iterations",
    "max_minutes": "max_iterations",
    "consecutive_discards": "stagnant",
    "interrupted": "cancelled",
    "auth": "agent_failed",
    "overloaded": "agent_failed",
    "agent_failed": "agent_failed",
}


def last_json(text: str) -> Any:
    """最後の ```json ブロック。"""
    blocks = re.findall(r"^```json\s*\n(.*?)^```", text, re.DOTALL | re.MULTILINE)
    if not blocks:
        raise OutputError("```json ブロックがありません")
    try:
        return json.loads(blocks[-1])
    except json.JSONDecodeError as exc:
        raise OutputError(f"JSON として読めません: {exc}") from exc


def system_prompt(role: str) -> str:
    parts = [(PROMPTS / f"{name}.md").read_text(encoding="utf-8") for name in ("common", role)]
    return "\n".join(parts)


class Agents:
    def __init__(
        self,
        settings: Settings,
        ws: Workspace,
        store: Store,
        state: State,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ):
        self.settings, self.ws, self.store, self.state = settings, ws, store, state
        self.sleep, self.clock = sleep, clock
        self._mark = clock()
        self._recorder: RunRecorder | None = None
        self._iteration = 0

    # --- 上限 ---
    def tick(self) -> None:
        """経過時間を状態に足す（止まっていた間は数えない）。"""
        now = self.clock()
        self.state.seconds += now - self._mark
        self._mark = now

    def check_limits(self, cap: float = 0.0, wait: float = 0.0) -> None:
        self.tick()
        minutes = (self.state.seconds + wait) / 60
        if minutes >= self.settings.max_minutes:
            waiting = f"（利用上限が解けるまで {wait / 60:.0f} 分）" if wait else ""
            raise Stop("max_minutes", f"{self.settings.max_minutes} 分{waiting}")
        if self.state.cost + cap > self.settings.max_cost_usd:
            raise Stop(
                "max_cost",
                f"使った ${self.state.cost:.2f} に次の呼び出しの上限 ${cap:.2f} を足すと"
                f" ${self.settings.max_cost_usd} を超える",
            )

    # --- 呼び出し ---
    def ask(self, role: str, prompt: str, calls: list[dict], parse: Callable[[Any], T]) -> T:
        """JSON で答えさせる。形が違えば、理由を添えて 1 回だけ聞き直す。"""
        text = self.call(role, prompt, calls)
        try:
            return parse(last_json(text))
        except OutputError as exc:
            again = (
                f"{prompt}\n\n## 前回の答えの誤り\n\n前回の答えは次の理由で使えませんでした。"
                f"直して、全体を答え直してください。\n\n{exc}\n\n前回の答え:\n\n{text[-6000:]}"
            )
        try:
            return parse(last_json(self.call(role, again, calls)))
        except OutputError as exc:
            raise CycleFailed(f"{role} の出力が 2 回とも使えない: {exc}") from exc

    def call(
        self,
        role: str,
        prompt: str,
        calls: list[dict],
        *,
        writable: tuple[str, ...] = (),
    ) -> str:
        """1 回動かして、最後の発話を返す。使った分は calls に足して保存する。"""
        overloads, failures = list(OVERLOAD_WAITS), list(FAILURE_WAITS)
        while True:
            result = self._run_once(role, prompt, calls, writable)
            if result.status == "success":
                return result.text
            detail = f"{role}: {result.status}（{result.terminal_reason}）"
            if result.status in ("timeout", "limit_exceeded"):
                raise CycleFailed(f"エージェントが上限に達した: {detail}")
            if result.error_kind == "auth":
                raise Stop("auth", detail)
            if result.error_kind == "usage_limit":
                until = result.retry_at
                wait = UNKNOWN_RESET_WAIT
                if until is not None:
                    wait = max(0.0, until - self.clock()) + RESET_MARGIN
            elif result.error_kind == "overloaded":
                if not overloads:
                    raise Stop("overloaded", detail)
                wait = overloads.pop(0)
            else:
                if not failures:
                    raise Stop("agent_failed", f"{detail} {result.text[-300:]}")
                wait = failures.pop(0)
            self.check_limits(wait=wait)
            print(f"  {detail}。{wait:.0f} 秒待ってやり直します", flush=True)
            self.sleep(wait)

    def _run_once(
        self, role: str, prompt: str, calls: list[dict], writable: tuple[str, ...]
    ) -> AgentResult:
        resolved = self.settings.resolve(role)
        cap = call_cap(resolved)
        self.check_limits(cap)
        recorder = self._start()
        self._iteration += 1
        recorder.begin_iteration(self._iteration)
        system = system_prompt(role)
        recorder.save_call(
            prompt=prompt,
            system_prompt=system,
            component=role,
            alias=resolved.alias,
            core=resolved.core.name,
        )
        call = {"role": role, "run_id": recorder.run_id, "iteration": self._iteration}
        # 途中で強制終了すると費用が分からない。再開したときに、上限まで使ったものとして数える。
        self.state.inflight = {**call, "cost_usd": cap}
        self.store.save(self.state)
        writer = role in WRITERS

        async def go() -> AgentResult:
            return await run_agent(
                resolved,
                prompt=prompt,
                system_prompt=system,
                workdir=self.ws.root,
                access="workspace-write" if writer else "read-only",
                writable_paths=tuple(Path(path) for path in writable) if writer else None,
                on_event=recorder.wrap_on_event(None),
                log_file=self.store.log_file,
                run_context=recorder.context(),
            )

        started = self.clock()
        with without_connectors():
            result = anyio.run(go)
        recorder.save_result(result)
        known = result.cost_usd is not None
        call |= {
            "status": result.status,
            "model": result.model or resolved.model.id,
            "cost_usd": result.cost_usd if known else cap,
            "estimated": not known,
            "denied": list(result.extra.get("permission_denials", [])),
        }
        calls.append(call)
        self.state.inflight = None
        self.tick()
        self.store.save(self.state)
        print(
            f"  {role}: {result.status} ${call['cost_usd']:.2f}（{self.clock() - started:.0f} 秒）",
            flush=True,
        )
        return result

    def _start(self) -> RunRecorder:
        if self._recorder is None:
            self._recorder = RunRecorder(
                WORKFLOW,
                goal=f"auto-refactor {self.state.id}",
                workdir=self.ws.root,
                state_files=(),
                config_path=self.settings.config.path,
                log_file=self.store.log_file,
            )
            self._recorder.start(max_iterations=self.settings.max_cycles)
            self.state.runs.append(self._recorder.run_id)
        return self._recorder

    def finish(self, reason: str, detail: str) -> None:
        if self._recorder is not None:
            recorded = _RECORDED.get(reason, "error")
            code = 0 if recorded in ("all_done", "max_iterations") else 1
            self._recorder.finish(code, recorded, detail or None)  # type: ignore[arg-type]
