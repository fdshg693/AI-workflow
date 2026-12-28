"""Cline SDK（Node の @cline/agents）を、子プロセスのブリッジ経由で 1 回実行する。

SDK が Node 専用なので、Python からは bridge/bridge.mjs を起動して JSON Lines でやり取りする
（プロトコルは AGENTS.md）。run() ごとにブリッジを起動し、要求を 1 つ送り、結果を正規化して閉じる。
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import anyio

from agentflow.common.interface import AgentRequest, AgentResult, Core, CoreCapabilities, Status
from agentflow.common.paths import core_home, env_hint
from agentflow.common.tool_output import UNKNOWN_TOOL, output_text
from agentflow.common.validate import Checker
from agentflow.cores.cline.bridge_client import BridgeClient, BridgeError, bridge_argv

READY_SECONDS = 30  # cold start は 3〜4 秒（Step1 の計測）
ABORT_WAIT_SECONDS = 5  # キャンセル時に abort を送ってから result を待つ秒数
HOME_NAME = "cline_home"  # ログディレクトリの下に置く全文記録の置き場の名前
LIMIT_REASONS = frozenset({"max_iterations", "max_total_tokens", "max_cost_usd"})
USAGE_KEYS = {
    "inputTokens": "input_tokens",
    "outputTokens": "output_tokens",
    "cacheReadTokens": "cache_read_tokens",
    "cacheWriteTokens": "cache_write_tokens",
    "reasoningTokenCount": "reasoning_tokens",
}
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class ClineConfig:
    node: str = "node"


@dataclass(frozen=True)
class ClineProvider:
    provider_id: str
    api_key_env: str
    base_url: str | None = None

    def api_key(self) -> str:
        value = os.environ.get(self.api_key_env, "").strip()
        if not value:
            raise RuntimeError(f"環境変数 {self.api_key_env} を設定してください（{env_hint()}）")
        return value


@dataclass(frozen=True)
class ClineLimits:
    max_iterations: int
    max_total_tokens: int
    max_cost_usd: float | None = None


def normalize_usage(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    usage = {
        ours: value
        for theirs, ours in USAGE_KEYS.items()
        if isinstance(value := raw.get(theirs), int) and not isinstance(value, bool)
    }
    if "input_tokens" in usage or "output_tokens" in usage:
        usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    return usage


def status_for(reason: str) -> Status:
    if reason == "completed":
        return "success"
    if reason in LIMIT_REASONS:
        return "limit_exceeded"
    return "failed"


def run_message(request: AgentRequest, run_id: str) -> dict[str, Any]:
    """ブリッジへの run 要求。API キーは argv・子の環境変数に載せず、ここで渡す。"""
    provider: ClineProvider = request.provider
    limits: ClineLimits = request.limits
    return {
        "type": "run",
        "id": run_id,
        "prompt": request.prompt,
        "systemPrompt": request.system_prompt
        or (
            "Answer directly when the request does not require inspecting files. "
            "Use file tools only when needed to answer or carry out the request."
        ),
        "workdir": str(request.workdir),
        "access": request.access,
        "providerId": provider.provider_id,
        "modelId": request.model_id,
        "apiKey": provider.api_key(),
        "baseUrl": provider.base_url,
        "limits": {
            "maxIterations": limits.max_iterations,
            "maxTotalTokens": limits.max_total_tokens,
            "maxCostUsd": limits.max_cost_usd,
        },
        "protectedPaths": [str(p) for p in request.protected_paths],
        "sessionLogDir": str(core_home(request.log_dir, HOME_NAME)),
    }


class ClineCore(Core[ClineConfig, ClineProvider, ClineLimits, None]):
    name = "cline"
    requires_provider = True
    capabilities = CoreCapabilities(
        can_disable_shell=True,
        protection="pre-deny",
        system_prompt="native",
        tool_guidance=(
            "ファイルは read_file / list_files / grep_search で読み取り、"
            "書き込みは write_file（作成・全体の書き換え）/ replace_in_file（部分の置き換え）を使う。"
        ),
    )

    def parse_config(self, raw: dict, checker: Checker, key: str) -> ClineConfig:
        checker.table(raw, key, {"node"})
        if "node" in raw:
            return ClineConfig(node=checker.string(raw["node"], f"{key}.node"))
        return ClineConfig()

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> ClineProvider:
        checker.table(raw, key, {"provider_id", "api_key_env", "base_url"})
        provider_id = checker.string(raw.get("provider_id"), f"{key}.provider_id")
        api_key_env = checker.string(raw.get("api_key_env"), f"{key}.api_key_env")
        if not ENV_NAME.fullmatch(api_key_env):
            checker.fail(f"{key}.api_key_env", "環境変数名が必要です")
        base_url = None
        if "base_url" in raw:
            base_url = checker.string(raw["base_url"], f"{key}.base_url")
            try:
                url = urlsplit(base_url)
                valid = url.scheme in {"http", "https"} and bool(url.hostname)
            except ValueError:
                valid = False
            if not valid or any(char.isspace() for char in base_url):
                checker.fail(f"{key}.base_url", "HTTP(S) URL が必要です")
        return ClineProvider(provider_id, api_key_env, base_url)

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> ClineLimits:
        checker.table(raw, key, {"max_iterations", "max_total_tokens", "max_cost_usd"})
        max_cost = None
        if "max_cost_usd" in raw:
            max_cost = float(checker.positive(raw["max_cost_usd"], f"{key}.max_cost_usd"))
        return ClineLimits(
            max_iterations=int(
                checker.positive(raw.get("max_iterations"), f"{key}.max_iterations", integer=True)
            ),
            max_total_tokens=int(
                checker.positive(
                    raw.get("max_total_tokens"), f"{key}.max_total_tokens", integer=True
                )
            ),
            max_cost_usd=max_cost,
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> None:
        checker.table(raw, key, set())

    async def run(self, request: AgentRequest) -> AgentResult:
        config: ClineConfig = request.core_config or ClineConfig()
        argv = bridge_argv(config.node)  # node・bridge の依存が無ければ pnpm install の案内
        if request.provider is None:
            raise RuntimeError(
                f"cline のモデル {request.alias!r} には provider が必要です（[providers.<p>] を付けてください）"
            )
        message = run_message(request, uuid.uuid4().hex)
        run_id = message["id"]

        bridge: BridgeClient | None = None
        result: dict[str, Any] | None = None
        failure: str | None = None
        tool_errors: list[str] = []
        session_id: str | None = None
        try:
            # 起動中にキャンセルされても子プロセスの参照を失わないよう、起動だけは遮蔽する
            try:
                with anyio.CancelScope(shield=True):
                    bridge = await BridgeClient.launch(argv)
            finally:
                await anyio.lowlevel.checkpoint_if_cancelled()
            try:
                await bridge.wait_ready(READY_SECONDS)
            except TimeoutError as exc:
                raise BridgeError(f"ブリッジが {READY_SECONDS} 秒以内に起動しませんでした") from exc
            await bridge.send(message)
            while result is None and failure is None:
                received = await bridge.receive()
                if received is None:
                    failure = "bridge_exit"
                elif received.get("id") != run_id:
                    continue  # id の無い error（壊れた行への応答など）は無視する
                elif received.get("type") == "event":
                    if received.get("kind") == "session" and isinstance(
                        received.get("sessionId"), str
                    ):
                        session_id = received["sessionId"]
                        request.emit("session", "", session_id=session_id)
                    if received.get("kind") == "tool_error" and isinstance(
                        received.get("text"), str
                    ):
                        tool_errors.append(received["text"])
                    self._emit(request, received)
                elif received.get("type") == "result":
                    result = received
                elif received.get("type") == "error":
                    failure = f"bridge_error: {received.get('message')}"
        except BaseException:
            if bridge is not None and result is None:
                await self._abort(bridge, run_id)
            raise
        finally:
            if bridge is not None:
                await bridge.aclose()

        ready = (bridge.ready if bridge is not None else None) or {}
        extra: dict[str, Any] = {
            "bridge_startup_ms": ready.get("startupMs"),
            "sdk_version": ready.get("sdkVersion"),
            "provider_id": message["providerId"],
            "cline_home": message["sessionLogDir"],
        }
        if tool_errors:
            extra["tool_errors"] = tool_errors
        if result is None:
            reason = failure or "no_result"
            request.emit("result", f"failed reason={reason}", status="failed")
            return AgentResult(
                status="failed",
                terminal_reason=reason,
                session_id=session_id,
                extra={**extra, "returncode": bridge.process.returncode if bridge else None},
            )

        if result.get("sessionId") and result["sessionId"] != session_id:
            request.emit("session", "", session_id=result["sessionId"])
        reason = str(result.get("reason") or "failed")
        status = status_for(reason)
        usage = normalize_usage(result.get("usage"))
        cost = result.get("cost")
        extra.update(
            iterations=result.get("iterations"),
            agentId=result.get("agentId"),
            runId=result.get("runId"),
            sessionId=result.get("sessionId"),
            sdk_status=result.get("sdkStatus"),
            error=result.get("error"),
        )
        summary = f"{status} iterations={result.get('iterations')} tokens={usage.get('total_tokens')} reason={reason}"
        if status != "success" and result.get("error"):
            summary += f" error={result.get('error')}"  # model not found など。画面だけで原因が分かるように
        request.emit("result", summary, status=status)
        return AgentResult(
            status=status,
            terminal_reason=reason,
            session_id=result.get("sessionId"),
            model=None,  # 解決後のモデル ID は SDK から取れない（ログには指定 ID が残る）
            num_turns=result.get("iterations"),
            usage=usage,
            cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
            text=str(result.get("text") or ""),
            extra=extra,
        )

    @staticmethod
    def _emit(request: AgentRequest, event: dict[str, Any]) -> None:
        kind, text = event.get("kind"), str(event.get("text") or "")
        if kind == "text":
            request.emit("text", text)
        elif kind == "tool":
            request.emit("tool", text, input=event.get("input"))
        elif kind == "tool_result":  # 成功だけ。失敗は tool_error で届く
            output = output_text(event.get("output"))
            request.emit("tool_result", text or UNKNOWN_TOOL, output=output, is_error=False)
        elif kind == "tool_error":
            request.emit("tool", text)
        elif kind == "notice":  # プロバイダの一時エラーでのリトライなど
            request.emit("text", f"[cline] {text}", notice=event.get("noticeKind"))

    @staticmethod
    async def _abort(bridge: BridgeClient, run_id: str) -> None:
        """キャンセル・例外時: abort を送り、少しだけ result を待つ（その後 aclose が子を終わらせる）。"""
        with anyio.CancelScope(shield=True), anyio.move_on_after(ABORT_WAIT_SECONDS):
            try:
                await bridge.send({"type": "abort", "id": run_id})
                while (received := await bridge.receive()) is not None:
                    if received.get("id") == run_id and received.get("type") in ("result", "error"):
                        break
            except Exception:
                pass  # 子が既に終わっている。aclose が回収する


CORE = ClineCore()
