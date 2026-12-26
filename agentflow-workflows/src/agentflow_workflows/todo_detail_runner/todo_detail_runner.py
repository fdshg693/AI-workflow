"""detail フィールド付き TODO 駆動の自律タスク実行ループ。

todo.json はアプリが所有する。エージェントには今回の 1 タスクだけを渡し、
結果は RESULT.json（complete / split / plan）で受け取る。todo.json は run_agent の
protected_paths で守る（pre-deny のコアは事前に拒否し、どのコアでも事後検査で元に戻す）。

コンポーネント（config.toml の workflows.todo_detail_runner.components.<c>）:
- plan:    todo.json が無いとき。初回のタスク分割
- execute: 対象タスクの detail が false / "auto"
- split:   対象タスクの detail が true

detail モード:
- false: そのタスクの作業を実行して complete（分割しない）
- true:  作業はせず split。アプリが当該アイテムだけを子タスクに差し替える
- auto:  complete か split の一方。両方は禁止

使い方:
    agentflow-workflows todo_detail_runner "達成したい目標" [--workdir DIR] [--model <エイリアス>] [--config PATH] [--log-dir DIR]
    python -m agentflow_workflows.todo_detail_runner.todo_detail_runner ...（CLI を入れずに起動するとき）

各タスクの model は allowed_models（省略時はカタログ全体）のエイリアス。
モデルの優先順: タスクの model → --model → components.<c>.model → models.default。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Literal

from agentflow_workflows.command import apply_max_turns, run_todo_loop
from agentflow_workflows.todo.handoff import read_and_clear_handoff
from agentflow_workflows.todo.todo_file import (
    TODO_FILE,
    count_done,
    is_all_done,
    load_todo_state,
    newly_done_titles_between,
    remaining_message,
    resume_note,
)
from agentflow.common.config import Config
from agentflow.common.interface import AgentEvent, AgentResult
from agentflow.common.loop import IterationCall, resolve_loop_limits, run_loop
from agentflow.common.run import print_event
from agentflow.common.run_record import RunRecorder
from agentflow.common.verify import VERIFY_TIMEOUT_SECONDS
from .constants import NEXT_FILE, RESULT_FILE
from .prompts import build_fix_prompt, build_prompt, build_system_prompt
from .result import (
    apply_result_to_todo,
    clear_result_file,
    load_result_file,
    parse_result,
)
from .task_model import invalid_tasks_model_error, normalize_model, resolve_task_model
from .todo_state import (
    apply_complete,
    apply_plan,
    apply_split,
    format_tasks,
    next_open_task,
    normalize_detail,
    outcome_allowed,
)

WORKFLOW = "todo_detail_runner"

# テストが `from todo_detail_runner import ...` する公開面。
__all__ = [
    "apply_complete",
    "apply_plan",
    "apply_split",
    "component_for",
    "next_open_task",
    "normalize_detail",
    "normalize_model",
    "outcome_allowed",
    "parse_result",
    "run",
]


def configured_models(config: Config) -> dict[str, str]:
    """設定から決まるコンポーネントごとのエイリアス（components.<c>.model → models.default）。

    タスクの model がこれを上書きしたかを runs show が知らせるために meta.json に残す。決められないものは省く。
    """
    models: dict[str, str] = {}
    for component in sorted(config.workflow(WORKFLOW).components):
        try:
            models[component] = config.resolve_component(WORKFLOW, component).alias
        except ValueError:
            continue
    return models


def component_for(state: dict | None, target: dict | None) -> str:
    """今回の呼び出しを担うコンポーネント。todo.json が無ければ plan、detail=true なら split、ほかは execute。"""
    if state is None:
        return "plan"
    if target is not None and normalize_detail(target.get("detail")) == "true":
        return "split"
    return "execute"


async def run(
    goal: str,
    workdir: Path,
    config: Config,
    *,
    cli_model: str | None = None,
    max_iterations: int | None = None,
    max_turns: int | None = None,
    max_stagnant: int | None = None,
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
    argv: Sequence[str] | None = None,
    commit: bool = False,
    verify: Sequence[str] = (),
    verify_timeout: int = VERIFY_TIMEOUT_SECONDS,
    require_verify: bool = False,
    fix_final_verify: bool = False,
) -> int:
    """argv は起動時のコマンドライン（実行記録の meta.json に残す。main() が渡し、省略時は null）。

    commit=True（--commit）は反復ごとにコミットし、verify（--verify）は反復ごとに検証コマンドを実行する。
    require_verify（--require-verify）は最後の検証が失敗したままの全完了を終了コード 1 にする。
    fix_final_verify（--fix-final-verify）は、全完了の時点で最後の検証が失敗していれば、
    最後の反復と同じモデル（execute）で検証を通すことだけをする反復を 1 回足す（common/loop.py の run_loop を参照）。
    """
    max_iterations, max_stagnant = resolve_loop_limits(
        config, WORKFLOW, max_iterations=max_iterations, max_stagnant=max_stagnant
    )
    catalog = config.allowed_catalog(WORKFLOW)

    workdir.mkdir(parents=True, exist_ok=True)
    print(f"作業ディレクトリ: {workdir}", flush=True)
    print(
        f"タスクに使えるモデル: {catalog.allowed_text()}（--model: {cli_model or '指定なし'}）",
        flush=True,
    )

    iteration_state: tuple[dict | None, dict | None, str]
    last_call: IterationCall | None = None  # 修正反復は最後に呼んだモデルとシステムプロンプトを使う

    def finished() -> bool:
        """全タスクが done なら完了の行を出して真。prepare（起動時点）と run_loop（反復の後）で共有する。"""
        state = load_todo_state(workdir)
        if not is_all_done(state):
            return False
        print(f"\n全タスクが完了しました（{count_done(state)} タスク）。", flush=True)
        return True

    def prepare(iteration: int) -> IterationCall | Literal[0, 1]:
        nonlocal iteration_state, last_call
        state = load_todo_state(workdir)
        if finished():
            return 0
        if state and state.get("parse_error"):
            print(
                f"\n{TODO_FILE} が壊れています（{state['parse_error']}）。中断します。", flush=True
            )
            return 1
        if state:
            model_error = invalid_tasks_model_error(state["tasks"], catalog)
            if model_error:
                print(
                    f"\n{TODO_FILE} の model が不正です（{model_error}）。中断します。", flush=True
                )
                return 1

        target = next_open_task(state["tasks"]) if state else None
        task_model, _ = resolve_task_model(target, None, catalog)  # 検証は上で済んでいる
        component = component_for(state, target)
        try:
            resolved = config.resolve_component(
                WORKFLOW, component, task_model=task_model, cli_model=cli_model
            )
        except ValueError as exc:
            print(f"\nモデルを決められません: {exc}。中断します。", flush=True)
            return 1
        resolved = apply_max_turns(resolved, max_turns)

        handoff = read_and_clear_handoff(workdir)
        # plan で model を省略した子には model を付けない（実行時に --model / components の既定で決まる）
        prompt = build_prompt(
            goal,
            workdir,
            state,
            handoff,
            target,
            catalog=catalog,
            fallback_model=None,
            resolved_model=resolved.alias,
        )

        total = len(state["tasks"]) if state else 0
        detail = normalize_detail(target.get("detail")) if target else "-"
        print(
            f"\n=== イテレーション {iteration} (done={count_done(state)}/{total}) ===", flush=True
        )
        print("現在の TODO:", flush=True)
        print(format_tasks(state), flush=True)
        where = f"component={component} model={resolved.alias} core={resolved.core.name}"
        if target:
            print(
                f"対象: id={target.get('id')} detail={detail} {where} {target.get('title')}",
                flush=True,
            )
        elif state is None:
            print(f"対象: 初回 plan（{where}）", flush=True)

        clear_result_file(workdir)
        iteration_state = state, target, detail
        last_call = IterationCall(
            resolved,
            prompt=prompt,
            system_prompt=build_system_prompt(
                workdir, resolved.core.capabilities.tool_guidance, verify
            ),
            access="workspace-write",
            protected_paths=(workdir / TODO_FILE,),
        )
        return last_call

    def fix_call(_iteration: int) -> IterationCall:
        # 修正反復は反復の中で全完了した後にだけ呼ばれるので、last_call は必ずある
        assert last_call is not None
        clear_result_file(workdir)
        return replace(last_call, prompt=build_fix_prompt(goal, workdir))

    def after_run(result: AgentResult) -> tuple[int, str | None]:
        state, target, detail = iteration_state
        raw = load_result_file(workdir)
        clear_result_file(workdir)
        if result.violations:
            # todo.json はアプリ専用。共通層が元に戻したので、この回の RESULT は適用せず前進なしとする
            print(
                f"契約違反: エージェントが {TODO_FILE} を書き換えたため元に戻し、"
                "今回の結果を破棄しました。",
                flush=True,
            )
            outcome = None
        else:
            outcome = apply_result_to_todo(
                workdir,
                state,
                target,
                detail,
                raw,
                catalog=catalog,
                fallback_model=None,
            )

        after_state = load_todo_state(workdir)
        print("更新後の TODO:", flush=True)
        print(format_tasks(after_state), flush=True)
        if outcome:
            print(f"outcome={outcome} (detail={detail}, applied_by_app=True)", flush=True)

        return count_done(after_state), outcome

    most_done = 0

    def made_progress(update: tuple[int, str | None]) -> bool:
        nonlocal most_done
        done, outcome = update
        if done <= most_done and outcome not in ("split", "plan"):
            return False
        most_done = max(most_done, done)
        return True

    def stagnant_message(stagnant: int) -> str:
        return (
            f"\n{stagnant} 回連続で前進しませんでした。中断します。"
            f"（{workdir / TODO_FILE} を確認してください）"
        )

    recorder = RunRecorder(
        WORKFLOW,
        goal=goal,
        workdir=workdir,
        state_files=(TODO_FILE, NEXT_FILE, RESULT_FILE),
        config_path=config.path,
        argv=argv,
        log_file=log_file,
        configured_models=None if cli_model else configured_models(config),
        resume_note=resume_note(workdir),
    )
    return await run_loop(
        workdir,
        max_iterations=max_iterations,
        max_stagnant=max_stagnant,
        prepare=prepare,
        after_run=after_run,
        made_progress=made_progress,
        stagnant_message=stagnant_message,
        finished=finished,
        on_event=on_event,
        log_file=log_file,
        recorder=recorder,
        commit=commit,
        verify=tuple(verify),
        verify_timeout=verify_timeout,
        require_verify=require_verify,
        fix_final_verify=fix_call if fix_final_verify else None,
        commit_titles=newly_done_titles_between,
        remaining_message=lambda: remaining_message(workdir),
        commit_branch_prefixes=config.commit_branch_prefixes,
    )


def main(argv: Sequence[str] | None = None) -> int:
    return run_todo_loop(
        WORKFLOW,
        "detail フィールド付き todo.json 駆動ループ（1 件だけ渡してアプリが差し替え）",
        run,
        argv,
        model_help="タスクに model が無いときに使うモデル",
        workdir_default="todo_detail_workspace",
    )


if __name__ == "__main__":
    raise SystemExit(main())
