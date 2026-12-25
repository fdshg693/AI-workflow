"""AI の呼び出し。費用と時間の上限、待ち、答えの検証、記録をここに集める。

1 回ごとに新しいフォルダを作り、見せるものだけを入れ、その外は読めないようにする。サイトの文字列は
プロンプトに入れず、フォルダの中の ``task.md`` で渡す（プロンプトの ``@パス`` が展開されるおそれがあるため）。
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar

import anyio
from agentflow.common.interface import AgentResult
from agentflow.common.run import run_agent
from agentflow.common.run_record import RunRecorder

from site_review.settings import PROJECT, WORKFLOW, Settings, call_cap

PROMPTS = PROJECT / "prompts"
PROMPT = "作業フォルダの task.md を読み、役割のとおりに答えてください。"
RETRY = f"{PROMPT}前回の答えは使えませんでした。理由は previous.md にあります。"
OVERLOAD_WAITS = (30, 60, 120, 300)
FAILURE_WAITS = (30,)  # 理由の分からない失敗は 1 回だけやり直す
UNKNOWN_RESET_WAIT = 900  # 利用上限が解ける時刻が分からないとき
RESET_MARGIN = 60
T = TypeVar("T")


class Stop(Exception):
    """評価を終える。そこまでの結果でレポートを出す。"""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status  # limit（決めた上限） / error


class CallFailed(Exception):
    """この 1 件をあきらめて、次へ進む。"""


class OutputError(ValueError):
    """答えが決めた形になっていない。"""


def last_json(text: str) -> Any:
    blocks = re.findall(r"^\s*```json\s*\n(.*?)^\s*```", text, re.DOTALL | re.MULTILINE)
    if not blocks:
        raise OutputError("```json ブロックがありません")
    try:
        return json.loads(blocks[-1])
    except ValueError as exc:
        raise OutputError(f"JSON として読めません: {exc}") from exc


def text_of(data: Any, key: str, empty: bool = False) -> str:
    value = data.get(key) if isinstance(data, dict) else None
    if not isinstance(value, str) or not (value.strip() or empty):
        raise OutputError(f"{key} は{'' if empty else '空でない'}文字列にしてください")
    return value.strip()


class Ai:
    def __init__(
        self,
        settings: Settings,
        home: Path,
        state: dict,
        save: Callable[[], None],
        log: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ):
        self.settings, self.home, self.state, self.save = settings, home, state, save
        self.log, self.sleep, self.clock = log, sleep, clock
        self.began = clock()
        self.recorder: RunRecorder | None = None
        self.count = 0

    # --- 上限 ---

    def check_limits(self, cap: float = 0.0, wait: float = 0.0) -> None:
        self.state["seconds"] = self.clock() - self.began
        if (self.state["seconds"] + wait) / 60 >= self.settings.max_minutes:
            raise Stop("limit", f"時間の上限（{self.settings.max_minutes} 分）に達しました")
        if self.state["cost_usd"] + cap > self.settings.max_cost_usd:
            raise Stop(
                "limit",
                f"費用の上限（${self.settings.max_cost_usd}）に近づきました。使った額は"
                f" ${self.state['cost_usd']:.2f} で、次の 1 回は最大 ${cap:.2f} です",
            )

    # --- 呼び出し ---

    def ask(
        self,
        role: str,
        task: str,
        images: Mapping[str, Path],
        parse: Callable[[Any], T],
    ) -> T:
        """``images`` は見せる名前 → 元のファイル。形が違えば、理由を添えて 1 回だけ聞き直す。"""
        self.count += 1
        work = self.home / "work" / f"{self.count:03d}-{role}"
        work.mkdir(parents=True)
        (work / "task.md").write_text(task, encoding="utf-8")
        for name, source in images.items():
            shutil.copyfile(source, work / name)
        text = self._call(role, work, PROMPT)
        try:
            return parse(last_json(text))
        except OutputError as exc:
            self.log(f"  {role}: 答えの形が違うので聞き直します（{exc}）")
            previous = f"# 使えなかった理由\n\n{exc}\n\n# 前回の答え\n\n{text[-6000:]}\n"
            (work / "previous.md").write_text(previous, encoding="utf-8")
        try:
            return parse(last_json(self._call(role, work, RETRY)))
        except OutputError as exc:
            raise CallFailed(f"{role} の答えが 2 回とも使えませんでした: {exc}") from exc

    def _call(self, role: str, work: Path, prompt: str) -> str:
        overloads, failures = list(OVERLOAD_WAITS), list(FAILURE_WAITS)
        while True:
            result = self._run_once(role, work, prompt)
            if result.status == "success":
                return result.text
            detail = f"{role}: {result.status}（{result.terminal_reason}）"
            if result.status in ("timeout", "limit_exceeded"):
                raise CallFailed(f"1 回の上限に達しました: {detail}")
            if result.error_kind == "auth":
                raise Stop("error", f"Claude の認証に失敗しました: {detail}")
            if result.error_kind == "usage_limit":
                wait = float(UNKNOWN_RESET_WAIT)
                if result.retry_at is not None:
                    wait = max(0.0, result.retry_at - self.clock()) + RESET_MARGIN
            else:
                waits = overloads if result.error_kind == "overloaded" else failures
                if not waits:
                    raise Stop("error", f"AI を呼び出せません: {detail} {result.text[-300:]}")
                wait = waits.pop(0)
            self.check_limits(wait=wait)
            self.log(f"  {detail}。{wait:.0f} 秒待ってやり直します")
            self.sleep(wait)

    def _run_once(self, role: str, work: Path, prompt: str) -> AgentResult:
        resolved = self.settings.resolve(role)
        cap = call_cap(resolved)
        self.check_limits(cap)
        system = "\n".join(
            (PROMPTS / f"{name}.md").read_text(encoding="utf-8") for name in ("common", role)
        )
        recorder = self._start()
        iteration = len(self.state["calls"]) + 1
        recorder.begin_iteration(iteration)
        recorder.save_call(
            prompt=prompt,
            system_prompt=system,
            component=role,
            alias=resolved.alias,
            core=resolved.core.name,
            limits=resolved.limits,
        )

        async def go() -> AgentResult:
            return await run_agent(
                resolved,
                prompt=prompt,
                system_prompt=system,
                workdir=work,
                access="read-only",
                readable_paths=(work,),
                on_event=recorder.wrap_on_event(None),
                log_file=self.home / "logs" / "agent.jsonl",
                run_context=recorder.context(),
            )

        started = self.clock()
        call = {"role": role, "work": work.name, "status": "interrupted", "cost_usd": cap}
        call["estimated"] = True  # 費用が分からないものは、上限まで使ったものとして数える
        self.state["calls"].append(call)
        self.state["cost_usd"] += cap
        try:
            result = anyio.run(go)
        except Exception as exc:  # SDK の異常。理由の分からない失敗として扱う
            result = AgentResult(status="failed", terminal_reason=f"{type(exc).__name__}: {exc}")
        recorder.save_result(result)
        if result.cost_usd is not None:
            self.state["cost_usd"] += result.cost_usd - cap
            call |= {"cost_usd": result.cost_usd, "estimated": False}
        call |= {
            "status": result.status,
            "model": result.model or resolved.model.id,
            "seconds": round(self.clock() - started),
            "denied": list(result.extra.get("permission_denials", [])),
        }
        self.state["seconds"] = self.clock() - self.began
        self.save()
        self.log(f"  {role}: {result.status} ${call['cost_usd']:.2f}（{call['seconds']} 秒）")
        return result

    def _start(self) -> RunRecorder:
        if self.recorder is None:
            self.recorder = RunRecorder(
                WORKFLOW,
                goal=f"site-review {self.state['site']} {self.state['id']}",
                workdir=self.home,
                state_files=(),
                config_path=self.settings.config.path,
                log_file=self.home / "logs" / "agent.jsonl",
            )
            self.recorder.start(max_cost_usd=self.settings.max_cost_usd)
        return self.recorder

    def finish(self) -> None:
        if self.recorder is None:
            return
        status, reason = self.state["status"], self.state["reason"]
        recorded = {"done": "all_done", "limit": "max_iterations", "interrupted": "cancelled"}
        code = 0 if status in ("done", "limit") else 1
        self.recorder.finish(code, recorded.get(status, "agent_failed"), reason or None)  # type: ignore[arg-type]
