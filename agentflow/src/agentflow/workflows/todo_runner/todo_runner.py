"""TODO ファイル駆動の自律タスク実行ループ。コンポーネントは `worker`。

通常の AI CLI ツールではタスクごとにコンテキスト（記憶）が積み重なり、
コンパクションで圧縮してもコンテキストを完全にはクリーンにできない。
このスクリプトは以下の仕組みでそれを解決する:

- エージェントは目標をタスクに分割して todo.json に保存する
- 1 回のエージェント呼び出しでは 1 タスクだけを完了させ、
  次タスクへの引継ぎ事項を NEXT.md に書いて終了する
- アプリ側はエージェント終了ごとに todo.json を検査し、全タスク完了まで
  **新しいセッション**（= 完全にクリーンなコンテキスト）でエージェントを呼び直す。
  その際、システムプロンプトとともに NEXT.md の内容を注入し、NEXT.md は空にする

各イテレーションはコアの run()（常に新規セッション）で実行されるため、エージェントが持つ記憶は
「固定システムプロンプト + 目標 + NEXT.md の注入内容 + todo.json 等の実ファイル」だけに限定される。
todo_detail_runner と違い、todo.json はエージェントが直接編集する。

使い方:
    agentflow todo_runner "達成したい目標" [--workdir DIR] [--model <エイリアス>] [--config PATH] [--log-dir DIR]
    python -m agentflow.workflows.todo_runner.todo_runner ...（CLI を入れずに起動するとき）
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

import anyio
from agentflow.common.cli import (
    add_loop_args,
    add_model_arg,
    apply_max_turns,
    check_args,
    check_core_dependencies,
    load_config_or_exit,
    preparse_path_args,
    recorded_argv,
    workflow_parser,
)
from agentflow.common.config import Config
from agentflow.common.handoff import NEXT_FILE, read_and_clear_handoff
from agentflow.common.interface import AgentEvent, AgentResult
from agentflow.common.loop import IterationCall, resolve_loop_limits, run_loop
from agentflow.common.run import print_event
from agentflow.common.run_record import RunRecorder
from agentflow.common.verify import VERIFY_TIMEOUT_SECONDS, verify_guidance
from agentflow.common.todo import TODO_FILE, count_done, is_all_done, load_todo_state

WORKFLOW = "todo_runner"
COMPONENT = "worker"

# 毎イテレーション共通で注入するシステムプロンプトのテンプレート。
# エージェントに課す役割:
#   1. 目標をタスク分割して todo.json を管理する
#   2. 1 回の実行では 1 タスクだけ完了させる（コンテキスト肥大化を防ぐ）
#   3. 1 タスク終わるごとに NEXT.md へ次タスクへの引継ぎ事項を書く
#
# ツール名はエージェントごとに違うので書かない（コアは tool_guidance で補足できる）。
# Claude の Haiku は cwd を正しく絶対パスへ解決できず "/" 始まりのパスに迷走することが
# あったため、作業ディレクトリの絶対パスを明示し、絶対パス指定を強制する。
SYSTEM_PROMPT_TEMPLATE = """\
あなたは自律タスク実行エージェントです。
作業ディレクトリは「{workdir}」です。この中のファイルだけを操作し、
与えられた目標を段階的に完了させます。あなたのコンテキストは今回の実行限りです。
実行が終わると記憶は失われるため、続きは todo.json と NEXT.md の内容だけを頼りに
別のエージェントが引き継ぎます。

## ファイルパスの指定方法（重要）

- ファイルを読み書きするときは、必ず「{workdir}」で始まる絶対パスを使うこと。
  例: {workdir_example}
- 「/」で始まるが作業ディレクトリで始まらないパス（例: /todo.json, /work/todo.json）や、
  相対パス（例: ./todo.json）は絶対に使わないこと。

## 手順（必ずこの順番で行うこと）

1. 作業ディレクトリの {TODO_FILE} を確認する。
   - 存在しない場合: 目標を「1回の実行で完了できる」独立した小タスクに分割し、
     次の JSON 形式で {TODO_FILE} に保存する:
     {"tasks": [{"id": 1, "title": "タスク内容", "status": "pending"}, ...]}
     status は "pending" / "in_progress" / "done" のいずれかとする。
   - 存在する場合: それを正として扱う（勝手にタスクを追加・削除しない）。

