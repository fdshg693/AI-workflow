"""Antigravity CLI（`agy`）を子プロセス実行でラップするコア。

- `agy --input-format stream-json --output-format stream-json --disable-slash-commands --settings <temp.json>` で起動し、
  プロンプトは stdin に 1 行の JSON として渡してすぐ閉じる（Windows のコマンドライン長・改行問題を回避）
- 権限・保護パスは一時 `--settings` JSON の `permissions.deny` で事前拒否する（pre-deny）
- `--system-prompt` フラグが無いため、`capabilities.system_prompt = "prepend"` として共通層に先頭付与を任せる
- 上限（`limits.agy`）は `step_update` のステップ数と累計トークン数を監視し、超過したら子プロセスを終了して `limit_exceeded` を返す
- モジュール import 時には `agy` コマンドの存在を検査せず、`run()` の冒頭で検査する
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

import anyio
from anyio.abc import Process
from anyio.streams.buffered import BufferedByteReceiveStream

from agentflow.common.interface import AgentRequest, AgentResult, Core, CoreCapabilities, Status
from agentflow.common.validate import Checker

INSTALL_URL = "https://antigravity.google/docs/install"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_LINE_BYTES = 64 * 1024 * 1024
MAX_STDERR_BYTES = 4096
CLOSE_SECONDS = 5.0
TERMINATE_WAIT_SECONDS = 2.0

# グローバルの受信フック（agent-tooling の agent_mailbox）は `agy` の無人実行を見分けられないので、
# 起動する側で止める
CHILD_ENV = {"AGENT_MAILBOX_DISABLE": "1"}

BASE_DENY_RULES = (
    "command(*)",
    "mcp(*)",
    "read_url(*)",
    "execute_url(*)",
)

USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "thinking_tokens",
    "cache_read_tokens",
    "total_tokens",
)


@dataclass(frozen=True)
class AgyConfig:
    command: str = "agy"


@dataclass(frozen=True)
class AgyLimits:
    """max_steps: 完了した応答・ツールステップ数の上限。

    max_total_tokens: 入力＋キャッシュの読み取り＋出力の累計の上限（`normalize_usage` の合計）。
    """

    max_steps: int
    max_total_tokens: int


@dataclass(frozen=True)
class AgyOptions:
    effort: str | None = None


def resolve_command(command: str) -> str:
    """`agy` 実行ファイルを解決する。見つからなければインストール案内入りの RuntimeError。"""
    resolved = shutil.which(command)
    if resolved is None:
        raise RuntimeError(
            f"Antigravity CLI (agy) が見つかりません: {command!r}"
            f"（{INSTALL_URL} からインストールするか、[cores.agy] command に実行ファイルのパスを指定してください）"
        )
    return resolved


def _deny_path_spec(path: Path, workdir: Path) -> str:
    """Antigravity の permissions.deny 用パス表記（workdir 配下は相対 POSIX、外は絶対 POSIX）。"""
    resolved_workdir = workdir.resolve()
    resolved_path = path.resolve()
    try:
        return resolved_path.relative_to(resolved_workdir).as_posix()
    except ValueError:
        return resolved_path.as_posix()


def build_settings(request: AgentRequest) -> dict[str, Any]:
    """`--settings` に渡す一時 JSON の内容を組み立てる。"""
    deny: list[str] = list(BASE_DENY_RULES)
    if request.access == "read-only":
        deny.append("write_file(*)")
    for path in request.protected_paths:
        spec = _deny_path_spec(path, request.workdir)
        for rule in (f"read_file({spec})", f"write_file({spec})"):
            if rule not in deny:
                deny.append(rule)
    return {
        "agentMode": "accept-edits" if request.access == "workspace-write" else "",
        "toolPermission": "request-review",
        "allowNonWorkspaceAccess": False,
        "enableTerminalSandbox": False,
        "artifactReviewPolicy": "always-proceed",
        "disableSlashCommands": True,
        "permissions": {"deny": deny},
    }


def build_argv(executable: str, request: AgentRequest, settings_path: Path) -> list[str]:
    """`agy` サブプロセスの argv（シェルを通さない配列）。"""
    options: AgyOptions = request.options or AgyOptions()
    argv = [
        executable,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
        "--model",
        request.model_id,
    ]
    if options.effort:
        argv += ["--effort", options.effort]
    argv += ["--settings", str(settings_path)]
    return argv


def normalize_usage(raw: Any) -> dict[str, int]:
    """usage dict から非負の整数トークン数だけを取り出し、合計をほかのコアと同じ定義にそろえる。

    CLI の `total_tokens` はキャッシュの読み取りを含まないので使わず、入力＋キャッシュの読み取り＋出力を
    足し直す。思考トークンは出力に含まれるので足さない。入力も出力も無いときだけ CLI の値を残す。
    """
    if not isinstance(raw, dict):
        return {}
    out = {
        k: v for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0
    }
    if "input_tokens" in out or "output_tokens" in out:
        out["total_tokens"] = (
            out.get("input_tokens", 0)
            + out.get("cache_read_tokens", 0)
            + out.get("output_tokens", 0)
        )
    return out


def _add_usage(total: dict[str, int], delta: dict[str, int]) -> None:
    for key, value in delta.items():
        total[key] = total.get(key, 0) + value


def _extract_tool_error(payload: dict[str, Any]) -> str:
    tool_info = payload.get("tool_info")
    if isinstance(tool_info, dict):
        err = tool_info.get("error")
        if isinstance(err, dict) and isinstance(err.get("message"), str) and err["message"]:
            return err["message"]
        if isinstance(err, str) and err:
            return err
    err = payload.get("error")
    if isinstance(err, dict) and isinstance(err.get("message"), str) and err["message"]:
        return err["message"]
    if isinstance(err, str) and err:
        return err
    return "tool error"


@dataclass
class RunState:
    conversation_id: str | None = None
    model: str | None = None
    steps: int = 0
    counted_steps: set[int] = field(default_factory=set)
    counted_usage_steps: set[int] = field(default_factory=set)
    seen_tools: set[int] = field(default_factory=set)
    text_buffers: dict[int, list[str]] = field(default_factory=dict)
    texts: list[str] = field(default_factory=list)
    tool_errors: list[str] = field(default_factory=list)
    cumulative_usage: dict[str, int] = field(default_factory=dict)
    result_usage: dict[str, int] = field(default_factory=dict)
    result_event: dict[str, Any] | None = None
    limit_reason: str | None = None

    @property
    def effective_usage(self) -> dict[str, int]:
        return self.result_usage if self.result_usage else self.cumulative_usage


def _process_event(
    msg: dict[str, Any],
    request: AgentRequest,
    limits: AgyLimits,
    state: RunState,
) -> bool:
    """1 件の NDJSON イベントを処理する。監視を終了すべきなら True を返す。"""
    event = msg.get("event")
    if event == "init":
        if isinstance(msg.get("conversation_id"), str) and msg["conversation_id"]:
            state.conversation_id = msg["conversation_id"]
        init_data = msg.get("init")
        if (
            isinstance(init_data, dict)
            and isinstance(init_data.get("model"), str)
            and init_data["model"]
        ):
            state.model = init_data["model"]
        return False

    if event == "step_update":
        payload = msg.get("step_update")
        if not isinstance(payload, dict):
            return False
        if isinstance(payload.get("conversation_id"), str) and payload["conversation_id"]:
            state.conversation_id = payload["conversation_id"]

        step_index = payload.get("step_index")
        step_key = step_index if isinstance(step_index, int) else -1
        step_state = str(payload.get("state") or "").upper()
        step_type = str(payload.get("step_type") or "")
        tool_name = payload.get("tool_name")
        is_tool = step_type == "tool" or (isinstance(tool_name, str) and bool(tool_name))
        is_agent_step = step_type == "agent_response" or is_tool

        # 既に max_steps に達している状態で新たな応答／ツールステップが始まったら即座に打ち切る
        if (
            is_agent_step
            and step_key not in state.counted_steps
            and state.steps >= limits.max_steps
            and not state.limit_reason
        ):
            state.limit_reason = "max_steps"
            return True

        text_delta = payload.get("text_delta")
        if isinstance(text_delta, str) and text_delta:
            state.text_buffers.setdefault(step_key, []).append(text_delta)

        if is_tool:
            name = str(tool_name or "tool")
            if step_state == "ERROR":
                err_msg = _extract_tool_error(payload)
                entry = f"{name}: {err_msg}"
                state.tool_errors.append(entry)
                state.seen_tools.add(step_key)
                request.emit("tool", entry)
            elif step_key not in state.seen_tools:
                state.seen_tools.add(step_key)
                request.emit("tool", name)

        if step_type == "agent_response" and step_state == "DONE":
            buffered = "".join(state.text_buffers.pop(step_key, ()))
            if buffered:
                state.texts.append(buffered)
                request.emit("text", buffered)

        if (
            is_agent_step
            and step_state in ("DONE", "ERROR")
            and step_key not in state.counted_steps
        ):
            state.counted_steps.add(step_key)
            state.steps += 1
            if state.steps > limits.max_steps and not state.limit_reason:
                state.limit_reason = "max_steps"
                return True

        step_usage = normalize_usage(payload.get("usage"))
        if step_usage and step_key not in state.counted_usage_steps:
            state.counted_usage_steps.add(step_key)
            _add_usage(state.cumulative_usage, step_usage)
            if (
                state.cumulative_usage.get("total_tokens", 0) >= limits.max_total_tokens
                and not state.limit_reason
            ):
                state.limit_reason = "max_total_tokens"
                return True

        return False

    if event == "result":
        res = msg.get("result")
        if isinstance(res, dict):
            state.result_event = res
            if isinstance(res.get("conversation_id"), str) and res["conversation_id"]:
                state.conversation_id = res["conversation_id"]
            res_usage = normalize_usage(res.get("usage"))
            if res_usage:
                state.result_usage = res_usage
            if (
                state.effective_usage.get("total_tokens", 0) >= limits.max_total_tokens
                and not state.limit_reason
            ):
                state.limit_reason = "max_total_tokens"
        return True

    return False


async def _drain_stderr(process: Process, chunks: bytearray) -> None:
    """stderr を最後まで読み、末尾 MAX_STDERR_BYTES だけ保持する（パイプ詰まり防止）。"""
    if process.stderr is None:
        return
    try:
        async for chunk in process.stderr:
            chunks.extend(chunk)
            if len(chunks) > MAX_STDERR_BYTES:
                del chunks[: len(chunks) - MAX_STDERR_BYTES]
    except (anyio.EndOfStream, anyio.ClosedResourceError):
        pass


async def _close_process(process: Process, *, force_terminate: bool, grace: float) -> None:
    """子プロセスを確実に終了・回収する。キャンセルされても遮蔽スコープで最後まで行う。"""
    with anyio.CancelScope(shield=True):
        if process.stdin is not None:
            with suppress(Exception):
                await process.stdin.aclose()
        if force_terminate and process.returncode is None:
            with suppress(ProcessLookupError, OSError):
                process.terminate()
            with anyio.move_on_after(min(grace, TERMINATE_WAIT_SECONDS)):
                await process.wait()
        elif process.returncode is None:
            with anyio.move_on_after(grace):
                await process.wait()
        if process.returncode is None:
            with suppress(ProcessLookupError, OSError):
                process.kill()
            with anyio.move_on_after(grace):
                await process.wait()
        with suppress(Exception):
            await process.aclose()


def to_result(
    state: RunState,
    *,
    returncode: int | None,
    stderr_text: str,
    request: AgentRequest,
) -> AgentResult:
    """RunState を正規化した AgentResult に変換する。"""
    res = state.result_event
    status: Status
    if state.limit_reason:
        status, reason = "limit_exceeded", state.limit_reason
    elif res is None:
        status = "failed"
        reason = "process_exit" if returncode not in (None, 0) else "no_result"
    elif str(res.get("status") or "").upper() == "SUCCESS":
        status = "success"
        reason = str(res.get("finished_reason") or "completed")
    else:
        status = "failed"
        reason = str(res.get("finished_reason") or res.get("status") or "error")

    usage = dict(state.effective_usage)
    error_val = res.get("error") if isinstance(res, dict) else None
    num_turns = (
        res["num_turns"]
        if isinstance(res, dict)
        and isinstance(res.get("num_turns"), int)
        and not isinstance(res.get("num_turns"), bool)
        else None
    )

    response_text = res.get("response") if isinstance(res, dict) else None
    if isinstance(response_text, str) and response_text:
        text = response_text
    else:
        parts = list(state.texts)
        for key in sorted(state.text_buffers):
            buf = "".join(state.text_buffers[key])
            if buf:
                parts.append(buf)
        text = "\n".join(parts)

    extra: dict[str, Any] = {
        "steps": state.steps,
        "returncode": returncode,
    }
    if isinstance(res, dict):
        if res.get("status") is not None:
            extra["result_status"] = res.get("status")
        if res.get("finished_reason") is not None:
            extra["finished_reason"] = res.get("finished_reason")
        if res.get("duration_seconds") is not None:
            extra["duration_seconds"] = res.get("duration_seconds")
        if error_val is not None:
            extra["error"] = error_val
    if state.tool_errors:
        extra["tool_errors"] = list(state.tool_errors)
    if stderr_text:
        extra["stderr"] = stderr_text

    summary = f"{status} steps={state.steps} tokens={usage.get('total_tokens')} reason={reason}"
    if status != "success" and error_val:
        summary += f" error={error_val}"
    request.emit("result", summary, status=status)

    return AgentResult(
        status=status,
        terminal_reason=reason,
        session_id=state.conversation_id,
        model=state.model,
        num_turns=num_turns,
        usage=usage,
        cost_usd=None,
        text=text,
        extra=extra,
    )


class AgyCore(Core[AgyConfig, NoReturn, AgyLimits, AgyOptions]):
    name = "agy"
    capabilities = CoreCapabilities(
        can_disable_shell=True,
        protection="pre-deny",
        system_prompt="prepend",
        tool_guidance=(
            "ファイルの読み取り・検索・作成・編集は組み込みのファイル操作ツールだけを使う。"
            "シェルコマンド・MCP・Web 取得は拒否されるため使わない。"
        ),
    )

    def parse_config(self, raw: dict, checker: Checker, key: str) -> AgyConfig:
        checker.table(raw, key, {"command"})
        if "command" in raw:
            return AgyConfig(command=checker.string(raw["command"], f"{key}.command"))
        return AgyConfig()

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> NoReturn:
        del raw
        checker.fail(
            key,
            "agy コアはプロバイダに対応していません（認証は `agy auth login` または GEMINI_API_KEY 等の環境変数を使う）。"
            "このエイリアスの provider を外してください",
        )

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> AgyLimits:
        checker.table(raw, key, {"max_steps", "max_total_tokens"})
        return AgyLimits(
            max_steps=int(checker.positive(raw.get("max_steps"), f"{key}.max_steps", integer=True)),
            max_total_tokens=int(
                checker.positive(
                    raw.get("max_total_tokens"), f"{key}.max_total_tokens", integer=True
                )
            ),
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> AgyOptions:
        checker.table(raw, key, {"effort"})
        effort = raw.get("effort")
        if effort is not None and effort not in EFFORTS:
            checker.fail(f"{key}.effort", f"{' / '.join(EFFORTS)} のいずれかが必要です")
        return AgyOptions(effort=effort)

    async def run(self, request: AgentRequest) -> AgentResult:
        config: AgyConfig = request.core_config or AgyConfig()
        executable = resolve_command(config.command)
        limits: AgyLimits = request.limits

        settings_data = build_settings(request)
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix="agentflow-agy-settings-",
            encoding="utf-8",
            delete=False,
        ) as fp:
            json.dump(settings_data, fp, ensure_ascii=False)
            settings_path = Path(fp.name)

        argv = build_argv(executable, request, settings_path)
        process: Process | None = None
        state = RunState()
        stderr_buf = bytearray()
        force_terminate = False

        try:
            try:
                with anyio.CancelScope(shield=True):
                    process = await anyio.open_process(
                        argv, cwd=request.workdir, env={**os.environ, **CHILD_ENV}
                    )
            finally:
                await anyio.lowlevel.checkpoint_if_cancelled()

            assert process.stdin is not None
            assert process.stdout is not None

            prompt_line = (
                json.dumps(
                    {"event": "user", "message": {"content": request.prompt}},
                    ensure_ascii=False,
                )
                + "\n"
            )
            await process.stdin.send(prompt_line.encode("utf-8"))
            await process.stdin.aclose()

            async def _read_stdout() -> None:
                nonlocal force_terminate
                stream = BufferedByteReceiveStream(process.stdout)  # type: ignore[arg-type]
                while True:
                    try:
                        raw = await stream.receive_until(b"\n", MAX_LINE_BYTES)
                    except (anyio.EndOfStream, anyio.IncompleteRead, anyio.ClosedResourceError):
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if _process_event(msg, request, limits, state):
                        if state.limit_reason is not None:
                            force_terminate = True
                        break

            async with anyio.create_task_group() as tg:
                tg.start_soon(_drain_stderr, process, stderr_buf)
                await _read_stdout()
                await _close_process(process, force_terminate=force_terminate, grace=CLOSE_SECONDS)
                tg.cancel_scope.cancel()
        except BaseException:
            force_terminate = True
            raise
        finally:
            if process is not None:
                await _close_process(process, force_terminate=force_terminate, grace=CLOSE_SECONDS)
            with suppress(OSError):
                settings_path.unlink(missing_ok=True)

        stderr_text = stderr_buf.decode("utf-8", errors="replace").strip()
        return to_result(
            state,
            returncode=process.returncode if process is not None else None,
            stderr_text=stderr_text,
            request=request,
        )


CORE = AgyCore()
