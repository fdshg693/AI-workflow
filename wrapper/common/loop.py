"""反復ワークフローの実行と中断条件を共通化する。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar

from common.config import Config, Resolved
from common.interface import Access, AgentEvent, AgentResult
from common.run import print_event, run_agent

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
) -> int:
    """各回の準備・実行・前進判定を順に行い、終了コードを返す。

    prepare には 1 始まりの回数を渡す。終了時は表示を済ませて 0（完了）か
    1（中断）を返し、実行を続ける場合は IterationCall を返す。
    エージェントが成功した回だけ after_run を呼び、その戻り値を made_progress に渡す。
    """
    stagnant = 0
    for iteration in range(1, max_iterations + 1):
        call = prepare(iteration)
        if isinstance(call, int):
            return call

        result = await run_agent(
            call.resolved,
            prompt=call.prompt,
            system_prompt=call.system_prompt,
            workdir=workdir,
            access=call.access,
            protected_paths=call.protected_paths,
            on_event=on_event,
            log_file=log_file,
        )
        if result.status != "success":
            print(
                f"\nエージェントが異常終了しました（status={result.status} "
                f"reason={result.terminal_reason}）。中断します。",
                flush=True,
            )
            return 1

        if made_progress(after_run(result)):
            stagnant = 0
        else:
            stagnant += 1
            if stagnant >= max_stagnant:
                print(stagnant_message(stagnant), flush=True)
                return 1

    print(f"\nイテレーション上限（{max_iterations} 回）に達しました。中断します。", flush=True)
    return 1
