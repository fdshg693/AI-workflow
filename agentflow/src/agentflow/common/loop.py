"""反復ワークフローの実行と中断条件を共通化する。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Literal, TypeVar

import anyio

from agentflow.common.config import Config, Resolved
from agentflow.common.git_step import (
    DEFAULT_COMMIT_BRANCH_PREFIXES,
    GitStepError,
    build_message,
    check_commit_ready,
    commit_iteration,
)
from agentflow.common.interface import Access, AgentEvent, AgentResult
from agentflow.common.run import print_event, run_agent
from agentflow.common.run_record import RunRecorder, StopReason
from agentflow.common.todo import (
    TODO_FILE,
    count_open,
    is_all_done,
    load_todo_state,
    newly_done_titles,
)
from agentflow.common.verify import VERIFY_TIMEOUT_SECONDS, VerifyResult, failure_prompt, run_verify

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
    finished: Callable[[], bool] | None = None,
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
    recorder: RunRecorder | None = None,
    commit: bool = False,
    verify: tuple[str, ...] = (),
    verify_timeout: int = VERIFY_TIMEOUT_SECONDS,
    require_verify: bool = False,
    commit_branch_prefixes: tuple[str, ...] = DEFAULT_COMMIT_BRANCH_PREFIXES,
) -> int:
    """各回の準備・実行・前進判定を順に行い、終了コードを返す。

    prepare には 1 始まりの回数を渡す。終了時は表示を済ませて 0（完了）か
    1（中断）を返し、実行を続ける場合は IterationCall を返す。
    エージェントが成功した回だけ after_run を呼び、その戻り値を made_progress に渡す。
    finished（省略可）は成功した回のコミットの後に呼び、真なら表示を済ませた扱いで 0（all_done）を返す。
    これで上限の回に最後のタスクを終えても max_iterations にならず、確かめるだけの反復も作らない。

    1 回の順序: state の写し（before/）→ prepare → プロンプトの保存 → run_agent →
    結果の保存・写し（agent/）→ 成功なら after_run → 写し（after/）→ 検証（verify のとき）→
    コミット（commit のとき）→ 異常終了なら中断 → 完了判定（finished）→ 前進判定。
    recorder を渡すと、起動から終了までを実行ディレクトリに記録する（common/run_record.py）。
    渡さなければ記録はせず、写しや保存の手順も飛ばす。prepare が 0/1 を返した回は stop.json に理由を残す。

    commit=True（`--commit`）は recorder が要る。起動前に check_commit_ready で検査し（commit_branch_prefixes で始まるブランチ・
    state ファイル以外に差分なし）、満たさなければ記録を作らずに 1 を返す。各反復の差分を
    common/git_step.py でコミットし、失敗したら stop_reason=commit_failed で中断する。

    verify（`--verify`）を渡すと、各反復でコマンドを workdir で順に実行する（common/verify.py。
    コマンドごとに verify_timeout 秒）。結果は verify.json / verify.log とトレーラ `Verify:` に残し、
    失敗したら出力の末尾を次の反復のプロンプトの末尾に足す。実行は止めず、前進判定にも使わない。
    最後の検証が失敗したまま全完了（all_done）になったら警告を出す。require_verify（`--require-verify`。
    verify が要る）なら、そのとき終了コードを 1 にする（stop_reason は all_done のまま）。起動時点で全完了で、
    この起動でまだ検証していなければ、検証を 1 回走らせて終了コードを決める。
    """
    if require_verify and not verify:
        raise ValueError("require_verify=True には verify が必要です")
    iterate = partial(
        _iterate,
        workdir,
        max_iterations=max_iterations,
        max_stagnant=max_stagnant,
        prepare=prepare,
        after_run=after_run,
        made_progress=made_progress,
        stagnant_message=stagnant_message,
        finished=finished,
        log_file=log_file,
        commit=commit,
        verify=verify,
        verify_timeout=verify_timeout,
        require_verify=require_verify,
    )
    if commit:
        if recorder is None:
            raise ValueError("commit=True には recorder が必要です")
        reason = check_commit_ready(workdir, recorder.state_files, commit_branch_prefixes)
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
    finished: Callable[[], bool] | None,
    on_event: Callable[[AgentEvent], None] | None,
    log_file: Path | None,
    recorder: RunRecorder | None,
    commit: bool,
    verify: tuple[str, ...],
    verify_timeout: int,
    require_verify: bool,
) -> tuple[int, StopReason]:
    """run_loop の本体。(終了コード, stop_reason) を返す。"""
    stagnant = 0
    last_failure: str | None = None  # 直前の反復の検証の失敗（次のプロンプトに足す）
    last_checked: VerifyResult | None = None  # この起動で最後に走らせた検証

    def all_done() -> tuple[int, StopReason]:
        nonlocal last_checked
        if require_verify and last_checked is None:  # 起動時点で全完了: 一度だけ検証して決める
            last_checked = run_verify(verify, workdir, verify_timeout)
            print(last_checked.summary(), flush=True)
            if recorder is not None:
                recorder.save_verify(last_checked)
        return all_done_exit_code(last_checked, require_verify), "all_done"

    for iteration in range(1, max_iterations + 1):
        if recorder is not None:
            recorder.begin_iteration(iteration)
        call = prepare(iteration)
        if isinstance(call, int):
            reason: StopReason = "all_done" if call == 0 else "prepare_stopped"
            if recorder is not None:
                recorder.save_stop(reason)
            return all_done() if call == 0 else (call, reason)
        if last_failure is not None:
            call = replace(call, prompt=f"{call.prompt.rstrip()}\n\n{last_failure}")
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
        checked: VerifyResult | None = None
        if verify:  # after_run の後なので反映後の状態を検証する。異常終了の回も記録する
            checked = run_verify(verify, workdir, verify_timeout)
            print(checked.summary(), flush=True)
            if recorder is not None:
                recorder.save_verify(checked)
            last_failure = failure_prompt(checked)
            last_checked = checked
        if commit and recorder is not None:
            try:
                _commit(workdir, recorder, iteration, call, result, checked)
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

        # コミットの後（その回の差分を残す）、停滞判定の前（全部 done にした回を stagnant にしない）
        if finished is not None and finished():
            return all_done()

        if made_progress(post):  # type: ignore[arg-type]
            stagnant = 0
        else:
            stagnant += 1
            if stagnant >= max_stagnant:
                print(stagnant_message(stagnant), flush=True)
                return 1, "stagnant"

    print(max_iterations_message(workdir, max_iterations), flush=True)
    return 1, "max_iterations"


def all_done_exit_code(checked: VerifyResult | None, require_verify: bool) -> int:
    """全完了のときの終了コード。最後の検証が失敗していれば警告を出し、require_verify なら 1。"""
    if checked is None or checked.ok:
        return 0
    failed = checked.failed
    assert failed is not None
    message = f"警告: 最後の検証が失敗したまま全タスクが完了しました（{failed.command} — {failed.status_text()}）。"
    if require_verify:
        message += "--require-verify のため終了コードは 1 です。"
    print(message, flush=True)
    return 1 if require_verify else 0


def max_iterations_message(workdir: Path, max_iterations: int) -> str:
    """上限で止まったときの表示。todo.json が読めれば残りのタスク数と、続きから再開する方法を添える。"""
    lines = [f"\nイテレーション上限（{max_iterations} 回）に達しました。中断します。"]
    state = load_todo_state(workdir)
    if state is not None and not state["parse_error"] and not is_all_done(state):
        lines.append(
            f"残り {count_open(state)} / {len(state['tasks'])} タスク（{workdir / TODO_FILE}）。"
            f"{TODO_FILE} を残したまま同じ目標・同じ --workdir で起動し直すと続きから始まります"
            "（--max-iterations は残りの分でよい）。"
        )
    return "\n".join(lines)


def _commit(
    workdir: Path,
    recorder: RunRecorder,
    iteration: int,
    call: IterationCall,
    result: AgentResult,
    checked: VerifyResult | None,
) -> None:
    """今回の差分をコミットし、commit.json に残す。新しく done になったタスク名は件名と本文に載せる（無ければ outcome を件名に）。"""
    directory = recorder.iteration_dir(iteration)
    titles = newly_done_titles(
        load_todo_state(directory / "before"), load_todo_state(directory / "after")
    )
    outcome = "violation" if result.violations else result.status
    message = build_message(
        recorder.workflow,
        iteration,
        outcome,
        {
            "Run-Id": recorder.run_id,
            "Iteration": iteration,
            "Component": call.resolved.component,
            "Model": result.model or call.resolved.alias,
            "Outcome": outcome,
            "Verify": checked.trailer() if checked is not None else None,
        },
        titles=titles,
    )
    info = commit_iteration(workdir, message, recorder.state_files)
    recorder.save_commit(info)
    if info is None:
        print("コミット: 差分なし", flush=True)
    else:
        print(f"コミット: {info['hash'][:8]} {info['subject']}", flush=True)
