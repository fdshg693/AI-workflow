"""Cursor Python SDK のローカルエージェントを 1 回実行する。"""

from __future__ import annotations

import os
from contextlib import aclosing, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

import anyio

from agentflow.common.interface import AgentRequest, AgentResult, Core, CoreCapabilities, Status
from agentflow.common.paths import env_hint
from agentflow.common.tool_output import UNKNOWN_TOOL, output_text
from agentflow.common.validate import Checker

if TYPE_CHECKING:
    from cursor_sdk import TokenUsage
    from cursor_sdk.asyncio import AsyncAgent

INSTALL_HINT = (
    "cursor-sdk がありません。agentflow の extra を足して入れ直してください"
    "（`--extra cursor`。uv tool なら `[cursor]`）"
)
READ_TOOLS = ("read", "grep", "glob", "ls")
DISALLOWED_TOOLS = ("shell", "task")
BRIDGE_START_SECONDS = 30
RPC_CLEANUP_SECONDS = 5
BILLING_LOOKUP_SECONDS = 2


@dataclass(frozen=True)
class CursorLimits:
    max_turns: int
    max_total_tokens: int


@dataclass(frozen=True)
class CursorOptions:
    variant: tuple[tuple[str, str], ...] = ()


def normalize_usage(usage: TokenUsage | None) -> dict[str, int]:
    if usage is None:
        return {}
    result = {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
        "total_tokens": usage.total_tokens,
    }
    if usage.reasoning_tokens is not None:
        result["reasoning_tokens"] = usage.reasoning_tokens
    return result


async def billed_cost(agent: AsyncAgent) -> float | None:
    # 新規エージェントには今回の run しかない。ローカルの run.id は請求照会用 ID と異なる。
    with anyio.move_on_after(BILLING_LOOKUP_SECONDS), suppress(Exception):
        cost = (await agent.get_usage()).cost
        if cost is not None:
            return cost.charged_cents / 100
    return None


