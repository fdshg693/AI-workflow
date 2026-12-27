"""コアの 1 回実行を共通の手順で包む: システムプロンプトの前置・保護ファイルの事後検査・タイムアウト・実行ログ。

ワークフローはコアの run() を直接呼ばず、ここの run_agent() を使う。
"""

from __future__ import annotations

import dataclasses
import json
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import anyio

from agentflow.common import protect, run_log
from agentflow.common.config import Resolved
from agentflow.common.interface import Access, AgentEvent, AgentRequest, AgentResult
from agentflow.common.paths import default_log_file, prepare_log_dir, state_protected_paths
from agentflow.common.run_record import RunContext


def prepend_system_prompt(system_prompt: str, prompt: str) -> str:
    """システムプロンプトを渡せないコア向けに、区切りを付けてユーザープロンプトの先頭に入れる。"""
    return f"<system_instructions>\n{system_prompt.strip()}\n</system_instructions>\n\n{prompt}"


# ツールの入力の要約の長さ。全体が収まらないときだけ、項目ごとの上限を順に狭める。
INPUT_CHARS = 200
INPUT_VALUE_CHARS = (160, 80, 40)
# ツールの結果の長さ。エラーの原因は末尾に出ることが多いので、入力より長くし、中ほどを省く。
OUTPUT_CHARS = 500


def _clip(text: str, limit: int) -> str:
    """1 行にし、長ければ中ほどを省く（パスのファイル名やコマンドの末尾が残るように）。"""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    tail = (limit - 1) // 2
    return f"{text[: limit - 1 - tail]}…{text[-tail:]}"


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def summarize_input(value: Any) -> str | None:
    """ツールの入力を INPUT_CHARS 以内の 1 行にする。入力が無い・空なら None。

    先頭から切るだけだと、本文がパスより前にある入力で対象のファイルが消えるので、先に項目ごとの値を縮める。
    """
    if value is None or value in ("", {}, [], ()):
        return None
    if isinstance(value, str):
        return _clip(value, INPUT_CHARS) or None

    def shorten(item: Any, limit: int) -> Any:
        if isinstance(item, str):
            return _clip(item, limit)
        text = _dump(item)
        return item if len(text) <= limit else _clip(text, limit)

    text = ""
    for limit in INPUT_VALUE_CHARS:
        if isinstance(value, Mapping):
            text = _dump({str(k): shorten(v, limit) for k, v in value.items()})
        elif isinstance(value, (list, tuple)):
            text = _dump([shorten(v, limit) for v in value])
        else:
            text = _dump(value)
        if len(text) <= INPUT_CHARS:
            return text
    return text[: INPUT_CHARS - 1] + "…"


def _with_input_summary(event: AgentEvent) -> AgentEvent:
    """コアが渡した生の入力を要約に置き換える。入力が無ければ項目ごと外す。"""
    if "input" not in event.data:
        return event
    data = {k: v for k, v in event.data.items() if k != "input"}
    summary = summarize_input(event.data["input"])
    if summary is not None:
        data["input"] = summary
    return dataclasses.replace(event, data=data)


def _with_short_output(event: AgentEvent) -> AgentEvent:
    """コアが渡した結果の文字列を OUTPUT_CHARS 以内の 1 行に縮める。空でも項目は残す。"""
    output = _clip(event.data.get("output") or "", OUTPUT_CHARS)
    is_error = bool(event.data.get("is_error"))
    return dataclasses.replace(event, data={**event.data, "output": output, "is_error": is_error})


def format_tool_result(name: str, output: str | None, is_error: bool | None) -> str:
    """ツールの結果の 1 行（画面と `runs show` で共有する）。"""
    return f"{name}{'（失敗）' if is_error else ''}: {output or '（空）'}"


def print_event(event: AgentEvent) -> None:
    """既定の進捗表示（旧 claude-wrapper の `agent:` / `[tool]` / `result:` 表示に、ツールの入力の要約を足した形）。

    final（最後の応答）は、同じ文を text として表示済みなので出さない。ツールの結果も出さない（print_results が出す）。
    """
    if event.kind in ("final", "tool_result"):
        return
    label = {"text": "  agent: ", "tool": "  [tool] ", "result": "  result: "}[event.kind]
    tool_input = event.data.get("input") if event.kind == "tool" else None
    print(f"{label}{event.text}" + (f" {tool_input}" if tool_input else ""), flush=True)


def print_results(event: AgentEvent) -> None:
    """print_event の表示に、ツールの結果の行を足したもの。"""
    if event.kind == "tool_result":
        line = format_tool_result(event.text, event.data.get("output"), event.data.get("is_error"))
        print(f"  [tool_result] {line}", flush=True)
    else:
        print_event(event)


def print_final(event: AgentEvent) -> None:
    """最後の応答だけを、見出しを付けずに標準出力へ出す（ほかのコマンドへそのまま渡せるように）。

    成功以外の result は標準エラーに出す。認証エラーなどの具体的な原因が、ここにしか載らないコアがあるため。
    """
    if event.kind == "final":
        print(event.text, flush=True)
    elif event.kind == "result" and event.data.get("status") != "success":
        print(f"  result: {event.text}", file=sys.stderr, flush=True)


