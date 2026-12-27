"""Codex SDK（openai-codex）をラップするコア。

- SDK は run() の中で遅延 import する（extra `codex` が無くても設定の読み込みやテストはできる）
- 1 回の run() は常に新しいスレッド（thread_start。専用 home に rollout を残す）
- 上限（limits.codex）は item/completed の数とトークン累計を監視し、超えたら interrupt() で止める
- 保護ファイルは事前に拒否できない（セッション設定で入れたフックは「未信頼」として実行されない）。
  共通層（common.run）の事後検査だけに頼る（post-check）
- タイムアウトは共通層が thread_start からターン完了までをまとめて強制する。
  キャンセルされたら、遮蔽したスコープでターンの interrupt と app-server の終了をする

実 API での確認範囲（2026-11-25、openai-codex 0.172.0）は cores/AGENTS.md を参照。
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any, NoReturn

import anyio

from agentflow.common.interface import AgentRequest, AgentResult, AskTool, Core, CoreCapabilities
from agentflow.common.paths import core_home
from agentflow.common.tool_output import output_text
from agentflow.common.validate import Checker

INSTALL_HINT = (
    "openai-codex がありません。agentflow の extra を足して入れ直してください"
    "（`--extra codex`。uv tool なら `[codex]`）"
)

# thread.turn(effort=) に渡せる値（openai_codex.generated.v2_all.ReasoningEffort）。
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")

# 専用 home の config.toml から入ってくる機能のうち、ワークフローの再現性を崩すものを切る
# （ユーザーのフック・アプリ（MCP コネクタ）・プラグイン・画像生成・ブラウザ・goal など）。
# Claude コアの setting_sources = [] に当たる。shell_tool は切らない（切ると読み取りの手段が無くなる）。
DISABLED_FEATURES = (
    "hooks",
    "apps",
    "plugins",
    "goals",
    "image_generation",
    "multi_agent",
    "browser_use",
    "computer_use",
)
# interrupt と app-server の終了に使う上限秒数（キャンセル後も遮蔽して実行する）。
CLEANUP_SECONDS = 10
HOME_NAME = "codex_home"  # ログディレクトリの下に置く専用 home の名前


@dataclass(frozen=True)
class CodexLimits:
    """max_items: 完了した item（メッセージ・コマンド・パッチなど）の数。max_total_tokens: トークン累計。"""

    max_items: int
    max_total_tokens: int


@dataclass(frozen=True)
class CodexOptions:
    effort: str | None = None


def thread_config(access: str, ask: AskTool | None = None) -> dict[str, Any]:
    """thread_start(config=) に渡す上書き。書き込みは作業ディレクトリだけ（/tmp・$TMPDIR を外す）。

    ask を渡すと、質問ツールの MCP サーバーを足す。
    """
    config: dict[str, Any] = {
        "features": {name: False for name in DISABLED_FEATURES},
        "web_search": "disabled",
        "notify": [],
    }
    if access == "workspace-write":
        config["sandbox_workspace_write"] = {
            "exclude_slash_tmp": True,
            "exclude_tmpdir_env_var": True,
            "network_access": False,
        }
    if ask is not None:
        config["mcp_servers"] = {
            ask.server: {
                "command": ask.command,
                "args": list(ask.args),
                "tool_timeout_sec": int(ask.timeout_seconds),
                # approval_mode = deny_all のまま、このサーバーのツールだけを許す
                "default_tools_approval_mode": "approve",
            }
        }
        # 無いとモデルは JavaScript の実行（code mode）の中から呼び、待っている間も 30 秒ごとに動いて、
        # max_items とトークンの上限を使い切る
        config["features"]["code_mode"] = {"direct_only_tool_namespaces": [f"mcp__{ask.server}"]}
    return config


# ---------------------------------------------------------------------------
# ターンの監視
# ---------------------------------------------------------------------------


@dataclass
class TurnState:
    """monitor() が集めるターンの状態。"""

    items: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    rerouted_model: str | None = None
    final_text: str = ""
    texts: list[str] = field(default_factory=list)
    limit_reason: str | None = None
    turn_status: str | None = None
    turn_error: str | None = None
    errors: list[str] = field(default_factory=list)
    interrupt_error: str | None = None
    completed: bool = False


def _value(obj: Any) -> Any:
    return getattr(obj, "value", obj)


def normalize_usage(total: Any) -> dict[str, int]:
    """TokenUsageBreakdown（pydantic）か dict から、int の値だけを取る。"""
    data = total.model_dump(mode="json") if hasattr(total, "model_dump") else dict(total or {})
    return {
        k: v for k, v in data.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0
    }


def _tool_output(item: Any, kind: str) -> tuple[str, bool]:
    """完了した item から、結果の文字列と、失敗したかを取る。"""
    status = _value(getattr(item, "status", None))
    failed = declared = status in ("failed", "declined")
    if kind == "fileChange":
        return str(status or ""), failed  # 差分の本文は渡さない
    if kind == "commandExecution":
        output = getattr(item, "aggregated_output", None) or ""
        if exit_code := getattr(item, "exit_code", None):
            return f"exit code {exit_code}\n{output}", True
    elif kind == "mcpToolCall":
        if error := getattr(item, "error", None):
            return error.message, True
        result = getattr(item, "result", None)
        output = output_text(getattr(result, "content", None))
        output = output or output_text(getattr(result, "structured_content", None))
    else:  # dynamicToolCall
        blocks = getattr(item, "content_items", None) or []
        output = output_text([block.model_dump(mode="json") for block in blocks])
        failed = failed or getattr(item, "success", None) is False
    return output or (str(status) if declared else ""), failed


def _emit_item(item: Any, request: AgentRequest, state: TurnState) -> None:
    """item は完了時に 1 回だけ届くので、ツールの呼び出しと結果を続けて流す。"""
    kind = getattr(item, "type", None)
    name = None
    if kind == "agentMessage":
        text = getattr(item, "text", "") or ""
        if text:
            state.texts.append(text)
            if _value(getattr(item, "phase", None)) in (None, "final_answer"):
                state.final_text = text
            request.emit("text", text)
    elif kind == "commandExecution":
        name = "exec"
        request.emit("tool", name, input=getattr(item, "command", None))
    elif kind == "fileChange":
        paths = [getattr(c, "path", str(c)) for c in getattr(item, "changes", None) or []]
        # changes には差分の本文も入っているので、パスだけを渡す
        name = "apply_patch"
        request.emit("tool", name, input=paths)
    elif kind in ("mcpToolCall", "dynamicToolCall", "collabAgentToolCall"):
        name = str(getattr(item, "tool", None) or getattr(item, "name", None) or kind)
        # collabAgentToolCall には arguments が無く、渡した指示は prompt に入る
        field_name = "prompt" if kind == "collabAgentToolCall" else "arguments"
        request.emit("tool", name, input=getattr(item, field_name, None))
    # collabAgentToolCall には、結果に当たる項目が無い
    if name is not None and kind != "collabAgentToolCall":
        output, is_error = _tool_output(item, kind)
        request.emit("tool_result", name, output=output, is_error=is_error)


async def monitor(handle: Any, limits: CodexLimits, request: AgentRequest) -> TurnState:
    """ターンのイベントを最後まで読む。上限を超えたら interrupt() し、turn/completed まで待つ。"""
    state = TurnState()

    async def interrupt(reason: str) -> None:
        state.limit_reason = reason
        try:
            with anyio.fail_after(CLEANUP_SECONDS):
                await handle.interrupt()
        except Exception as exc:  # 中断は best effort。失敗しても turn/completed を待つ
            state.interrupt_error = f"{type(exc).__name__}: {exc}"

    async for event in handle.stream():
        method, p = event.method, event.payload
        if method == "item/completed" and getattr(p, "turn_id", None) == handle.id:
            state.items += 1
            _emit_item(getattr(p.item, "root", p.item), request, state)
            if state.items >= limits.max_items and not state.limit_reason:
                await interrupt("max_items")
        elif method == "thread/tokenUsage/updated" and getattr(p, "turn_id", None) == handle.id:
            state.usage = normalize_usage(p.token_usage.total)
            if (
                state.usage.get("total_tokens", 0) >= limits.max_total_tokens
                and not state.limit_reason
            ):
                await interrupt("max_total_tokens")
        elif method == "model/rerouted" and getattr(p, "turn_id", None) == handle.id:
            state.rerouted_model = p.to_model
        elif method == "error" and getattr(p, "turn_id", None) == handle.id:
            message = getattr(getattr(p, "error", None), "message", None) or str(p.error)
            state.errors.append(message)
        elif method == "turn/completed" and p.turn.id == handle.id:
            state.completed = True
            state.turn_status = str(_value(p.turn.status))
            error = getattr(p.turn, "error", None)
            if error is not None:
                state.turn_error = getattr(error, "message", None) or str(error)
            break
    return state


def to_result(
    state: TurnState | None,
    *,
    thread_id: str | None,
    turn_id: str | None,
    model: str | None,
    request: AgentRequest,
) -> AgentResult:
    """TurnState を AgentResult にする。

    - 上限で interrupt した → limit_exceeded（terminal_reason は max_items / max_total_tokens）
    - turn.status が completed → success、それ以外（failed / interrupted）→ failed
    - turn/completed が来なかった → failed（no_result）
    """
    state = state or TurnState()
    if state.limit_reason:
        status, reason = "limit_exceeded", state.limit_reason
    elif not state.completed:
        status, reason = "failed", "no_result"
    elif state.turn_status == "completed":
        status, reason = "success", "completed"
    else:
        status, reason = "failed", state.turn_status or "failed"
    resolved_model = state.rerouted_model or model
    request.emit(
        "result",
        f"status={state.turn_status} items={state.items} "
        f"tokens={state.usage.get('total_tokens')} reason={reason}",
        status=status,
    )
    return AgentResult(
        status=status,  # type: ignore[arg-type]
        terminal_reason=reason,
        session_id=thread_id,
        model=resolved_model,
        usage=dict(state.usage),
        text=state.final_text or "\n".join(state.texts),
        extra={
            "turn_id": turn_id,
            "turn_status": state.turn_status,
            "items": state.items,
            "thread_model": model,
            "rerouted_model": state.rerouted_model,
            "turn_error": state.turn_error,
            "errors": state.errors,
            "interrupt_error": state.interrupt_error,
        },
    )


# ---------------------------------------------------------------------------
# コア本体
# ---------------------------------------------------------------------------


class CodexCore(Core[dict, NoReturn, CodexLimits, CodexOptions]):
    name = "codex"
    sdk_module = "openai_codex"  # run() で import する名前（起動時の検査に使う）
    sdk_extra = "codex"
    capabilities = CoreCapabilities(
        can_disable_shell=False,
        protection="post-check",
        system_prompt="native",
        tool_guidance=(
            "ただしこの環境ではファイルを読む・探す手段がシェルしかないので、読み取り専用のコマンド"
            "（cat / sed -n / ls / rg など）に限って使ってよい。ファイルの作成・編集は apply_patch だけで行う。"
        ),
        ask=True,
    )

    # --- 設定の検証 ---
    def parse_config(self, raw: dict, checker: Checker, key: str) -> dict:
        # 今はキーを持たない（ユーザー設定から入る機能は DISABLED_FEATURES で常に切る）。
        checker.table(raw, key, set())
        return {}

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> NoReturn:
        del raw
        checker.fail(
            key,
            "codex コアはプロバイダに対応していません（認証は `codex login` を使う）。"
            "このエイリアスの provider を外してください",
        )

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> CodexLimits:
        checker.table(raw, key, {"max_items", "max_total_tokens"})
        return CodexLimits(
            max_items=int(checker.positive(raw.get("max_items"), f"{key}.max_items", True)),
            max_total_tokens=int(
                checker.positive(raw.get("max_total_tokens"), f"{key}.max_total_tokens", True)
            ),
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> CodexOptions:
        checker.table(raw, key, {"effort"})
        effort = raw.get("effort")
        if effort is not None and effort not in EFFORTS:
            checker.fail(f"{key}.effort", f"{' / '.join(EFFORTS)} のいずれかが必要です")
        return CodexOptions(effort=effort)

    # --- 実行 ---
    def thread_kwargs(self, request: AgentRequest, sdk: Any) -> dict[str, Any]:
        sandbox = (
            sdk.Sandbox.read_only if request.access == "read-only" else sdk.Sandbox.workspace_write
        )
        return dict(
            model=request.model_id,
            cwd=str(request.workdir),
            sandbox=sandbox,
            # 既定の auto_review はサンドボックス外への昇格（/tmp への書き込みなど）を自動承認してしまう
            approval_mode=sdk.ApprovalMode.deny_all,
            developer_instructions=request.system_prompt,
            ephemeral=False,
            config=thread_config(request.access, request.ask),
        )

    async def run(self, request: AgentRequest) -> AgentResult:
        try:
            import openai_codex as sdk
        except ImportError as exc:
            raise RuntimeError(INSTALL_HINT) from exc

        limits: CodexLimits = request.limits
        options: CodexOptions = request.options or CodexOptions()
        home = core_home(request.log_dir, HOME_NAME).resolve()
        home.mkdir(parents=True, exist_ok=True)
        codex = sdk.AsyncCodex(
            sdk.CodexConfig(env={"CODEX_HOME": str(home), "CODEX_SQLITE_HOME": str(home)})
        )
        thread_id = turn_id = model = None
        handle = None
        state: TurnState | None = None
        try:
            thread = await codex.thread_start(**self.thread_kwargs(request, sdk))
            thread_id = thread.id
            if thread_id:
                request.emit("session", "", session_id=thread_id, codex_home=str(home))
            model = (await thread.read()).thread.model
            turn_kwargs: dict[str, Any] = {}
            if options.effort:
                from openai_codex.generated.v2_all import ReasoningEffort

                turn_kwargs["effort"] = ReasoningEffort(options.effort)
            handle = await thread.turn(request.prompt, **turn_kwargs)
            turn_id = handle.id
            state = await monitor(handle, limits, request)
        finally:
            # タイムアウト・Ctrl+C でキャンセルされても、ターンを止めて app-server を閉じる
            with anyio.CancelScope(shield=True), anyio.move_on_after(CLEANUP_SECONDS):
                if handle is not None and (state is None or not state.completed):
                    with contextlib.suppress(Exception):
                        await handle.interrupt()
                await codex.close()
        result = to_result(
            state, thread_id=thread_id, turn_id=turn_id, model=model, request=request
        )
        result.extra["codex_home"] = str(home)
        return result


CORE = CodexCore()
