"""反復ワークフローの実行と中断条件を共通化する。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal, TypeVar

import anyio

from common.config import Config, Resolved
from common.git_step import GitStepError, build_message, check_commit_ready, commit_iteration
from common.interface import Access, AgentEvent, AgentResult
from common.run import print_event, run_agent
from common.run_record import RunRecorder, StopReason
from common.todo import load_todo_state, newly_done_titles

PostRun = TypeVar("PostRun")


@dataclass(frozen=True)
class IterationCall:
    """今回のエージェント呼び出しに必要な情報。"""

    resolved: Resolved
    prompt: str
    system_prompt: str | None
    access: Access
    protected_paths: tuple[Path, ...] = ()


def resolve_loop_limits(
    config: Config,
    workflow: str,
    *,
    max_iterations: int | None = None,
    max_stagnant: int | None = None,
) -> tuple[int, int]:
    """反復上限と停滞上限を返す。CLI の指定を優先し、省略時は設定を使う。"""
    settings = config.workflow(workflow).settings
    return max_iterations or settings["max_iterations"], max_stagnant or settings["max_stagnant"]


async def run_loop(
    workdir: Path,
    *,
    max_iterations: int,
    max_stagnant: int,
    prepare: Callable[[int], IterationCall | Literal[0, 1]],
    after_run: Callable[[AgentResult], PostRun],
    made_progress: Callable[[PostRun], bool],
    stagnant_message: Callable[[int], str],
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
    recorder: RunRecorder | None = None,
    commit: bool = False,
) -> int:
    """各回の準備・実行・前進判定を順に行い、終了コードを返す。

    prepare には 1 始まりの回数を渡す。終了時は表示を済ませて 0（完了）か
    1（中断）を返し、実行を続ける場合は IterationCall を返す。
    エージェントが成功した回だけ after_run を呼び、その戻り値を made_progress に渡す。

    1 回の順序: state の写し（before/）→ prepare → プロンプトの保存 → run_agent →
    結果の保存・写し（agent/）→ 成功なら after_run → 写し（after/）→ コミット（commit のとき）→
    異常終了なら中断 → 前進判定。
    recorder を渡すと、起動から終了までを実行ディレクトリに記録する（common/run_record.py）。
    渡さなければ記録はせず、写しや保存の手順も飛ばす。

    commit=True（`--commit`）は recorder が要る。起動前に check_commit_ready で検査し（dogfood/ ブランチ・
    state ファイル以外に差分なし）、満たさなければ記録を作らずに 1 を返す。各反復の差分を
    common/git_step.py でコミットし、失敗したら stop_reason=commit_failed で中断する。
    """
    iterate = partial(
        _iterate,
        workdir,
        max_iterations=max_iterations,
        max_stagnant=max_stagnant,
        prepare=prepare,
        after_run=after_run,
        made_progress=made_progress,
        stagnant_message=stagnant_message,
        log_file=log_file,
        commit=commit,
    )
    if commit:
        if recorder is None:
            raise ValueError("commit=True には recorder が必要です")
        reason = check_commit_ready(workdir, recorder.state_files)
        if reason is not None:
            print(f"--commit で起動できません: {reason}", flush=True)
            return 1
    if recorder is None:
        code, _ = await iterate(on_event=on_event, recorder=None)
        return code

    recorder.start(max_iterations=max_iterations, max_stagnant=max_stagnant)
    outcome: tuple[int | None, StopReason, str | None] = (None, "error", None)
    try:
        code, reason = await iterate(on_event=recorder.wrap_on_event(on_event), recorder=recorder)
        outcome = (code, reason, None)
        return code
    except (anyio.get_cancelled_exc_class(), KeyboardInterrupt):
        outcome = (None, "cancelled", None)
        raise
    except Exception as exc:
        outcome = (None, "error", f"{type(exc).__name__}: {exc}")
        raise
    finally:
        recorder.finish(*outcome)


async def _iterate(
    workdir: Path,
    *,
    max_iterations: int,
    max_stagnant: int,
    prepare: Callable[[int], IterationCall | Literal[0, 1]],
    after_run: Callable[[AgentResult], PostRun],
    made_progress: Callable[[PostRun], bool],
    stagnant_message: Callable[[int], str],
    on_event: Callable[[AgentEvent], None] | None,
    log_file: Path | None,
    recorder: RunRecorder | None,
    commit: bool,
) -> tuple[int, StopReason]:
    """run_loop の本体。(終了コード, stop_reason) を返す。"""
    stagnant = 0
    for iteration in range(1, max_iterations + 1):
        if recorder is not None:
            recorder.begin_iteration(iteration)
        call = prepare(iteration)
        if isinstance(call, int):
            return call, "all_done" if call == 0 else "prepare_stopped"
        if recorder is not None:
            recorder.save_call(
                prompt=call.prompt,
                system_prompt=call.system_prompt,
                component=call.resolved.component,
                alias=call.resolved.alias,
                core=call.resolved.core.name,
            )

        result = await run_agent(
            call.resolved,
            prompt=call.prompt,
            system_prompt=call.system_prompt,
            workdir=workdir,
            access=call.access,
            protected_paths=call.protected_paths,
            on_event=on_event,
            log_file=log_file,
            run_context=recorder.context() if recorder is not None else None,
        )
        succeeded = result.status == "success"
        if recorder is not None:
            recorder.save_result(result)
            recorder.snapshot("agent")
        post = after_run(result) if succeeded else None
        if recorder is not None:
            recorder.snapshot("after")
        # Step4 の検証はここ（コミットの前）に入る。after_run の後なので反映後の状態を見る
        if commit and recorder is not None:
            try:
                _commit(workdir, recorder, iteration, call, result)
            except GitStepError as exc:
                print(f"\nコミットに失敗しました: {exc}。中断します。", flush=True)
                return 1, "commit_failed"

        if not succeeded:
            print(
                f"\nエージェントが異常終了しました（status={result.status} "
                f"reason={result.terminal_reason}）。中断します。",
                flush=True,
            )
            return 1, "agent_failed"

        if made_progress(post):  # type: ignore[arg-type]
            stagnant = 0
        else:
            stagnant += 1
            if stagnant >= max_stagnant:
                print(stagnant_message(stagnant), flush=True)
                return 1, "stagnant"

    print(f"\nイテレーション上限（{max_iterations} 回）に達しました。中断します。", flush=True)
    return 1, "max_iterations"


def _commit(
    workdir: Path, recorder: RunRecorder, iteration: int, call: IterationCall, result: AgentResult
) -> None:
    """今回の差分をコミットし、commit.json に残す。件名は新しく done になったタスク名（無ければ outcome）。"""
    directory = recorder.iteration_dir(iteration)
    titles = newly_done_titles(
        load_todo_state(directory / "before"), load_todo_state(directory / "after")
    )
    outcome = "violation" if result.violations else result.status
    message = build_message(
        recorder.workflow,
        iteration,
        ", ".join(titles) or outcome,
        {
            "Run-Id": recorder.run_id,
            "Iteration": iteration,
            "Component": call.resolved.component,
            "Model": result.model or call.resolved.alias,
            "Outcome": outcome,
        },
    )
    info = commit_iteration(workdir, message, recorder.state_files)
    recorder.save_commit(info)
    if info is None:
        print("コミット: 差分なし", flush=True)
    else:
        print(f"コミット: {info['hash'][:8]} {info['subject']}", flush=True)
