"""コアの 1 回実行を共通の手順で包む: システムプロンプトの前置・保護ファイルの事後検査・タイムアウト・実行ログ。

ワークフローはコアの run() を直接呼ばず、ここの run_agent() を使う。
"""

from __future__ import annotations

import dataclasses
import json
import math
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

import anyio

from agentflow.common import protect, run_log
from agentflow.common.ask import WATCH_SECONDS, AskChannel, AskWatcher, format_event
from agentflow.common.config import Resolved
from agentflow.common.interface import Access, AgentEvent, AgentRequest, AgentResult, Core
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
    if event.kind in ("question", "answer"):
        print(format_event(event), flush=True)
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
    質問と答えも標準エラーに出す。答えを待っていることが分からないと困るため。
    """
    if event.kind == "final":
        print(event.text, flush=True)
    elif event.kind == "result" and event.data.get("status") != "success":
        print(f"  result: {event.text}", file=sys.stderr, flush=True)
    elif event.kind in ("question", "answer"):
        print(format_event(event), file=sys.stderr, flush=True)


async def _run_core(
    core: Core,
    request: AgentRequest,
    scope: anyio.CancelScope,
    watcher: AskWatcher | None,
    emit: Callable[[AgentEvent], None],
) -> AgentResult:
    """コアを動かす。質問を使うなら並べて見張り、答えを待つ質問がある間は scope の期限を止める。

    終わり方によらず、残った質問は取り消す。
    """
    if watcher is None:
        return await core.run(request)

    async def watch() -> None:
        left: float | None = None  # 止めている間だけ、止めた時点の残り秒数
        while True:
            watcher.poll(emit)
            if watcher.pending and left is None:
                left = scope.deadline - anyio.current_time()
                scope.deadline = math.inf
            elif not watcher.pending and left is not None:
                scope.deadline = anyio.current_time() + left
                left = None
            await anyio.sleep(WATCH_SECONDS)

    result: AgentResult | None = None
    error: BaseException | None = None

    async def guard(work: Awaitable[AgentResult | None]) -> None:
        """先に終わったほうが、もう一方を止める。例外は ExceptionGroup に包まれないよう、外へ出てから投げる。"""
        nonlocal result, error
        try:
            result = await work
        except anyio.get_cancelled_exc_class():
            raise
        except BaseException as exc:
            error = error or exc
        tasks.cancel_scope.cancel()

    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(guard, watch())
            await guard(core.run(request))
        if error is not None:
            raise error
        assert result is not None
        return result
    finally:
        watcher.close(emit)


async def run_agent(
    resolved: Resolved,
    *,
    prompt: str,
    system_prompt: str | None,
    workdir: Path,
    access: Access,
    protected_paths: tuple[Path, ...] = (),
    writable_paths: tuple[Path, ...] | None = None,
    readable_paths: tuple[Path, ...] | None = None,
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
    run_context: RunContext | None = None,
    ask: AskChannel | None = None,
    answer_schema: Mapping[str, Any] | None = None,
    denied_commands: tuple[tuple[str, ...], ...] = (),
) -> AgentResult:
    """resolved（Config.resolve_component の戻り値）のコアで 1 回実行する。

    - タイムアウト（resolved.timeout_seconds）は status="timeout" の結果にする
    - 保護ファイルが変わっていたら元に戻し、AgentResult.violations にパスを入れる（status はコアの値のまま）
    - writable_paths を渡すと、書き込みをその範囲（ファイルかディレクトリ）に限る。相対パスは workdir から。
      事前に拒否できないコア（capabilities.write_scope が False）では、黙って無制限にせず ValueError にする
    - readable_paths を渡すと、読み取りと検索をその範囲に限る。書き方と、対応しないコア
      （capabilities.read_scope が False）の扱いは writable_paths と同じ
    - コアの例外はログに failed と残して再送出する。外側のキャンセル・Ctrl+C は cancelled と残して再送出する
    - 結果の text が空でなければ、最後の応答として final イベントを 1 回流す（上限で止まった回も。例外の回は流さない）
    - run_context（反復ワークフローの run_id と回数）を渡すと、ログの行に入れる
    - ask を渡すと、エージェントが起動者に質問できる（docs/ask.md）。答えを待つ間はタイムアウトに数えない。
      質問ツールを渡せないコア（capabilities.ask が False）では ValueError にする
    - access="full" は、シェルと利用者の設定を渡す。対応しないコア（capabilities.full_access が False）では、黙って
      狭い権限で動かさず ValueError にする。シェルからの読み書きは範囲に限れないので、writable_paths・readable_paths とは
      併用できない。
      protected_paths も、シェルからの読み書きは事前に止まらず、事後に元へ戻すだけになる
    - denied_commands は、access="full" で追加して拒否するコマンド（語の並び。AgentRequest を参照）
    - answer_schema（JSON Schema）を渡すと、最後の答えをその形で AgentResult.answer に入れる。得られなければ
      answer_error に理由を入れるだけで、聞き直さない。対応しないコアでは ValueError にする
    """
    core = resolved.core
    if access == "full":
        if not core.capabilities.full_access:
            raise ValueError(
                f'コア {core.name} はスキルとシェルを使う権限（access="full"）に対応していません'
            )
        if writable_paths is not None:
            raise ValueError(
                'access="full" ではシェルから書き込めるので、writable_paths で範囲を限れません'
            )
        if readable_paths is not None:
            raise ValueError(
                'access="full" ではシェルから読めるので、readable_paths で範囲を限れません'
            )
    if answer_schema is not None and not core.capabilities.answer_schema:
        raise ValueError(f"コア {core.name} は構造化した答え（answer_schema）に対応していません")
    if writable_paths is not None and not core.capabilities.write_scope:
        raise ValueError(
            f"コア {core.name} は書き込み範囲の制限（writable_paths）に対応していません"
        )
    if readable_paths is not None and not core.capabilities.read_scope:
        raise ValueError(
            f"コア {core.name} は読み取り範囲の制限（readable_paths）に対応していません"
        )
    if ask is not None and not core.capabilities.ask:
        raise ValueError(f"コア {core.name} は起動者への質問（ask）に対応していません")
    log_file = Path(log_file or default_log_file())
    prepare_log_dir(log_file.parent)
    workdir = Path(workdir).resolve()
    # 作業先の .agentflow/ の設定・.env・.gitignore は常に守る（workdir と無関係な場所なら何も足さない）
    protected = tuple(dict.fromkeys(Path(p).resolve() for p in protected_paths))
    protected += tuple(p for p in state_protected_paths(workdir) if p not in protected)
    if writable_paths is not None:
        writable_paths = tuple(dict.fromkeys((workdir / p).resolve() for p in writable_paths))
    if readable_paths is not None:
        readable_paths = tuple(dict.fromkeys((workdir / p).resolve() for p in readable_paths))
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

    watcher = None
    if ask is not None:
        iteration = run_context.iteration if run_context else None
        watcher = AskWatcher(ask, resolved.component, iteration)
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
        readable_paths=readable_paths,
        timeout_seconds=resolved.timeout_seconds,
        on_event=handle_event,
        log_dir=log_file.parent,
        ask=watcher.tool if watcher is not None else None,
        answer_schema=answer_schema,
        denied_commands=denied_commands,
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
                result = await _run_core(core, request, scope, watcher, handle_event)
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
            if answer_schema is not None and result.answer is None and not result.answer_error:
                result = dataclasses.replace(result, answer_error="構造化した答えがありません")
            run_log.apply_result(record, result)
        record["violations"] = violations
        record["duration_ms"] = int((time.monotonic() - started) * 1000)
        run_log.write_record(log_file, record)
    if on_event is not None and result.text:
        on_event(AgentEvent("final", result.text))
    return result