2. 今回の実行では、未完了タスク（status が "done" でないもの）のうち
   id が最小のもの 1 つだけを実行する。複数タスクをまとめて実行してはいけない。
   - 着手時にそのタスクの status を "in_progress" に更新する。
   - 作業を完了させ、status を "done" に更新する。

3. タスクが完了したら、次の実行を担当するエージェントへの引継ぎ事項を
   {NEXT_FILE} に書く。内容は簡潔に:
   - 次に実行すべきタスクの id と概要
   - 今回作成・変更したファイルと、作業の続きに必要な事実・注意点
   あなたの記憶は引き継がれないため、{NEXT_FILE} に書かなかった情報は失われる。

4. {NEXT_FILE} を書いたら今回の実行は終了する。
   残りのタスクは次回以降の実行が担当するので、続けて実行してはいけない。

5. {TODO_FILE} の全タスクが "done" 済みなら、新たな作業はせず
   「全タスク完了」とだけ報告して終了する。

## 制約

- 使ってよいのは、作業ディレクトリ内のファイルの読み取り・検索・作成・編集だけ。
  シェルやコマンドは実行しない。{tool_guidance}
- 作業ディレクトリ「{workdir}」の外のファイルは読み書きしない。
- {TODO_FILE} と {NEXT_FILE} は作業ディレクトリ直下に置く。
"""


def build_system_prompt(workdir: Path, tool_guidance: str = "", verify: Sequence[str] = ()) -> str:
    """作業ディレクトリの絶対パスと、コアのツールの補足を埋め込んだシステムプロンプトを生成する。

    verify（--verify のコマンド）があれば、アプリが検証することを末尾に足す（置換の後に足すので
    コマンドの中の `{...}` は置き換えない）。
    """
    guidance = f"\n  {tool_guidance.strip()}" if tool_guidance.strip() else ""
    return (
        SYSTEM_PROMPT_TEMPLATE.replace("{workdir_example}", str(workdir / TODO_FILE))
        .replace("{workdir}", str(workdir))
        .replace("{TODO_FILE}", TODO_FILE)
        .replace("{NEXT_FILE}", NEXT_FILE)
        .replace("{tool_guidance}", guidance)
    ) + verify_guidance(verify)


def build_prompt(goal: str, workdir: Path, state: dict | None, handoff: str) -> str:
    """毎イテレーションのユーザープロンプト。NEXT.md の内容をここで注入する。"""
    parts = [f"目標: {goal}", f"作業ディレクトリ: {workdir}", ""]
    if state is None:
        parts.append(
            f"{TODO_FILE} はまだ存在しません。目標をタスクに分割して {TODO_FILE} を作成し、"
            "最初のタスクを 1 つ完了させてください。"
        )
    elif state["parse_error"]:
        parts.append(
            f"{TODO_FILE} が壊れています（{state['parse_error']}）。"
            "修復してから次の未完了タスクを 1 つ完了させてください。"
        )
    else:
        parts.append(f"{TODO_FILE} の未完了タスクのうち、次の 1 つを完了させてください。")
    parts.append("")
    if handoff:
        parts.append("前回の実行からの引継ぎ事項:")
        parts.append("---")
        parts.append(handoff)
        parts.append("---")
    else:
        parts.append("（前回からの引継ぎ事項はありません）")
    return "\n".join(parts)


def build_fix_prompt(goal: str, workdir: Path) -> str:
    """最後の検証の修正反復（--fix-final-verify）のプロンプト。失敗の出力は run_loop が末尾に足す。"""
    return "\n".join(
        [
            f"目標: {goal}",
            f"作業ディレクトリ: {workdir}",
            "",
            f"{TODO_FILE} の全タスクは完了していますが、最後の検証が失敗しています。",
            "今回は、この下の検証の失敗を直すことだけをしてください。",
            f"{TODO_FILE} は変えず（書き込みはアプリが拒否する）、新しいタスクも作らない。"
            f"{NEXT_FILE} は書き換えなくてよい。",
        ]
    )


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
    検証を通すことだけをする反復を 1 回足す（common/loop.py の run_loop を参照）。
    """
    max_iterations, max_stagnant = resolve_loop_limits(
        config, WORKFLOW, max_iterations=max_iterations, max_stagnant=max_stagnant
    )
    try:
        resolved = config.resolve_component(WORKFLOW, COMPONENT, cli_model=cli_model)
    except ValueError as exc:
        print(f"モデルを決められません: {exc}", flush=True)
        return 1
    resolved = apply_max_turns(resolved, max_turns)
    system_prompt = build_system_prompt(workdir, resolved.core.capabilities.tool_guidance, verify)

    workdir.mkdir(parents=True, exist_ok=True)
    print(f"作業ディレクトリ: {workdir}", flush=True)
    print(f"モデル: {resolved.alias}（コア {resolved.core.name}）", flush=True)

    def finished() -> bool:
        """全タスクが done なら完了の行を出して真。prepare（起動時点）と run_loop（反復の後）で共有する。"""
        state = load_todo_state(workdir)
        if not is_all_done(state):
            return False
        print(f"\n全タスクが完了しました（{count_done(state)} タスク）。", flush=True)
        return True

    def prepare(iteration: int) -> IterationCall | Literal[0]:
        state = load_todo_state(workdir)
        if finished():
            return 0

        # アプリ側で TODO 状態を検査してからエージェントを呼ぶ。
        # システムプロンプトとともに NEXT.md の内容をプロンプトへ注入し、NEXT.md は空にする。
        handoff = read_and_clear_handoff(workdir)
        prompt = build_prompt(goal, workdir, state, handoff)

        total = len(state["tasks"]) if state else 0
        print(
            f"\n=== イテレーション {iteration} (done={count_done(state)}/{total}) ===", flush=True
        )
        return IterationCall(
            resolved,
            prompt=prompt,
            system_prompt=system_prompt,
            access="workspace-write",
        )

    def fix_call(_iteration: int) -> IterationCall:
        return IterationCall(
            resolved,
            prompt=build_fix_prompt(goal, workdir),
            system_prompt=system_prompt,
            access="workspace-write",
        )

    def after_run(_result: AgentResult) -> int:
        return count_done(load_todo_state(workdir))

    most_done = 0

    def made_progress(done: int) -> bool:
        nonlocal most_done
        if done <= most_done:
            return False
        most_done = done
        return True

    def stagnant_message(stagnant: int) -> str:
        return (
            f"\n{stagnant} 回連続でタスクが完了しませんでした。中断します。"
            f"（{workdir / TODO_FILE} を確認してください）"
        )

    recorder = RunRecorder(
        WORKFLOW,
        goal=goal,
        workdir=workdir,
        state_files=(TODO_FILE, NEXT_FILE),
        config_path=config.path,
        argv=argv,
        log_file=log_file,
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
        commit_branch_prefixes=config.commit_branch_prefixes,
    )


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    paths = preparse_path_args(argv)
    config = load_config_or_exit(paths.config, workflow=WORKFLOW)
    parser = workflow_parser(WORKFLOW, "todo.json / NEXT.md 駆動の自律タスク実行ループ")
    parser.add_argument("goal", help="達成したい目標")
    add_model_arg(parser, config, "使うモデル")
    add_loop_args(parser, config, WORKFLOW, workdir_default="todo_workspace")
    args = parser.parse_args(argv)
    check_args(parser, args, config)
    check_core_dependencies(config, WORKFLOW, args.model)
    print(paths.describe(), flush=True)
    exit_code = anyio.run(
        lambda: run(
            args.goal,
            Path(args.workdir).resolve(),
            config,
            cli_model=args.model,
            max_iterations=args.max_iterations,
            max_turns=args.max_turns,
            max_stagnant=args.max_stagnant,
            log_file=paths.log_file,
            argv=recorded_argv(WORKFLOW, argv),
            commit=args.commit,
            verify=args.verify or (),
            verify_timeout=args.verify_timeout,
            require_verify=args.require_verify,
            fix_final_verify=args.fix_final_verify,
        )
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
