"""Claude Agent SDK（claude-agent-sdk）をラップするコア。

- SDK は run() の中で遅延 import する（extra `claude` が無くても設定の読み込みやテストはできる）
- 保護ファイルは PreToolUse フックと disallowed_tools の deny ルールで事前に拒否する（pre-deny）
- 書き込み範囲（writable_paths）と読み取り範囲（readable_paths）も PreToolUse フックで事前に拒否する
- access="full" だけは、普段の Claude Code と同じ道具と設定を渡す（シェルの禁止コマンドは shell_guard.py）
- 1 回の run() は常に新しいセッション（query() は resume しない）
- タイムアウトは共通層（common.run）が強制する
"""

from __future__ import annotations

import dataclasses
import fnmatch
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentflow.common.interface import (
    AgentRequest,
    AgentResult,
    Core,
    CoreCapabilities,
    ErrorKind,
)
from agentflow.common.tool_output import UNKNOWN_TOOL, output_text
from agentflow.common.validate import Checker
from agentflow.cores.claude.shell_guard import denied_command

INSTALL_HINT = (
    "claude-agent-sdk がありません。agentflow の extra を足して入れ直してください"
    "（`--extra claude`。uv tool なら `[claude]`）"
)

# access ごとにモデルへ見せるツール。tools= で列挙し、シェル（Bash）などは見せない。
TOOLS: dict[str, list[str]] = {
    "read-only": ["Read", "Glob", "Grep"],
    "workspace-write": ["Read", "Write", "Edit", "Glob", "Grep"],
    # 質問は agentflow の質問ツールに一本化するので、AskUserQuestion は渡さない
    "full": [
        *("Read", "Write", "Edit", "NotebookEdit", "Glob", "Grep"),
        *("Bash", "Skill", "Agent", "WebFetch", "WebSearch"),
    ],
}
# フックで引数を検査するツール（ファイルに触れるもの全部）。
HOOK_MATCHER = "Read|Write|Edit|MultiEdit|NotebookEdit|Glob|Grep"
# フックで書き込み範囲を検査するツール（ファイルを変えるもの全部）。
WRITE_MATCHER = "Write|Edit|MultiEdit|NotebookEdit"
# フックで読み取り範囲を検査するツール。編集は今の中身と突き合わせるので、読み取りにも当たる。
READ_MATCHER = "Read|Glob|Grep|Edit|MultiEdit|NotebookEdit"
# glob のうち、起点のフォルダの外へ出うる書き方（`..`、`{` の中の絶対パス）。
ESCAPING_GLOB = re.compile(r"\.\.|[{,]\s*(?:[/~]|[A-Za-z]:)")
PATH_KEYS = ("file_path", "path", "notebook_path")
PATTERN_KEYS = ("glob", "pattern")
# どのリポジトリにもあり、秘密を含まない名前。名前の一致では止めず、同じパスのときだけ保護する。
COMMON_NAMES = {".gitignore"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# ResultMessage.subtype のうち、上限で止まったもの。
LIMIT_SUBTYPES = frozenset({"error_max_turns", "error_max_budget_usd"})
# 作業は終わったが、答えが求めた形にならなかったとき（answer_schema）。
ANSWER_SUBTYPE = "error_max_structured_output_retries"
DEFAULT_API_KEY_ENV = "ANTHROPIC_API_KEY"
# CLI の出力 1 行の上限。SDK の既定は 1MB で、超えると run() ごと落ちる。CLI は Read した画像を
# base64 で 1 行に 2 回入れるので、既定では約 390KB の画像で超える。
MAX_BUFFER_SIZE = 32 * 1024 * 1024
# アカウントに繋いだ claude.ai のコネクタ（Gmail など）を外す。setting_sources=[] では外れない。
NO_CONNECTORS = {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}


@dataclass(frozen=True)
class ClaudeLimits:
    max_turns: int
    max_budget_usd: float


@dataclass(frozen=True)
class ClaudeOptions:
    effort: str | None = None


@dataclass(frozen=True)
class ClaudeProvider:
    """api_key_env: API キーを読む環境変数名。base_url: ANTHROPIC_BASE_URL に渡す（省略可）。"""

    api_key_env: str = DEFAULT_API_KEY_ENV
    base_url: str = ""


# ---------------------------------------------------------------------------
# 保護ファイルの判定（PreToolUse フック）
# ---------------------------------------------------------------------------


def _resolve(raw: str, workdir: Path) -> Path:
    path = Path(raw.replace("\\", "/")).expanduser()
    return (path if path.is_absolute() else workdir / path).resolve()


def protected_hit(
    tool_input: dict, workdir: Path, protected: tuple[Path, ...], *, exact: bool = False
) -> Path | None:
    """ツール引数が保護ファイルを指していれば、そのパスを返す。exact なら、同じパスのときだけ該当にする。

    - file_path / path / notebook_path: 解決後のパスが一致するか、ファイル名が一致すれば該当
    - Grep / Glob の glob / pattern: 保護ファイルの名前を含むか、ファイル名に glob が一致すれば該当
      （例: `state.json` に対する `**/state.*`。`*.json` のような広い glob も止める）
    - 除外の glob（`!` で始まる）と、名前を絞らない glob（`dir/**`）は、glob の無い検索と同じなので止めない
      （検索の結果からは deny ルールが外す）
    """
    if not protected:
        return None
    if exact:
        paths = {str(p).lower(): p for p in protected}
        raws = [tool_input.get(key) for key in PATH_KEYS]
        hits = (
            paths.get(str(_resolve(r, workdir)).lower()) for r in raws if r and isinstance(r, str)
        )
        return next((hit for hit in hits if hit is not None), None)
    names = {p.name.lower(): p for p in protected if p.name.lower() not in COMMON_NAMES}
    for key in PATH_KEYS:
        raw = tool_input.get(key)
        if not isinstance(raw, str) or not raw:
            continue
        resolved = _resolve(raw, workdir)
        if resolved in protected:
            return resolved
        if resolved.name.lower() in names:
            return names[resolved.name.lower()]
    for key in PATTERN_KEYS:
        raw = tool_input.get(key)
        if not isinstance(raw, str) or not raw:
            continue
        pattern = raw.replace("\\", "/").lower()
        if pattern.startswith("!"):
            continue
        for name, path in names.items():
            if name in pattern:
                return path
            tail = pattern.rsplit("/", 1)[-1]
            if tail.strip("*") and any(c in tail for c in "*?[") and fnmatch.fnmatch(name, tail):
                return path
    return None


def _deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def make_protect_hook(workdir: Path, protected: tuple[Path, ...], *, exact: bool = False):
    async def hook(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        del tool_use_id, context
        tool_input = input_data.get("tool_input") or {}
        if not isinstance(tool_input, dict):
            return {}
        if input_data.get("tool_name") == "Grep":  # pattern は正規表現で、パスではない
            tool_input = {k: v for k, v in tool_input.items() if k != "pattern"}
        hit = protected_hit(tool_input, workdir, protected, exact=exact)
        if hit is None:
            return {}
        return _deny(f"{hit.name} はアプリ専用のファイルなので、読み書きも検索もできません。")

    return hook


def outside_writable(tool_input: dict, workdir: Path, writable: tuple[Path, ...]) -> str | None:
    """書き込み先が許可した範囲の外なら、そのパスを返す（リンクと `..` は解決してから比べる）。

    パスの無い入力は、どこに書くか分からないので範囲外として扱う。
    """
    raws = [tool_input[k] for k in PATH_KEYS if isinstance(tool_input.get(k), str)]
    raws = [raw for raw in raws if raw]
    if not raws:
        return "（パスなし）"
    for raw in raws:
        resolved = _resolve(raw, workdir)
        if not any(resolved == root or root in resolved.parents for root in writable):
            return raw
    return None


def make_write_scope_hook(workdir: Path, writable: tuple[Path, ...]):
    async def hook(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        del tool_use_id, context
        tool_input = input_data.get("tool_input")
        target = outside_writable(
            tool_input if isinstance(tool_input, dict) else {}, workdir, writable
        )
        if target is None:
            return {}
        return _deny(
            f"{target} は書き込みを許可した範囲の外なので変更できません（読み取りはできます）。"
        )

    return hook


def make_command_hook(extra: tuple[tuple[str, ...], ...]):
    """シェルの禁止コマンドを拒否する。extra は、使う側が足した語の並び。"""

    async def hook(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        del tool_use_id, context
        tool_input = input_data.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        reason = denied_command(command, extra) if isinstance(command, str) else None
        return _deny(reason) if reason is not None else {}

    return hook


def outside_readable(
    tool_name: str, tool_input: dict, workdir: Path, readable: tuple[Path, ...]
) -> str | None:
    """読み取り先が許可した範囲の外なら、その指定を返す（リンクと `..` は解決してから比べる）。

    パスの無い検索は作業ディレクトリ全体を見るので、作業ディレクトリへの読み取りとして扱う。
    glob は、`*` などより前の部分が範囲の中にあるかで判定する。
    """
    raws = [raw for k in PATH_KEYS if isinstance(raw := tool_input.get(k), str) and raw]
    targets = [(raw, _resolve(raw, workdir)) for raw in raws] or [("（作業ディレクトリ）", workdir)]
    base = targets[0][1]
    # Grep の pattern は正規表現で、パスではない
    glob = tool_input.get({"Glob": "pattern", "Grep": "glob"}.get(tool_name, ""))
    if isinstance(glob, str) and glob:
        pattern = glob.replace("\\", "/")
        if ESCAPING_GLOB.search(pattern):
            return glob
        fixed = re.split(r"[*?\[{]", pattern, maxsplit=1)[0]
        fixed = fixed if fixed == pattern else fixed[: fixed.rfind("/") + 1]
        if fixed:
            targets.append((glob, _resolve(fixed, base)))
    for raw, resolved in targets:
        if not any(resolved == root or root in resolved.parents for root in readable):
            return raw
    return None


def make_read_scope_hook(workdir: Path, readable: tuple[Path, ...]):
    async def hook(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        del tool_use_id, context
        tool_input = input_data.get("tool_input")
        target = outside_readable(
            str(input_data.get("tool_name") or ""),
            tool_input if isinstance(tool_input, dict) else {},
            workdir,
            readable,
        )
        if target is None:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"{target} は読み取りを許可した範囲の外なので、読むことも検索もできません。"
                ),
            }
        }

    return hook


def deny_rules(workdir: Path, protected: tuple[Path, ...]) -> list[str]:
    """disallowed_tools に入れるパスの deny ルール（cwd 内は `./` 相対、外は `//` 絶対）。"""
    rules: list[str] = []
    for path in protected:
        try:
            spec = "./" + path.relative_to(workdir).as_posix()
        except ValueError:
            spec = "/" + path.as_posix()
        rules += [f"Read({spec})", f"Edit({spec})"]
    return rules


# ---------------------------------------------------------------------------
# 結果の変換
# ---------------------------------------------------------------------------


def normalize_usage(usage: dict | None) -> dict[str, int]:
    """ResultMessage.usage からトークン数（int のもの）だけを取り、total を足す。"""
    out = {
        k: v
        for k, v in (usage or {}).items()
        if isinstance(v, int) and not isinstance(v, bool) and k.endswith("_tokens")
    }
    if out:
        out["total_tokens"] = sum(
            out.get(k, 0)
            for k in (
                "input_tokens",
                "output_tokens",
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
            )
        )
    return out


def status_of(subtype: str | None, is_error: bool | None) -> str:
    if subtype in LIMIT_SUBTYPES:
        return "limit_exceeded"
    if subtype == ANSWER_SUBTYPE or (subtype == "success" and not is_error):
        return "success"
    return "failed"


def answer_of(msg: Any, status: str, wanted: bool) -> tuple[Any, str | None]:
    """構造化した答えと、得られなかった理由。形は Claude Code が確かめて、合うものだけを返す。"""
    if not wanted:
        return None, None
    if msg.subtype == ANSWER_SUBTYPE:
        return None, "答えが決めた形になりませんでした（Claude Code の聞き直しの上限）"
    if status != "success":
        return None, f"最後まで実行できなかったため、構造化した答えがありません（{msg.subtype}）"
    if msg.structured_output is None:
        return None, "構造化した答えがありません"
    return msg.structured_output, None


def error_kind_of(status: str, api_error_status: int | None, rejected: bool) -> ErrorKind | None:
    """失敗の理由がサービス側にあれば、その種類。rejected は利用上限の通知（RateLimitEvent）が来たか。"""
    if status != "failed":
        return None
    if api_error_status == 401:
        return "auth"
    if api_error_status == 429 or (rejected and api_error_status is None):
        return "usage_limit"
    if api_error_status is not None and api_error_status >= 500:
        return "overloaded"
    return None


# ---------------------------------------------------------------------------
# コア本体
# ---------------------------------------------------------------------------


class ClaudeCore(Core[dict, ClaudeProvider, ClaudeLimits, ClaudeOptions]):
    name = "claude"
    sdk_module = "claude_agent_sdk"  # run() で import する名前（起動時の検査に使う）
    sdk_extra = "claude"
    capabilities = CoreCapabilities(
        can_disable_shell=True,
        protection="pre-deny",
        system_prompt="native",
        tool_guidance="ファイルの読み書き・検索は Read / Write / Edit / Glob / Grep ツールで行う。",
        write_scope=True,
        read_scope=True,
        ask=True,
        full_access=True,
        answer_schema=True,
    )

    # --- 設定の検証 ---
    def parse_config(self, raw: dict, checker: Checker, key: str) -> dict:
        # 今はキーを持たない。読む設定（setting_sources）は access で決まり、設定では変えない。
        checker.table(raw, key, set())
        return {}

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> ClaudeProvider:
        checker.table(raw, key, {"api_key_env", "base_url"})
        api_key_env = (
            checker.string(raw["api_key_env"], f"{key}.api_key_env")
            if "api_key_env" in raw
            else DEFAULT_API_KEY_ENV
        )
        return ClaudeProvider(
            api_key_env=api_key_env,
            base_url=checker.optional_string(raw.get("base_url"), f"{key}.base_url"),
        )

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> ClaudeLimits:
        checker.table(raw, key, {"max_turns", "max_budget_usd"})
        return ClaudeLimits(
            max_turns=int(checker.positive(raw.get("max_turns"), f"{key}.max_turns", True)),
            max_budget_usd=float(
                checker.positive(raw.get("max_budget_usd"), f"{key}.max_budget_usd")
            ),
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> ClaudeOptions:
        checker.table(raw, key, {"effort"})
        effort = raw.get("effort")
        if effort is not None and effort not in EFFORTS:
            checker.fail(f"{key}.effort", f"{' / '.join(EFFORTS)} のいずれかが必要です")
        return ClaudeOptions(effort=effort)

    def call_cost_cap(self, limits: ClaudeLimits) -> float | None:
        return limits.max_budget_usd

    # --- 実行 ---
    def build_options(self, request: AgentRequest, sdk: Any) -> Any:
        limits: ClaudeLimits = request.limits
        options: ClaudeOptions = request.options or ClaudeOptions()
        provider: ClaudeProvider | None = request.provider
        tools = TOOLS[request.access]
        full = request.access == "full"
        env = dict(NO_CONNECTORS)
        if provider is not None:
            key = os.environ.get(provider.api_key_env)
            if not key:
                raise RuntimeError(
                    f"環境変数 {provider.api_key_env} が空です（.env か環境変数に API キーを置いてください）"
                )
            env["ANTHROPIC_API_KEY"] = key
            if provider.base_url:
                env["ANTHROPIC_BASE_URL"] = provider.base_url
        pre_tool_use: list[Any] = []
        disallowed: list[str] = []
        if request.protected_paths:
            pre_tool_use.append(
                sdk.HookMatcher(
                    matcher=HOOK_MATCHER,
                    # full では同じ名前の別のファイル（.gitignore など）を直すことも、広く検索することもある
                    hooks=[make_protect_hook(request.workdir, request.protected_paths, exact=full)],
                )
            )
            disallowed = deny_rules(request.workdir, request.protected_paths)
        if request.writable_paths is not None:
            pre_tool_use.append(
                sdk.HookMatcher(
                    matcher=WRITE_MATCHER,
                    hooks=[make_write_scope_hook(request.workdir, request.writable_paths)],
                )
            )
        if request.readable_paths is not None:
            pre_tool_use.append(
                sdk.HookMatcher(
                    matcher=READ_MATCHER,
                    hooks=[make_read_scope_hook(request.workdir, request.readable_paths)],
                )
            )
        if full:
            pre_tool_use.append(
                sdk.HookMatcher(matcher="Bash", hooks=[make_command_hook(request.denied_commands)])
            )
        allowed = list(tools)
        mcp_servers: dict[str, Any] = {}
        if (ask := request.ask) is not None:
            allowed.append(f"mcp__{ask.server}__{ask.tool}")  # 無いと許可が無いとして拒否される
            mcp_servers[ask.server] = {
                "type": "stdio",
                "command": ask.command,
                "args": list(ask.args),
                "timeout": int(ask.timeout_seconds * 1000),  # 既定では 30 分で切られる
                "alwaysLoad": True,  # 後から検索して読み込む扱いにしない
            }
        system_prompt: Any = request.system_prompt
        if full:
            # 道具の使い方や環境の説明を含む、Claude Code の既定の文に足す
            system_prompt = {"type": "preset", "preset": "claude_code"}
            if request.system_prompt:
                system_prompt["append"] = request.system_prompt
        output_format = None
        if request.answer_schema is not None:
            output_format = {"type": "json_schema", "schema": dict(request.answer_schema)}
        return sdk.ClaudeAgentOptions(
            model=request.model_id,
            system_prompt=system_prompt,
            tools=list(tools),
            allowed_tools=allowed,
            mcp_servers=mcp_servers,
            disallowed_tools=disallowed,
            # 利用者の設定の MCP サーバーは、許可リストに無く使えないので読み込まない
            strict_mcp_config=full,
            permission_mode="dontAsk" if full else "acceptEdits",
            cwd=str(request.workdir),
            max_turns=limits.max_turns,
            max_budget_usd=limits.max_budget_usd,
            setting_sources=["user", "project", "local"] if full else [],
            output_format=output_format,
            max_buffer_size=MAX_BUFFER_SIZE,
            hooks={"PreToolUse": pre_tool_use} if pre_tool_use else None,
            env=env,
            effort=options.effort,
        )

    async def run(self, request: AgentRequest) -> AgentResult:
        try:
            import claude_agent_sdk as sdk
        except ImportError as exc:
            raise RuntimeError(INSTALL_HINT) from exc

        sdk_options = self.build_options(request, sdk)
        init_model: str | None = None
        assistant_model: str | None = None
        session_id: str | None = None
        texts: list[str] = []
        # 結果のブロックには ID しか無いので、呼び出しから名前を引く
        tool_names: dict[str, str] = {}
        result_msg = None
        rejected: Any = None  # 利用上限に達したという通知（RateLimitInfo）
        try:
            async for message in sdk.query(prompt=request.prompt, options=sdk_options):
                if isinstance(message, sdk.SystemMessage) and message.subtype == "init":
                    init_model = message.data.get("model")
                    session_id = message.data.get("session_id") or session_id
                    if session_id:
                        request.emit("session", "", session_id=session_id)
                elif isinstance(message, sdk.AssistantMessage):
                    assistant_model = message.model or assistant_model
                    for block in message.content:
                        if isinstance(block, sdk.TextBlock):
                            texts.append(block.text)
                            request.emit("text", block.text)
                        elif isinstance(block, sdk.ToolUseBlock):
                            tool_names[block.id] = block.name
                            request.emit("tool", block.name, input=block.input)
                elif isinstance(message, sdk.UserMessage):
                    # 文字列の content はツールの結果ではない
                    for block in message.content if isinstance(message.content, list) else ():
                        if isinstance(block, sdk.ToolResultBlock):
                            request.emit(
                                "tool_result",
                                tool_names.get(block.tool_use_id, UNKNOWN_TOOL),
                                output=output_text(block.content),
                                is_error=bool(block.is_error),
                            )
                elif isinstance(message, sdk.RateLimitEvent):
                    info = message.rate_limit_info
                    rejected = info if info.status == "rejected" else None
                elif isinstance(message, sdk.ResultMessage):
                    result_msg = message
        except sdk.ClaudeSDKError:
            # SDK はエラーの ResultMessage を渡したあとに ResultError を投げる。結果（費用と終了理由）は
            # もう届いているので、例外を捨てて結果を返す。届いていなければ本当の異常。
            if result_msg is None:
                raise
        result = self.to_result(result_msg, init_model, assistant_model, session_id, texts, request)
        if result_msg is None:
            return result
        kind = error_kind_of(result.status, result_msg.api_error_status, rejected is not None)
        return dataclasses.replace(
            result,
            error_kind=kind,
            retry_at=rejected.resets_at if rejected and kind == "usage_limit" else None,
        )

    def to_result(
        self,
        msg: Any,
        init_model: str | None,
        assistant_model: str | None,
        session_id: str | None,
        texts: list[str],
        request: AgentRequest,
    ) -> AgentResult:
        if msg is None:
            return AgentResult(
                status="failed",
                terminal_reason="no_result",
                session_id=session_id,
                model=assistant_model or init_model,
                text="\n".join(texts),
                extra={"init_model": init_model},
            )
        canonical = list((msg.model_usage or {}).keys())
        status = status_of(msg.subtype, msg.is_error)
        answer, answer_error = answer_of(msg, status, request.answer_schema is not None)
        request.emit(
            "result",
            f"subtype={msg.subtype} turns={msg.num_turns} cost=${msg.total_cost_usd}",
            status=status,
        )
        denials = [
            d.get("tool_name") if isinstance(d, dict) else getattr(d, "tool_name", str(d))
            for d in (msg.permission_denials or [])
        ]
        return AgentResult(
            status=status,  # type: ignore[arg-type]
            terminal_reason=msg.terminal_reason or msg.subtype or status,
            session_id=msg.session_id or session_id,
            model=assistant_model or (canonical[0] if canonical else None) or init_model,
            num_turns=msg.num_turns,
            usage=normalize_usage(msg.usage),
            cost_usd=msg.total_cost_usd,
            answer=answer,
            answer_error=answer_error,
            text=msg.result if isinstance(msg.result, str) and msg.result else "\n".join(texts),
            extra={
                "init_model": init_model,
                "canonicalModel": canonical,
                "subtype": msg.subtype,
                "is_error": msg.is_error,
                "stop_reason": msg.stop_reason,
                "sdk_duration_ms": msg.duration_ms,
                "duration_api_ms": msg.duration_api_ms,
                "permission_denials": denials,
                "errors": list(msg.errors or []),
                "api_error_status": msg.api_error_status,
            },
        )


CORE = ClaudeCore()
