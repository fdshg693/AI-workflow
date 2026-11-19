"""Multi-agent orchestrator on the Cursor Python SDK.

Phase 1 (planner): takes the user goal and registers the subagents needed to
accomplish it through custom tools (``register_subagent`` / ``set_handoff_prompt``).
Registration happens via tool execution rather than free-text parsing, so the
subagent definitions are schema-validated and robust.

Phase 2 (executor): a fresh agent is created with the registered subagents
attached as inline ``AgentDefinition`` and sent the handoff prompt. The executor
spawns the subagents via the ``Agent`` tool as described in the handoff plan.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import asdict, is_dataclass
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cursor_sdk import (
    Agent,
    AgentDefinition,
    AgentOptions,
    CustomTool,
    CustomToolContext,
    Cursor,
    CursorClient,
    LocalAgentOptions,
    ModelSelection,
)


from cursor_config import Limits, Model, load_config
from cursor_prompts import DEFAULT_PROMPT, PLANNER_INSTRUCTIONS

BRIDGE_READY_PREFIX = "cursor-sdk-bridge ready "
ENV_PATH = Path(__file__).resolve().parent / ".env"


def missing_required_key_message(key: str, env_path: Path) -> str:
    env_state = "未設定" if key not in os.environ else "空で設定されている"
    if not env_path.is_file():
        file_state = f"想定した .env は {env_path} ですが、ファイルがありません。"
    else:
        file_state = f"{env_path} はありますが、{key} が無いか空です。"
    return f"{key} が解決できません。\n環境変数 {key} は{env_state}です。\n{file_state}"


def load_dotenv(path: Path) -> None:
    """Load simple KEY=VALUE entries without overriding process environment."""

    if not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue

        key, value = (part.strip() for part in line.split("=", 1))
        if not key or key in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ[key] = value


def start_bridge(workspace: Path) -> tuple[CursorClient, subprocess.Popen[str]]:
    """Start the SDK bridge and connect without exposing its auth token."""

    process = subprocess.Popen(
        ["cursor-sdk-bridge", "--workspace", str(workspace)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        if process.stderr is None:
            raise RuntimeError("cursor-sdk-bridge の標準エラー出力を開けません。")

        line = process.stderr.readline()
        if not line.startswith(BRIDGE_READY_PREFIX):
            raise RuntimeError(f"cursor-sdk-bridge が起動できませんでした。 {line.strip()}")

        discovery: dict[str, Any] = json.loads(line.removeprefix(BRIDGE_READY_PREFIX))
        token_file = discovery.get("authTokenFile")
        if not token_file:
            raise RuntimeError("SDKブリッジの認証情報が見つかりません。")

        token = Path(token_file).read_text(encoding="utf-8").strip()
        client = CursorClient.connect(
            base_url=discovery["url"],
            auth_token=token,
        )
        return client, process
    except Exception:
        stop_bridge(process)
        raise


def stop_bridge(process: subprocess.Popen[str]) -> None:
    """Terminate the bridge process started by this script."""

    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    if process.stderr is not None:
        process.stderr.close()




def resolve_model(models: list, requested: Model) -> str | ModelSelection:
    """Validate the configured ID and optional variant against SDK discovery."""
    model = next ( (m for m in models if m.id == requested.id), None)
    if model is None:
        raise RuntimeError(f"モデル {requested.id!r} は利用できません")
    if not requested.variant:
        return requested.id
    for variant in model.variants:
        params = {p.id: p.value for p in variant.params}
        if all(params.get(k) == v for k, v in requested.variant.items()):
            return ModelSelection(id=model.id, params=variant.params)
    raise RuntimeError(f"モデル {requested.id!r} に variant {requested.variant!r} はありません")


def _json_value(value):
    if is_dataclass(value):
        return asdict(value)
    return value


def execute_run(agent, prompt: str, alias: str, model: str | ModelSelection, limits: Limits, phase: str):
    """Monitor each run and record its outcome even when streaming fails."""
    run = agent.send(prompt)
    started = time.monotonic()
    turns = 0
    reason = None
    result = None
    error = None
    cancel_error = None
    lock = threading.Lock()

    def cancel(why):
        nonlocal reason, cancel_error
        with lock:
            if reason is not None:
                return
            reason = why
        try:
            run.cancel()
        except Exception as exc:
            cancel_error = str(exc)
            print(f"[run] cancel failed: {exc}", file=sys.stderr)

    timer = threading.Timer(limits.timeout_seconds, cancel, args=("timeout",))
    timer.daemon = True
    timer.start()
    try:
        for message in run.messages():
            kind = message.get('type') if isinstance(message, dict) else getattr(message, 'type', None)
            if kind == 'usage':
                turns += 1
                usage = run.usage
                if usage is not None and usage.total_tokens >= limits.max_total_tokens:
                    cancel('max_total_tokens')
                elif turns >= limits.max_turns:
                    cancel('max_turns')
        result = run.wait()
    except Exception as exc:
        error = exc
        cancel('stream_error')
        raise
    finally:
        timer.cancel()
        timer.join()
        cost = None
        try:
            cost = _json_value(agent.get_usage(run_id=run.id))
        except Exception:
            pass
        record = {
            'phase': phase, 'requested_alias': alias, 'resolved_model': _json_value(model),
            'result_model': _json_value(result.model) if result else None,
            'agent_id': agent.agent_id, 'run_id': result.id if result else run.id,
            'turns': turns, 'usage': _json_value(result.usage if result else run.usage),
            'billed_usage': cost, 'duration_ms': result.duration_ms if result else int((time.monotonic()-started)*1000),
            'status': result.status if result else run.status, 'termination_reason': reason,
            'error_code': getattr(error, 'code', None), 'cancel_error': cancel_error,
        }
        log_path = Path(__file__).resolve().parent / 'logs' / 'agent.jsonl'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open('a', encoding='utf-8') as out:
            out.write(json.dumps(record, ensure_ascii=False, default=str) + '\n')
    if reason or result.status != 'finished':
        raise RuntimeError(f"{phase} run failed: status={result.status}, reason={reason}")
    return result


@dataclass
class SubagentSpec:
    """A subagent definition registered by the planner."""

    name: str
    description: str
    prompt: str
    model: str = "inherit"


@dataclass
class PlannerRegistry:
    """Mutable state populated by the planner's custom tools.

    The planner calls ``register_subagent`` / ``set_handoff_prompt`` during its
    run; the orchestrator reads the results after the run finishes. This is the
    "register via tool execution, then read" pattern so we never parse the
    model's free-text output.
    """

    available_models: list[str] = field(default_factory=list)
    subagents: list[SubagentSpec] = field(default_factory=list)
    handoff_prompt: str | None = None

    def register_subagent(self, args: dict[str, Any], context: CustomToolContext) -> str:
        name = str(args["name"]).strip()
        if not name or any(ch.isspace() for ch in name):
            raise ValueError(f"subagent 名に空白を含めることはできません (got {name!r})")
        if any(spec.name == name for spec in self.subagents):
            raise ValueError(f"subagent 名 {name!r} は既に登録されています")

        model = str(args.get("model") or "inherit").strip()
        if model != "inherit" and model not in self.available_models:
            raise ValueError(
                f"モデル {model!r} は利用可能ではありません。"
                f" 利用可能: {', '.join(self.available_models) or 'なし'}"
                f"（親と同じにする場合は 'inherit' を指定してください）"
            )

        spec = SubagentSpec(
            name=name,
            description=str(args["description"]).strip(),
            prompt=str(args["prompt"]).strip(),
            model=model,
        )
        self.subagents.append(spec)
        return (
            f"サブエージェント {name!r} を登録しました"
            f"（model={model}, description={spec.description[:60]}...）"
        )

    def set_handoff_prompt(self, args: dict[str, Any], context: CustomToolContext) -> str:
        prompt = str(args["prompt"]).strip()
        if not prompt:
            raise ValueError("引き継ぎプロンプトが空です")
        self.handoff_prompt = prompt
        return (
            "引き継ぎプロンプトを設定しました。"
            " 全サブエージェントの登録が完了していれば終了してください。"
        )




def build_planner_tools(registry: PlannerRegistry) -> dict[str, CustomTool]:
    """Build the custom tools the planner uses to register subagents."""

    return {
        "register_subagent": CustomTool(
            description=(
                "タスク実行に必要なサブエージェントを登録する。"
                " 計画した各役割について1回ずつ呼び出す。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "サブエージェントの識別子。英数字・ハイフン・アンダースコアのみ。空白不可。",
                    },
                    "description": {
                        "type": "string",
                        "description": "親がこのサブエージェントをいつ起動すべきかを判断するための短い説明。",
                    },
                    "prompt": {
                        "type": "string",
                        "description": "サブエージェントのシステムプロンプト。役割・制約・出力形式を明示する。",
                    },
                    "model": {
                        "type": "string",
                        "description": (
                            "サブエージェントが使うモデル。'inherit'（実行エージェントと同じ）"
                            " または利用可能なモデルID。"
                        ),
                        "default": "inherit",
                    },
                },
                "required": ["name", "description", "prompt"],
            },
            execute=registry.register_subagent,
        ),
        "set_handoff_prompt": CustomTool(
            description=(
                "実行エージェントへの引き継ぎプロンプトを設定する。"
                " 全サブエージェントの登録を終えた後に1回だけ呼び出す。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": (
                            "ユーザーの元の目標と、サブエージェントをどう使ってタスクを"
                            " 完了するかの実行計画を含む引き継ぎプロンプト。"
                        ),
                    },
                },
                "required": ["prompt"],
            },
            execute=registry.set_handoff_prompt,
        ),
    }


def run_planner(
    client: CursorClient,
    api_key: str,
    model: str | ModelSelection,
    workspace: Path,
    user_input: str,
    available_models: list[str],
    alias: str, limits: Limits,
) -> PlannerRegistry:
    """Phase 1: planner registers subagents and a handoff prompt via tools."""

    registry = PlannerRegistry(available_models=available_models)
    instructions = PLANNER_INSTRUCTIONS.format(models=", ".join(available_models) or "なし")
    prompt = f"[プランナー指示]\n{instructions}\n\n[ユーザーの目標]\n{user_input}"

    with Agent.create(
        model=model,
        api_key=api_key,
        local=LocalAgentOptions(
            cwd=str(workspace),
            custom_tools=build_planner_tools(registry),
        ),
        client=client,
    ) as agent:
        result = execute_run(agent, prompt, alias, model, limits, "planner")

    print("[planner] 出力:")
    print(result.result)
    print(f"[planner] 登録されたサブエージェント: {len(registry.subagents)}件")
    for spec in registry.subagents:
        print(f"  - {spec.name} (model={spec.model}): {spec.description}")
    if registry.handoff_prompt is None:
        raise RuntimeError(
            "プランナーが set_handoff_prompt を呼び出しませんでした。"
            " 目標が複雑すぎるか、モデルがツールを使えない可能性があります。"
        )
    return registry


def run_executor(
    client: CursorClient,
    api_key: str,
    model: str | ModelSelection,
    workspace: Path,
    registry: PlannerRegistry,
    alias: str, limits: Limits,
) -> str:
    """Phase 2: fresh executor agent runs the handoff plan with subagents."""

    agents: dict[str, AgentDefinition] = {
        spec.name: AgentDefinition(
            description=spec.description,
            prompt=spec.prompt,
            model=spec.model if spec.model != "inherit" else "inherit",
        )
        for spec in registry.subagents
    }

    with Agent.create(
        AgentOptions(
            model=model,
            api_key=api_key,
            local=LocalAgentOptions(cwd=str(workspace)),
            agents=agents,
        ),
        client=client,
    ) as agent:
        result = execute_run(agent, registry.handoff_prompt, alias, model, limits, "executor")

    return result.result


def main() -> int:
    load_dotenv(ENV_PATH)

    parser = argparse.ArgumentParser(
        description="Cursor SDK による2フェーズのマルチエージェント実行"
    )
    parser.add_argument("prompt", nargs="?", default=DEFAULT_PROMPT)
    parser.add_argument(
        "--model",
        help="config.toml のモデルエイリアス",
    )
    args = parser.parse_args()

    config = load_config()
    alias, requested = config.select(args.model, os.environ.get("CURSOR_MODEL"))

    api_key = os.environ.get("CURSOR_API_KEY")
    if not api_key:
        raise RuntimeError(missing_required_key_message("CURSOR_API_KEY", ENV_PATH))

    workspace = Path(__file__).resolve().parents[2]
    client, bridge = start_bridge(workspace)
    try:
        models = list(Cursor.models.list(client=client, api_key=api_key))
        model = resolve_model(models, requested)
        available_models = [m.id for m in models]
        print(f"[model] alias={alias} resolved={_json_value(model)}")

        print("[phase 1] プランナーエージェントを実行します...")
        registry = run_planner(client, api_key, model, workspace, args.prompt, available_models, alias, config.limits)

        print("\n[phase 2] 実行エージェントをサブエージェント付きで実行します...")
        final = run_executor(client, api_key, model, workspace, registry, alias, config.limits)

        print("\n[executor] 最終出力:")
        print(final)
        return 0
    finally:
        client.close()
        stop_bridge(bridge)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError, FileNotFoundError) as error:
        raise SystemExit(f"エラー: {error}") from error