class CursorCore(Core[dict, NoReturn, CursorLimits, CursorOptions]):
    name = "cursor"
    sdk_module = "cursor_sdk"  # run() で import する名前（起動時の検査に使う）
    sdk_extra = "cursor"
    capabilities = CoreCapabilities(
        can_disable_shell=True,
        protection="post-check",
        system_prompt="prepend",
    )

    def parse_config(self, raw: dict, checker: Checker, key: str) -> dict:
        checker.table(raw, key, set())
        return {}

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> NoReturn:
        checker.fail(key, "cursor コアは provider に対応していません（認証は CURSOR_API_KEY）")

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> CursorLimits:
        checker.table(raw, key, {"max_turns", "max_total_tokens"})
        return CursorLimits(
            max_turns=int(checker.positive(raw.get("max_turns"), f"{key}.max_turns", integer=True)),
            max_total_tokens=int(
                checker.positive(
                    raw.get("max_total_tokens"), f"{key}.max_total_tokens", integer=True
                )
            ),
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> CursorOptions:
        checker.table(raw, key, {"variant"})
        variant_key = f"{key}.variant"
        variant = checker.table(raw.get("variant", {}), variant_key)
        return CursorOptions(
            tuple(
                (checker.string(name, variant_key), checker.string(value, f"{variant_key}.{name}"))
                for name, value in variant.items()
            )
        )

    async def run(self, request: AgentRequest) -> AgentResult:
        try:
            from cursor_sdk import (
                AgentOptions,
                LocalAgentOptions,
                ModelParameterValue,
                ModelSelection,
            )
            from cursor_sdk.asyncio import AsyncAgent, AsyncClient
        except ImportError as exc:
            raise RuntimeError(INSTALL_HINT) from exc

        api_key = os.environ.get("CURSOR_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError(
                f"環境変数 CURSOR_API_KEY または .env（{env_hint()}）に API キーが必要です"
            )

        limits: CursorLimits = request.limits
        options: CursorOptions = request.options or CursorOptions()
        model: str | ModelSelection = request.model_id
        if options.variant:
            model = ModelSelection(
                id=request.model_id,
                params=[
                    ModelParameterValue(id=name, value=value) for name, value in options.variant
                ],
            )
        tools = list(READ_TOOLS)
        if request.access == "workspace-write":
            tools.append("edit")

        client = agent = run = sdk_result = None
        turns = 0
        limit = cancel_error = init_model = None
        streamed_text: list[str] = []
        cost = None
        try:
            # SDK 1.0.27 は起動待ちを直接キャンセルするとブリッジを回収しない。
            # SDK 自身の起動上限を使い、外側のキャンセルを受け取る前に参照を得る。
            try:
                with anyio.CancelScope(shield=True):
                    client = await AsyncClient.launch_bridge(
                        workspace=request.workdir,
                        timeout=min(
                            BRIDGE_START_SECONDS, request.timeout_seconds or BRIDGE_START_SECONDS
                        ),
                    )
            finally:
                await anyio.lowlevel.checkpoint_if_cancelled()

            agent = await AsyncAgent.create(
                AgentOptions(
                    model=model,
                    api_key=api_key,
                    local=LocalAgentOptions(
                        cwd=str(request.workdir), setting_sources=[], auto_review=False
                    ),
                    tools=tools,
                    disallowed_tools=list(DISALLOWED_TOOLS),
                ),
                client=client,
            )
            if agent.agent_id:
                request.emit("session", "", session_id=agent.agent_id)
            run = await agent.send(request.prompt)
            async with aclosing(run.messages()) as messages:
                async for message in messages:
                    # SDK は値の無い usage と未知のイベントを生の dict で返す。
                    kind = message.get("type") if isinstance(message, dict) else message.type
                    if kind == "usage":
                        turns += 1
                        usage = run.usage
                        if usage is not None and usage.total_tokens >= limits.max_total_tokens:
                            limit = "max_total_tokens"
                        elif turns > limits.max_turns:
                            # usage はターン終了時に届くため、上限ちょうどの正常終了を許す。
                            limit = "max_turns"
                        if limit is not None:
                            break
                    elif kind == "system" and message.model is not None:
                        init_model = message.model.id
                    elif kind == "assistant":
                        for block in message.message.content:
                            text = getattr(block, "text", "")
                            if getattr(block, "type", None) == "text" and text:
                                streamed_text.append(text)
                                request.emit("text", text)
                    elif kind == "tool_call" and message.status == "running" and message.name:
                        request.emit("tool", message.name, input=message.args)
                    elif kind == "tool_call" and message.status in ("completed", "error"):
                        request.emit(
                            "tool_result",
                            message.name or UNKNOWN_TOOL,
                            output=output_text(message.result),
                            is_error=message.status == "error",
                        )
            if limit is None:
                sdk_result = await run.wait()
                cost = await billed_cost(agent)
        finally:
            with anyio.CancelScope(shield=True):
                if run is not None and sdk_result is None:
                    try:
                        with anyio.fail_after(RPC_CLEANUP_SECONDS):
                            await run.cancel()
                    except Exception as exc:
                        cancel_error = type(exc).__name__
                if agent is not None:
                    with anyio.move_on_after(RPC_CLEANUP_SECONDS), suppress(Exception):
                        await agent.close()
                if client is not None:
                    # SDK の aclose() が所有ブリッジを停止する。
                    with suppress(Exception):
                        await client.aclose()

        if sdk_result is None:
            status: Status = "limit_exceeded"
            result = run
        else:
            status = "success" if sdk_result.status == "finished" else "failed"
            result = sdk_result
        reason = limit or result.status
        usage = normalize_usage(result.usage)
        request.emit(
            "result",
            f"{status} turns={turns} tokens={usage.get('total_tokens')} reason={reason}",
            status=status,
        )
        return AgentResult(
            status=status,
            terminal_reason=reason,
            session_id=agent.agent_id,
            model=result.model.id if result.model is not None else init_model,
            num_turns=turns,
            usage=usage,
            cost_usd=cost,
            text=result.result or "\n".join(streamed_text),
            extra={
                "run_id": result.id,
                "run_status": result.status,
                "sdk_duration_ms": result.duration_ms,
                "cancel_error": cancel_error,
            },
        )


CORE = CursorCore()
