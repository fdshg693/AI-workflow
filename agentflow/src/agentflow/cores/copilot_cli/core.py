"""GitHub Copilot CLI（`copilot` コマンド）を `-p` の非対話モードで子プロセスとして 1 回起動する。

SDK コア（cores/copilot）と違い、extra を要らず、手元に入っている `copilot` とその認証を使う。
ユーザーの `~/.copilot` は使わず、専用の `COPILOT_HOME`（ログディレクトリの下の HOME_NAME）で動かす。
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import signal
import subprocess
import uuid
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import anyio
from anyio.abc import ByteReceiveStream, Process
from anyio.streams.buffered import BufferedByteReceiveStream

from agentflow.common.interface import AgentRequest, AgentResult, Core, CoreCapabilities, Status
from agentflow.common.paths import core_home, env_hint
from agentflow.common.tool_output import UNKNOWN_TOOL, output_text
from agentflow.common.validate import Checker

INSTALL_HINT = (
    "GitHub Copilot CLI を入れてください（`brew install --cask copilot-cli` または "
    "`pnpm add -g @github/copilot`）。別の場所にある場合は [cores.copilot_cli] command にパスを書いてください"
)
# ユーザーの ~/.copilot（MCP・指示・プラグイン・メモリ）から切り離した専用の home。logs/ と同じく gitignore 済み
HOME_NAME = "copilot_cli_home"  # ログディレクトリの下に置く専用 COPILOT_HOME の名前
PROVIDER_TYPES = ("openai", "azure", "anthropic", "google")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# モデルに見せるツール（CLI 1.0.125 で確認）。知らない名前は黙って無視されるので、モデル系統ごとの名前を並べる
# （Claude 系: create / edit、GPT 系: apply_patch）。shell・Web・ask_user・サブエージェントは見せない。
# 検索ツール（grep / rg）は見せない: `read(<path>)` の拒否は引数のパスにしか効かず、
# ディレクトリ全体の検索で保護ファイル（state ファイル・.env など）の中身が返るため
READ_TOOLS = ("view", "glob")
WRITE_TOOLS = ("create", "edit", "apply_patch")
# 安全側に固定するフラグ。ユーザー設定（指示ファイル・組み込み MCP・自動更新・履歴同期・質問フォーム）を切る
FIXED_FLAGS = (
    "--no-custom-instructions",
    "--disable-builtin-mcps",
    "--no-auto-update",
    "--sync-session=off",
    "--no-ask-user",
)
# 親から引き継がない環境変数。権限の全許可・暗黙の BYOK・別の home へのフォールバックを防ぐ
DROPPED_ENVS = frozenset(
    {
        "COPILOT_HOME",
        "COPILOT_ALLOW_ALL",
        "COPILOT_ASSISTED_APPROVAL",
        "COPILOT_MODEL",
        "COPILOT_PROVIDERS_CONFIG",
    }
)
DROPPED_ENV_PREFIX = "COPILOT_PROVIDER_"
SECRET_ENV = re.compile(r"(API_KEY|_KEY|TOKEN|SECRET|PASSWORD)$", re.IGNORECASE)
USAGE_KEYS = {
    "inputTokens": "input_tokens",
    "outputTokens": "output_tokens",
    "cacheReadTokens": "cache_read_tokens",
    "cacheWriteTokens": "cache_write_tokens",
    "reasoningTokens": "reasoning_tokens",
}
STOP_SECONDS = 5.0  # 止めるときに SIGTERM から kill までに待つ秒数
MAX_LINE_BYTES = 64 * 1024 * 1024
STDERR_TAIL_CHARS = 4000
AUTH_HINT = (
    "認証は COPILOT_GITHUB_TOKEN / GH_TOKEN / GITHUB_TOKEN、GitHub CLI のログイン（gh auth login）、"
    "または `COPILOT_HOME={home} copilot login` のいずれか"
)


@dataclass(frozen=True)
class CopilotCliConfig:
    command: str = "copilot"


@dataclass(frozen=True)
class CopilotCliLimits:
    max_turns: int
    max_total_tokens: int


@dataclass(frozen=True)
class CopilotCliProvider:
    """BYOK。CLI の `COPILOT_PROVIDER_*` 環境変数に対応づける（`copilot help providers-env`）。"""

    type: str
    base_url: str
    api_key_env: str | None = None
    wire_api: str | None = None
    azure_api_version: str | None = None

    def env(self) -> dict[str, str]:
        env = {"COPILOT_PROVIDER_TYPE": self.type, "COPILOT_PROVIDER_BASE_URL": self.base_url}
        if self.api_key_env:
            api_key = os.environ.get(self.api_key_env, "").strip()
            if not api_key:
                raise RuntimeError(
                    f"環境変数 {self.api_key_env} を設定してください（{env_hint()}）"
                )
            env["COPILOT_PROVIDER_API_KEY"] = api_key
        if self.wire_api:
            env["COPILOT_PROVIDER_WIRE_API"] = self.wire_api
        if self.azure_api_version:
            env["COPILOT_PROVIDER_AZURE_API_VERSION"] = self.azure_api_version
        return env


def resolve_command(command: str) -> str:
    """`copilot` の実体。無ければインストール方法を添えた RuntimeError（Windows の .cmd シムも which で解決する）。"""
    resolved = shutil.which(command)
    if resolved is None:
        raise RuntimeError(f"Copilot CLI が見つかりません: {command!r}。{INSTALL_HINT}")
    return resolved


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def deny_rules(workdir: Path, protected_paths: tuple[Path, ...]) -> list[str]:
    """保護ファイルの読み書きを事前に拒否する `--deny-tool` の規則。

    作業ディレクトリ内は相対パスで書く（macOS の /tmp → /private/tmp のように、絶対パスの文字列が一致しないことがある）。
    """
    rules: list[str] = []
    for path in protected_paths:
        try:
            target = path.relative_to(workdir).as_posix()
        except ValueError:
            target = path.as_posix()
        rules += [f"read({target})", f"write({target})"]
    return rules


def build_argv(
    binary: str,
    request: AgentRequest,
    session_id: str,
    log_dir: Path,
    secret_envs: list[str],
) -> list[str]:
    """`copilot` の引数。権限・保護に関わるフラグは固定で、設定では変えさせない。"""
    tools = READ_TOOLS + WRITE_TOOLS if request.access == "workspace-write" else READ_TOOLS
    argv = [
        binary,
        f"--prompt={request.prompt}",  # `-` で始まるプロンプトをフラグと取り違えさせない
        "--output-format",
        "json",
        "--session-id",
        session_id,
        "-C",
        str(request.workdir),
        "--model",
        request.model_id,
        "--log-dir",
        str(log_dir),
        "--allow-all-tools",
        *FIXED_FLAGS,
    ]
    if secret_envs:
        argv.append(f"--secret-env-vars={','.join(secret_envs)}")
    # 可変長の値を取るフラグは最後に置き、後ろのフラグを値として食わせない
    rules = deny_rules(request.workdir, request.protected_paths)
    if rules:
        argv += ["--deny-tool", *rules]
    argv += ["--available-tools", *tools]
    return argv


def build_env(home: Path, provider: CopilotCliProvider | None) -> dict[str, str]:
    """子プロセスの環境変数。親の環境（.env を含む）を渡し、home・BYOK だけ差し替える。"""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in DROPPED_ENVS and not key.startswith(DROPPED_ENV_PREFIX)
    }
    env["COPILOT_HOME"] = str(home)
    if provider is not None:
        env.update(provider.env())
    return env


def secret_env_names(env: dict[str, str]) -> list[str]:
    """shell・MCP の環境から外し、出力で伏せる環境変数（他のコアの API キーなど）。"""
    return sorted(key for key in env if ENV_NAME.fullmatch(key) and SECRET_ENV.search(key))


class SessionUsage:
    """専用 home の `session-state/<id>/events.jsonl` から `session.usage_record` のトークン数を読み足す。

    stdout の JSONL には入力トークンが出ない（`assistant.message` の outputTokens だけ）ので、
    CLI が同時に書くセッションの記録を追いかけて読む。書きかけの行は次に読む。
    """

    def __init__(self, path: Path):
        self.path = path
        self._offset = 0
        self.records = 0
        self.usage: dict[str, int] = {}

    def sync(self) -> None:
        try:
            with self.path.open("rb") as file:
                file.seek(self._offset)
                chunk = file.read()
        except OSError:
            return
        end = chunk.rfind(b"\n")
        if end < 0:
            return
        self._offset += end + 1
        for line in chunk[: end + 1].splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("type") != "session.usage_record":
                continue
            usage = (event.get("data") or {}).get("usage")
            if not isinstance(usage, dict):
                continue
            self.records += 1
            for theirs, ours in USAGE_KEYS.items():
                if (value := _int(usage.get(theirs))) is not None:
                    self.usage[ours] = self.usage.get(ours, 0) + value


@dataclass
class _RunState:
    """stdout の JSONL を 1 行ずつ受けて、進捗・上限・結果を組み立てる。知らないイベントは無視する。"""

    request: AgentRequest
    session_usage: SessionUsage
    turns: int = 0
    message_output_tokens: int = 0
    model: str | None = None
    text: str = ""
    cli_version: str | None = None
    started_session_id: str | None = None
    already_in_use: bool | None = None
    tool_failures: int = 0
    # 結果には ID しか無いので、呼び出しから名前を引く（並行した呼び出しは、違う順で終わることがある）
    tool_names: dict[str, str] = field(default_factory=dict)
    non_json_lines: int = 0
    errors: list[str] = field(default_factory=list)
    result: dict[str, Any] | None = None

    def usage(self) -> dict[str, int]:
        if self.session_usage.records:
            usage = dict(self.session_usage.usage)
        elif self.message_output_tokens:
            usage = {"output_tokens": self.message_output_tokens}  # セッションの記録が読めないとき
        else:
            return {}
        usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        return usage

    def feed(self, raw: bytes) -> str | None:
        """1 行を解釈する。上限を超えたらその理由（max_turns / max_total_tokens）を返す。"""
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            return None
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if not isinstance(event, dict):
            self.non_json_lines += 1  # 起動時の警告など。捨てずに数だけ残す
            return None
        kind = event.get("type")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        limits: CopilotCliLimits = self.request.limits
        if kind == "session.start":
            self.cli_version = data.get("copilotVersion") or self.cli_version
            self.started_session_id = data.get("sessionId")
            if self.started_session_id:
                self.request.emit("session", "", session_id=self.started_session_id)
            self.already_in_use = data.get("alreadyInUse")
        elif kind == "session.model_change":
            self.model = data.get("newModel") or self.model
        elif kind == "assistant.turn_start":
            self.turns += 1
            if self.turns > limits.max_turns:
                return "max_turns"
        elif kind == "assistant.message":
            self.model = data.get("model") or self.model
            self.message_output_tokens += _int(data.get("outputTokens")) or 0
            content = data.get("content")
            if isinstance(content, str) and content:
                self.text = content
                self.request.emit("text", content)
            # usage_record は assistant.message より前にセッションの記録へ書かれる
            self.session_usage.sync()
            if self.usage().get("total_tokens", 0) >= limits.max_total_tokens:
                return "max_total_tokens"
        elif kind == "tool.execution_start":
            name = str(data.get("toolName") or "?")
            self.tool_names[str(data.get("toolCallId"))] = name
            self.request.emit("tool", name, input=data.get("arguments"))
        elif kind == "tool.execution_complete":
            self._tool_done(data)
        elif kind in ("session.error", "session.warning") and data.get("message"):
            self.errors.append(f"{kind}: {data['message']}")
        elif kind == "result":
            self.result = event
        return None

    def _tool_done(self, data: dict[str, Any]) -> None:
        failed = data.get("success") is False
        result, error = data.get("result"), data.get("error")
        output = output_text(result.get("content") if isinstance(result, dict) else result)
        if failed:
            self.tool_failures += 1
            # 失敗でも result が付くことがある
            message = error.get("message") if isinstance(error, dict) else error
            output = output_text(message) or output
        name = self.tool_names.get(str(data.get("toolCallId")), UNKNOWN_TOOL)
        self.request.emit("tool_result", name, output=output, is_error=failed)


class _Tail:
    """stderr の末尾だけを残す（パイプを詰まらせないよう、読み続けて捨てる）。"""

    def __init__(self, limit: int = STDERR_TAIL_CHARS):
        self._chunks: deque[str] = deque()
        self._size = 0
        self._limit = limit

    def add(self, text: str) -> None:
        self._chunks.append(text)
        self._size += len(text)
        while self._size - len(self._chunks[0]) >= self._limit:
            self._size -= len(self._chunks.popleft())

    def text(self) -> str:
        return "".join(self._chunks)[-self._limit :]


async def _drain(stream: ByteReceiveStream | None, tail: _Tail) -> None:
    if stream is None:
        return
    with suppress(anyio.EndOfStream, anyio.ClosedResourceError, anyio.BrokenResourceError):
        async for chunk in stream:
            tail.add(chunk.decode("utf-8", errors="replace"))


def _process_options() -> dict[str, Any]:
    """シェルや MCP の孫プロセスごと止められるよう、新しいプロセスグループで起動する。"""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _signal_group(process: Process, sig: int) -> None:
    with suppress(ProcessLookupError, PermissionError, OSError):
        if os.name == "nt":
            process.kill() if sig == getattr(signal, "SIGKILL", None) else process.terminate()
        else:
            os.killpg(process.pid, sig)


async def _stop(process: Process) -> None:
    """SIGTERM（Step 1 で abort して exit 143 になるのを確認）→ 待つ → kill。キャンセルされても最後まで行う。"""
    with anyio.CancelScope(shield=True):
        if process.returncode is None:
            _signal_group(process, signal.SIGTERM)
            with anyio.move_on_after(STOP_SECONDS):
                await process.wait()
        kill = getattr(signal, "SIGKILL", signal.SIGTERM)
        if process.returncode is None:
            _signal_group(process, kill)
            with anyio.move_on_after(STOP_SECONDS):
                await process.wait()
        _signal_group(process, kill)  # 親が終わっても残った孫プロセス


async def _launch(argv: list[str], cwd: Path, env: dict[str, str]) -> Process:
    try:
        return await anyio.open_process(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,  # パイプの stdin はプロンプトに足されるので渡さない
            **_process_options(),
        )
    except OSError as exc:
        if exc.errno == errno.E2BIG or getattr(exc, "winerror", None) == 206:
            length = len(argv[1])
            raise RuntimeError(
                f"プロンプトが長すぎて Copilot CLI を起動できません（引数 {length} 文字。OS の引数長の上限）"
            ) from exc
        raise RuntimeError(f"Copilot CLI を起動できません: {argv[0]}: {exc}") from exc


class CopilotCliCore(Core[CopilotCliConfig, CopilotCliProvider, CopilotCliLimits, None]):
    name = "copilot_cli"
    capabilities = CoreCapabilities(
        can_disable_shell=True,
        protection="pre-deny",
        system_prompt="prepend",
        tool_guidance=(
            "ファイルは view / glob で読み取る（検索ツールは無い）。書き込みは create / edit か apply_patch を使う。"
            "create は親フォルダを作れないので、新しいフォルダが要るときは apply_patch を使うか、既存のフォルダに置く。"
        ),
    )

    def parse_config(self, raw: dict, checker: Checker, key: str) -> CopilotCliConfig:
        checker.table(raw, key, {"command"})
        if "command" in raw:
            return CopilotCliConfig(command=checker.string(raw["command"], f"{key}.command"))
        return CopilotCliConfig()

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> CopilotCliProvider:
        checker.table(
            raw, key, {"type", "base_url", "wire_api", "api_key_env", "azure_api_version"}
        )
        provider_type = checker.string(raw.get("type"), f"{key}.type")
        if provider_type not in PROVIDER_TYPES:
            checker.fail(f"{key}.type", f"{' / '.join(PROVIDER_TYPES)} のいずれかが必要です")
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
        wire_api = raw.get("wire_api")
        if wire_api is not None and (
            provider_type not in ("openai", "azure") or wire_api not in ("completions", "responses")
        ):
            checker.fail(
                f"{key}.wire_api", "openai / azure の completions または responses が必要です"
            )
        api_key_env = raw.get("api_key_env")
        if api_key_env is not None and (
            not isinstance(api_key_env, str) or not ENV_NAME.fullmatch(api_key_env)
        ):
            checker.fail(f"{key}.api_key_env", "環境変数名が必要です")
        azure_api_version = None
        if "azure_api_version" in raw:
            if provider_type != "azure":
                checker.fail(f"{key}.azure_api_version", "azure プロバイダ専用です")
            azure_api_version = checker.string(raw["azure_api_version"], f"{key}.azure_api_version")
        return CopilotCliProvider(provider_type, base_url, api_key_env, wire_api, azure_api_version)

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> CopilotCliLimits:
        checker.table(raw, key, {"max_turns", "max_total_tokens"})
        return CopilotCliLimits(
            max_turns=int(checker.positive(raw.get("max_turns"), f"{key}.max_turns", True)),
            max_total_tokens=int(
                checker.positive(raw.get("max_total_tokens"), f"{key}.max_total_tokens", True)
            ),
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> None:
        checker.table(raw, key, set())

    async def run(self, request: AgentRequest) -> AgentResult:
        config: CopilotCliConfig = request.core_config or CopilotCliConfig()
        binary = resolve_command(config.command)
        provider: CopilotCliProvider | None = request.provider
        home = core_home(request.log_dir, HOME_NAME).resolve()
        session_id = str(uuid.uuid4())  # 既存 ID と一致すると resume になるので、毎回新しく作る
        request.emit("session", "", session_id=session_id, copilot_home=str(home))
        log_dir = home / "agentflow-logs" / session_id
        log_dir.mkdir(parents=True, exist_ok=True)
        env = build_env(home, provider)
        argv = build_argv(binary, request, session_id, log_dir, secret_env_names(env))
        state = _RunState(
            request, SessionUsage(home / "session-state" / session_id / "events.jsonl")
        )
        stderr = _Tail()
        limit_reason: str | None = None

        # 起動中にキャンセルされても子プロセスの参照を失わないよう、起動だけは遮蔽する。
        # 遮蔽中に来たキャンセルは try の中で受け、子プロセスを止めてから再送出する
        with anyio.CancelScope(shield=True):
            process = await _launch(argv, request.workdir, env)
        try:
            await anyio.lowlevel.checkpoint_if_cancelled()
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(_drain, process.stderr, stderr)
                assert process.stdout is not None
                stdout = BufferedByteReceiveStream(process.stdout)
                while limit_reason is None:
                    try:
                        raw = await stdout.receive_until(b"\n", MAX_LINE_BYTES)
                    except anyio.IncompleteRead:
                        break  # 改行の無い最後の行は結果ではないので捨てる
                    except (anyio.EndOfStream, anyio.ClosedResourceError):
                        break
                    limit_reason = state.feed(raw)
                if limit_reason is not None:
                    await _stop(process)
                await process.wait()
        except BaseException:
            await _stop(process)
            raise
        finally:
            with anyio.CancelScope(shield=True), suppress(Exception):
                await process.aclose()

        state.session_usage.sync()
        return self._result(
            request, state, session_id, limit_reason, process, stderr, home, log_dir
        )

    @staticmethod
    def _result(
        request: AgentRequest,
        state: _RunState,
        session_id: str,
        limit_reason: str | None,
        process: Process,
        stderr: _Tail,
        home: Path,
        log_dir: Path,
    ) -> AgentResult:
        result = state.result or {}
        exit_code = _int(result.get("exitCode"))
        status: Status
        if limit_reason is not None:
            status, reason = "limit_exceeded", limit_reason
        elif state.result is None:
            status, reason = "failed", "no_result"
        elif exit_code == 0:
            status, reason = "success", "completed"
        else:
            status, reason = "failed", f"exit_code_{exit_code}"
        usage = state.usage()
        result_usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        extra: dict[str, Any] = {
            "cli_version": state.cli_version,
            "exit_code": exit_code,
            "returncode": process.returncode,
            "premium_requests": result_usage.get("premiumRequests"),
            "copilot_home": str(home),
            "session_events": str(state.session_usage.path),  # CLI のネイティブの記録
            "log_dir": str(log_dir),
        }
        if state.tool_failures:
            extra["tool_failures"] = state.tool_failures
        if state.non_json_lines:
            extra["non_json_lines"] = state.non_json_lines
        if state.errors:
            extra["errors"] = state.errors
        if state.already_in_use:
            extra["already_in_use"] = True
        if state.started_session_id and state.started_session_id != session_id:
            extra["started_session_id"] = state.started_session_id
        summary = f"{status} turns={state.turns} tokens={usage.get('total_tokens')} reason={reason}"
        if status == "failed":
            extra["stderr_tail"] = stderr.text()
            if state.result is None:
                extra["hint"] = AUTH_HINT.format(home=home)
            last_line = next((ln for ln in reversed(stderr.text().splitlines()) if ln.strip()), "")
            if last_line:  # 認証エラーなどが画面だけで分かるように
                summary += f" stderr={last_line.strip()[:200]}"
        request.emit("result", summary, status=status)
        return AgentResult(
            status=status,
            terminal_reason=reason,
            session_id=state.started_session_id or session_id,
            model=state.model,
            num_turns=state.turns,
            usage=usage,
            text=state.text,
            extra=extra,
        )


CORE = CopilotCliCore()