async def run_agent(
    resolved: Resolved,
    *,
    prompt: str,
    system_prompt: str | None,
    workdir: Path,
    access: Access,
    protected_paths: tuple[Path, ...] = (),
    writable_paths: tuple[Path, ...] | None = None,
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
    run_context: RunContext | None = None,
) -> AgentResult:
    """resolved（Config.resolve_component の戻り値）のコアで 1 回実行する。

    - タイムアウト（resolved.timeout_seconds）は status="timeout" の結果にする
    - 保護ファイルが変わっていたら元に戻し、AgentResult.violations にパスを入れる（status はコアの値のまま）
    - writable_paths を渡すと、書き込みをその範囲（ファイルかディレクトリ）に限る。相対パスは workdir から。
      事前に拒否できないコア（capabilities.write_scope が False）では、黙って無制限にせず ValueError にする
    - コアの例外はログに failed と残して再送出する。外側のキャンセル・Ctrl+C は cancelled と残して再送出する
    - 結果の text が空でなければ、最後の応答として final イベントを 1 回流す（上限で止まった回も。例外の回は流さない）
    - run_context（反復ワークフローの run_id と回数）を渡すと、ログの行に入れる
    """
    core = resolved.core
    if writable_paths is not None and not core.capabilities.write_scope:
        raise ValueError(
            f"コア {core.name} は書き込み範囲の制限（writable_paths）に対応していません"
        )
    log_file = Path(log_file or default_log_file())
    prepare_log_dir(log_file.parent)
    workdir = Path(workdir).resolve()
    # 作業先の .agentflow/ の設定・.env・.gitignore は常に守る（workdir と無関係な場所なら何も足さない）
    protected = tuple(dict.fromkeys(Path(p).resolve() for p in protected_paths))
    protected += tuple(p for p in state_protected_paths(workdir) if p not in protected)
    if writable_paths is not None:
        writable_paths = tuple(dict.fromkeys((workdir / p).resolve() for p in writable_paths))
    if system_prompt and core.capabilities.system_prompt == "prepend":
        prompt, system_prompt = prepend_system_prompt(system_prompt, prompt), None
    session_id: str | None = None
    session_extra: dict = {}

    def handle_event(event: AgentEvent) -> None:
        nonlocal session_id
        if event.kind == "session":
            value = event.data.get("session_id")
            if isinstance(value, str) and value:
                session_id = value
            for key in ("copilot_home", "codex_home"):
                home = event.data.get(key)
                if isinstance(home, str) and home:
                    session_extra[key] = home
        elif on_event is not None:
            if event.kind == "tool":
                event = _with_input_summary(event)
            elif event.kind == "tool_result":
                event = _with_short_output(event)
            on_event(event)

    request = AgentRequest(
        prompt=prompt,
        system_prompt=system_prompt,
        workdir=workdir,
        access=access,
        alias=resolved.alias,
        model_id=resolved.model.id,
        limits=resolved.limits,
        options=resolved.options,
        core_config=resolved.core_config,
        provider=resolved.provider,
        protected_paths=protected,
        writable_paths=writable_paths,
        timeout_seconds=resolved.timeout_seconds,
        on_event=handle_event,
        log_dir=log_file.parent,
    )
    record = run_log.build_record(
        workflow=resolved.workflow,
        component=resolved.component,
        core=core.name,
        alias=resolved.alias,
        catalog_id=resolved.model.id,
        provider=resolved.model.provider,
        run_id=run_context.run_id if run_context else None,
        iteration=run_context.iteration if run_context else None,
        workdir=str(request.workdir),
    )
    snap = protect.snapshot(request.protected_paths)
    started = time.monotonic()
    result: AgentResult | None = None
    try:
        scope = None
        try:
            with anyio.fail_after(resolved.timeout_seconds) as scope:
                result = await core.run(request)
        except TimeoutError:
            if scope is None or not scope.cancel_called:
                raise  # コア内部の TimeoutError（HTTP など）は失敗として扱う
            result = AgentResult(
                status="timeout",
                terminal_reason="timeout",
                session_id=session_id,
                extra=session_extra,
            )
    except BaseException as exc:
        cancelled = isinstance(exc, (anyio.get_cancelled_exc_class(), KeyboardInterrupt))
        record["outcome"] = record["terminal_reason"] = "cancelled" if cancelled else "failed"
        record["error"] = None if cancelled else f"{type(exc).__name__}: {exc}"
        raise
    finally:
        violations = [str(p) for p in protect.restore_changes(snap)]
        if result is not None:
            result = dataclasses.replace(result, violations=tuple(violations))
            run_log.apply_result(record, result)
        record["violations"] = violations
        record["duration_ms"] = int((time.monotonic() - started) * 1000)
        run_log.write_record(log_file, record)
    if on_event is not None and result.text:
        on_event(AgentEvent("final", result.text))
    return result
