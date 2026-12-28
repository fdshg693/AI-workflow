"""GitHub Copilot Python SDK を使い、実行ごとに新しいセッションを作る。"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio

from agentflow.common.interface import AgentRequest, AgentResult, Core, CoreCapabilities, Status
from agentflow.common.paths import env_hint
from agentflow.common.tool_output import UNKNOWN_TOOL
from agentflow.common.validate import Checker

INSTALL_HINT = (
    "github-copilot-sdk がありません。agentflow の extra を足して入れ直してください"
    "（`--extra copilot`。uv tool なら `[copilot]`）"
)
TOKEN_ENVS = ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")
SHELL_TOOLS = ("bash", "powershell")
READ_TOOLS = ("view", "read_file", "grep", "glob")
WRITE_TOOLS = ("create", "edit", "edit_file")
SEARCH_TOOLS = ("grep", "glob")
PATH_KEYS = ("path", "file_path", "filePath")
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
ABORT_TIMEOUT = 2.0
STOP_TIMEOUT = 5.0


@dataclass(frozen=True)
class CopilotConfig:
    use_logged_in_user: bool | None = None


@dataclass(frozen=True)
class CopilotLimits:
    max_turns: int
    max_total_tokens: int


@dataclass(frozen=True)
class CopilotProvider:
    type: str
    base_url: str
    api_key_env: str | None = None
    wire_api: str | None = None
    azure_api_version: str | None = None

    def sdk_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {"type": self.type, "base_url": self.base_url}
        if self.api_key_env:
            api_key = os.environ.get(self.api_key_env, "").strip()
            if not api_key:
                raise RuntimeError(
                    f"環境変数 {self.api_key_env} を設定してください（{env_hint()}）"
                )
            options["api_key"] = api_key
        if self.wire_api:
            options["wire_api"] = self.wire_api
        if self.azure_api_version:
            options["azure"] = {"api_version": self.azure_api_version}
        return options


@dataclass(frozen=True)
class FilePolicy:
    workdir: Path
    protected_paths: tuple[Path, ...]
    allow_write: bool

    def resolve(self, raw_path: object) -> Path | None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            return None
        try:
            candidate = (self.workdir / Path(raw_path.replace("\\", "/")).expanduser()).resolve()
        except (OSError, RuntimeError, ValueError):
            return None
        if not candidate.is_relative_to(self.workdir):
            return None
        if any(str(candidate).casefold() == str(path).casefold() for path in self.protected_paths):
            return None
        return candidate

    def tools(self) -> tuple[str, ...]:
        return READ_TOOLS + WRITE_TOOLS if self.allow_write else READ_TOOLS

    def pre_tool_use(self, data: dict[str, Any], invocation: Any) -> dict[str, str] | None:
        name = data.get("toolName")
        args = data.get("toolArgs")
        if name not in self.tools() or not isinstance(args, dict):
            return _deny_tool("このツールは実行できません。")
        raw_paths = [args[key] for key in PATH_KEYS if key in args]
        if name in SEARCH_TOOLS and not raw_paths:
            raw_paths = ["."]
        paths = [self.resolve(path) for path in raw_paths]
        if not paths or None in paths:
            return _deny_tool("作業ディレクトリ内の保護されていないパスを指定してください。")
        if name in SEARCH_TOOLS:
            pattern = args.get("pattern" if name == "glob" else "glob")
            if _search_can_leave_scope(pattern) or any(
                any(char in path for char in "*?[{}") for path in raw_paths
            ):
                return _deny_tool("検索範囲を作業ディレクトリ内のパスで指定してください。")
            search_scopes = [path for path in paths if path is not None]
            # 未指定の再帰検索は作業ディレクトリ全体に及ぶ。保護ファイルを
            # 含む場合は、対象をファイルや保護ファイルを含まないサブフォルダに絞らせる。
            if any(
                Path(str(protected).casefold()).is_relative_to(Path(str(scope).casefold()))
                for scope in search_scopes
                for protected in self.protected_paths
            ) and (
                name != "glob"
                or not _glob_excludes_protected(args.get("pattern"), self.protected_paths)
            ):
                return _deny_tool("保護ファイルを含まないパスに検索範囲を絞ってください。")
        return None


def _search_can_leave_scope(pattern: object) -> bool:
    if pattern is None:
        return False
    if not isinstance(pattern, str):
        return True
    path = Path(pattern.replace("\\", "/"))
    return path.is_absolute() or ".." in path.parts or any(char in pattern for char in "~:{}")


def _glob_excludes_protected(pattern: object, protected_paths: tuple[Path, ...]) -> bool:
    # サブパスや複雑なパターンは SDK の glob 実装に依存するため、
    # ファイル名だけの単純なパターンで保護ファイルを除外できる場合に限る。
    if not isinstance(pattern, str) or re.fullmatch(r"[\w.*?-]+", pattern) is None:
        return False
    return all(
        not fnmatch.fnmatchcase(path.name.casefold(), pattern.casefold())
        for path in protected_paths
    )


def _deny_tool(reason: str) -> dict[str, str]:
    return {"permissionDecision": "deny", "permissionDecisionReason": reason}


def _make_permission_handler(
    policy: FilePolicy,
    approve_once: Callable[..., Any],
    reject: Callable[..., Any],
    no_result: Callable[..., Any],
) -> Callable[..., Any]:
    def handle(request: Any, invocation: Any) -> Any:
        kind = request.kind
        if getattr(request, "request_sandbox_bypass", False):
            return reject(feedback="作業ディレクトリの制限を解除できません。")

        resolved_path = getattr(request, "resolved_path", None)
        if kind == "read":
            raw_paths = [resolved_path or request.path]
        elif (
            kind == "write"
            and policy.allow_write
            and isinstance(resolved_path, str)
            and Path(resolved_path).is_absolute()
        ):
            raw_paths = [resolved_path]
            for edit in getattr(request, "file_edits", None) or ():
                raw_paths.extend(
                    side.path for side in (edit.before, edit.after) if side is not None
                )
        else:
            return reject(feedback=f"{kind} の権限は許可されていません。")

        if any(policy.resolve(path) is None for path in raw_paths):
            return reject(feedback="作業ディレクトリ外または保護ファイルへのアクセスです。")
        if getattr(request, "managed_approval_required", False):
            return no_result()
        return approve_once()

    return handle


@dataclass
class _RunState:
    turns: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    model: str | None = None
    finish_reason: str | None = None
    text: str = ""
    deltas: dict[str, list[str]] = field(default_factory=dict)  # まだ完成していない応答の断片
    partial_emitted: bool = False
    # 結果には ID しか無いので、呼び出しから名前を引く（並行した呼び出しは、違う順で終わることがある）
    tool_names: dict[str, str] = field(default_factory=dict)

    def observe(self, event: Any, request: AgentRequest) -> tuple[Status, str] | None:
        kind, data = event.type.value, event.data
        limits: CopilotLimits = request.limits
        if kind == "assistant.turn_start":
            self.turns += 1
            if self.turns > limits.max_turns:
                return "limit_exceeded", "max_turns"
        elif kind == "assistant.usage":
            self.model = data.model or self.model
            self.finish_reason = data.finish_reason or self.finish_reason
            for key in USAGE_KEYS:
                value = getattr(data, key, None)
                if isinstance(value, int) and not isinstance(value, bool):
                    self.usage[key] = self.usage.get(key, 0) + value
            if "input_tokens" in self.usage or "output_tokens" in self.usage:
                total = self.usage.get("input_tokens", 0) + self.usage.get("output_tokens", 0)
                self.usage["total_tokens"] = total
                if total >= limits.max_total_tokens:
                    return "limit_exceeded", "max_total_tokens"
        elif kind == "session.model_change":
            self.model = data.new_model or self.model
        elif kind == "assistant.message_delta" and not event.agent_id:
            self.deltas.setdefault(data.message_id, []).append(data.delta_content)
        elif kind == "assistant.message" and not event.agent_id:
            text = data.content or "".join(self.deltas.get(data.message_id, ()))
            self.deltas.pop(data.message_id, None)
            if data.content:
                self.text = data.content
            if text:
                request.emit("text", text)
        elif kind == "tool.execution_start":
            self.tool_names[data.tool_call_id] = data.tool_name
            request.emit("tool", data.tool_name, input=data.arguments)
        elif kind == "tool.execution_complete":
            output = data.result.content if data.result is not None else ""
            if not data.success and data.error is not None:
                output = data.error.message or output
            request.emit(
                "tool_result",
                self.tool_names.get(data.tool_call_id, UNKNOWN_TOOL),
                output=output,
                is_error=not data.success,
            )
        elif kind == "session.idle" and getattr(data, "aborted", False) and not event.agent_id:
            return "failed", "aborted"
        elif kind == "session.error":
            return "failed", "session.error"
        elif kind == "session.shutdown":
            return "failed", f"session.shutdown:{data.shutdown_type.value}"
        return None

    def emit_partial(self, request: AgentRequest) -> None:
        """完成しなかった応答を 1 回だけ流す。断片は `result()` が本文に使うので消さない。"""
        if self.partial_emitted:
            return
        self.partial_emitted = True
        for parts in self.deltas.values():
            if text := "".join(parts):
                request.emit("text", text)

    def result(self, status: Status, reason: str, session_id: str) -> AgentResult:
        partial = next(reversed(self.deltas.values()), [])
        extra = {"finish_reason": self.finish_reason} if self.finish_reason else {}
        return AgentResult(
            status=status,
            terminal_reason=reason,
            session_id=session_id,
            model=self.model,
            num_turns=self.turns,
            usage=self.usage,
            text=self.text or "".join(partial),
            extra=extra,
        )


@dataclass(frozen=True)
class _SendCompleted:
    response: Any


async def _send_and_observe(session: Any, request: AgentRequest) -> AgentResult:
    events: asyncio.Queue[Any] = asyncio.Queue()
    state = _RunState()

    async def send_prompt() -> None:
        try:
            # 実行時間は共通層が計測する。SDK 自体の既定の 60 秒は適用しない。
            response = await session.send_and_wait(request.prompt, timeout=float("inf"))
        except Exception as exc:
            events.put_nowait(exc)
        else:
            events.put_nowait(_SendCompleted(response))

    # 完了は SDK が送信内容と関連付けて判断する。応答待ちの間も上限を監視する。
    unsubscribe = session.on(events.put_nowait)
    needs_abort = True
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(send_prompt)
            outcome = None
            while outcome is None:
                event = await events.get()
                if isinstance(event, Exception):
                    outcome = ("failed", "send_error")
                elif isinstance(event, _SendCompleted):
                    if event.response is not None and event.response.data.content:
                        state.text = event.response.data.content
                    outcome = ("success", "completed")
                else:
                    outcome = state.observe(event, request)
            tasks.cancel_scope.cancel()
        state.emit_partial(request)
        status, reason = outcome
        needs_abort = status == "limit_exceeded" or reason == "send_error"
        request.emit("result", reason, status=status)
        return state.result(status, reason, session.session_id)
    finally:
        unsubscribe()
        try:
            # タイムアウトなどのキャンセルと例外は、上の emit_partial を通らずにここへ来る
            state.emit_partial(request)
        finally:
            if needs_abort:
                await _abort(session)


async def _abort(session: Any) -> None:
    with anyio.move_on_after(ABORT_TIMEOUT, shield=True):
        # コンテキスト終了時には client.stop() でランタイムを停止する。
        with contextlib.suppress(Exception):
            await session.abort()


async def _stop_client(client: Any) -> None:
    with anyio.CancelScope(shield=True):
        try:
            with anyio.fail_after(STOP_TIMEOUT):
                await client.stop()
        except Exception:
            await client.force_stop()


class CopilotCore(Core[CopilotConfig, CopilotProvider, CopilotLimits, None]):
    name = "copilot"
    sdk_module = "copilot"  # run() で import する名前（起動時の検査に使う）
    sdk_extra = "copilot"
    capabilities = CoreCapabilities(
        can_disable_shell=True,
        protection="pre-deny",
        system_prompt="native",
        tool_guidance="ファイルは view / grep / glob で読み取り、書き込みは create / edit を使う。",
    )

    def parse_config(self, raw: dict, checker: Checker, key: str) -> CopilotConfig:
        checker.table(raw, key, {"use_logged_in_user"})
        use_login = None
        if "use_logged_in_user" in raw:
            use_login = checker.boolean(raw["use_logged_in_user"], f"{key}.use_logged_in_user")
        return CopilotConfig(use_logged_in_user=use_login)

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> CopilotProvider:
        checker.table(
            raw, key, {"type", "base_url", "wire_api", "api_key_env", "azure_api_version"}
        )
        provider_type = checker.string(raw.get("type"), f"{key}.type")
        if provider_type not in {"openai", "azure", "anthropic"}:
            checker.fail(f"{key}.type", "openai / azure / anthropic のいずれかが必要です")
        base_url = checker.string(raw.get("base_url"), f"{key}.base_url")
        try:
            url = urlsplit(base_url)
            valid_url = (
                url.scheme in {"http", "https"}
                and bool(url.hostname)
                and not any(char.isspace() for char in base_url)
                and url.username is None
                and url.port != 0
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            checker.fail(f"{key}.base_url", "HTTP(S) URL が必要です")
        if provider_type == "azure" and (url.path not in ("", "/") or url.query or url.fragment):
            checker.fail(f"{key}.base_url", "azure の URL にはホストまでを指定してください")

        wire_api = raw.get("wire_api")
        if wire_api is not None and (
            provider_type == "anthropic" or wire_api not in ("completions", "responses")
        ):
            checker.fail(
                f"{key}.wire_api", "openai / azure の completions または responses が必要です"
            )
        api_key_env = raw.get("api_key_env")
        if api_key_env is not None and (
            not isinstance(api_key_env, str)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", api_key_env)
        ):
            checker.fail(f"{key}.api_key_env", "環境変数名が必要です")
        azure_api_version = None
        if "azure_api_version" in raw:
            if provider_type != "azure":
                checker.fail(f"{key}.azure_api_version", "azure プロバイダ専用です")
            azure_api_version = checker.string(raw["azure_api_version"], f"{key}.azure_api_version")
        return CopilotProvider(provider_type, base_url, api_key_env, wire_api, azure_api_version)

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> CopilotLimits:
        checker.table(raw, key, {"max_turns", "max_total_tokens"})
        return CopilotLimits(
            max_turns=int(checker.positive(raw.get("max_turns"), f"{key}.max_turns", True)),
            max_total_tokens=int(
                checker.positive(raw.get("max_total_tokens"), f"{key}.max_total_tokens", True)
            ),
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> None:
        checker.table(raw, key, set())

    async def run(self, request: AgentRequest) -> AgentResult:
        try:
            from copilot import CopilotClient, PermissionNoResult
            from copilot.rpc import PermissionDecisionApproveOnce, PermissionDecisionReject
        except ImportError as exc:
            raise RuntimeError(INSTALL_HINT) from exc

        config: CopilotConfig = request.core_config or CopilotConfig()
        provider: CopilotProvider | None = request.provider
        provider_options = provider.sdk_options() if provider is not None else None
        github_token = None
        if provider is None:
            github_token = next(
                (value for key in TOKEN_ENVS if (value := os.environ.get(key, "").strip())),
                None,
            )
        use_login = config.use_logged_in_user
        if use_login is None:
            use_login = provider is None and github_token is None
        if provider is None and not use_login and not github_token:
            raise RuntimeError(
                f"{' / '.join(TOKEN_ENVS)} のいずれかを設定してください（{env_hint()}）"
            )

        policy = FilePolicy(
            workdir=request.workdir.resolve(),
            protected_paths=tuple(path.resolve() for path in request.protected_paths),
            allow_write=request.access == "workspace-write",
        )
        client = CopilotClient(github_token=github_token, use_logged_in_user=use_login)
        try:
            session = await client.create_session(
                model=request.model_id,
                working_directory=str(policy.workdir),
                provider=provider_options,
                available_tools=[f"builtin:{name}" for name in policy.tools()],
                excluded_tools=list(SHELL_TOOLS),
                system_message={"mode": "append", "content": request.system_prompt}
                if request.system_prompt
                else None,
                streaming=True,
                enable_config_discovery=False,
                enable_file_hooks=False,
                enable_skills=False,
                on_permission_request=_make_permission_handler(
                    policy,
                    PermissionDecisionApproveOnce,
                    PermissionDecisionReject,
                    PermissionNoResult,
                ),
                hooks={"on_pre_tool_use": policy.pre_tool_use},
            )
            if session.session_id:
                request.emit("session", "", session_id=session.session_id)
            return await _send_and_observe(session, request)
        finally:
            await _stop_client(client)


CORE = CopilotCore()
