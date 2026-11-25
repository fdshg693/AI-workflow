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
    python workflows/todo_runner/todo_runner.py "達成したい目標" [--workdir DIR] [--model <エイリアス>]
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path

import anyio

import _paths  # noqa: F401
from common.cli import (
    add_loop_args,
    add_model_arg,
    apply_max_turns,
    check_args,
    load_config_or_exit,
)
from common.config import Config
from common.interface import AgentEvent
from common.run import print_event, run_agent

WORKFLOW = "todo_runner"
COMPONENT = "worker"
TODO_FILE = "todo.json"
NEXT_FILE = "NEXT.md"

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


def build_system_prompt(workdir: Path, tool_guidance: str = "") -> str:
    """作業ディレクトリの絶対パスと、コアのツールの補足を埋め込んだシステムプロンプトを生成する。"""
    guidance = f"\n  {tool_guidance.strip()}" if tool_guidance.strip() else ""
    return (
        SYSTEM_PROMPT_TEMPLATE.replace("{workdir_example}", str(workdir / TODO_FILE))
        .replace("{workdir}", str(workdir))
        .replace("{TODO_FILE}", TODO_FILE)
        .replace("{NEXT_FILE}", NEXT_FILE)
        .replace("{tool_guidance}", guidance)
    )


def load_todo_state(workdir: Path) -> dict | None:
    """todo.json を読み込む。未作成なら None、壊れていれば parse_error を返す。"""
    path = workdir / TODO_FILE
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"tasks": [], "parse_error": str(exc)}
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        return {"tasks": [], "parse_error": "todo.json に tasks リストがありません"}
    return {"tasks": tasks, "parse_error": None}


def count_done(state: dict | None) -> int:
    if not state:
        return 0
    return sum(1 for t in state["tasks"] if isinstance(t, dict) and t.get("status") == "done")


def is_all_done(state: dict | None) -> bool:
    if not state or state["parse_error"] or not state["tasks"]:
        return False
    return all(isinstance(t, dict) and t.get("status") == "done" for t in state["tasks"])


def read_and_clear_handoff(workdir: Path) -> str:
    """NEXT.md を読み込み、内容を返した上で空にする。"""
    path = workdir / NEXT_FILE
    if not path.exists():
        return ""
    content = path.read_text(encoding="utf-8").strip()
    path.write_text("", encoding="utf-8")
    return content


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
) -> int:
    settings = config.workflow(WORKFLOW).settings
    max_iterations = max_iterations or settings["max_iterations"]
    max_stagnant = max_stagnant or settings["max_stagnant"]
    try:
        resolved = config.resolve_component(WORKFLOW, COMPONENT, cli_model=cli_model)
    except ValueError as exc:
        print(f"モデルを決められません: {exc}", flush=True)
        return 1
    resolved = apply_max_turns(resolved, max_turns)
    system_prompt = build_system_prompt(workdir, resolved.core.capabilities.tool_guidance)

    workdir.mkdir(parents=True, exist_ok=True)
    print(f"作業ディレクトリ: {workdir}", flush=True)
    print(f"モデル: {resolved.alias}（コア {resolved.core.name}）", flush=True)

    stagnant = 0
    prev_done = 0

    for iteration in range(1, max_iterations + 1):
        state = load_todo_state(workdir)
        if is_all_done(state):
            print(f"\n全タスクが完了しました（{count_done(state)} タスク）。", flush=True)
            return 0

        # アプリ側で TODO 状態を検査してからエージェントを呼ぶ。
        # システムプロンプトとともに NEXT.md の内容をプロンプトへ注入し、NEXT.md は空にする。
        handoff = read_and_clear_handoff(workdir)
        prompt = build_prompt(goal, workdir, state, handoff)

        total = len(state["tasks"]) if state else 0
        print(
            f"\n=== イテレーション {iteration} (done={count_done(state)}/{total}) ===", flush=True
        )
        result = await run_agent(
            resolved,
            prompt=prompt,
            system_prompt=system_prompt,
            workdir=workdir,
            access="workspace-write",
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

        # 停滞検出: done 数が増えないまま一定回数続いたら中断する。
        done = count_done(load_todo_state(workdir))
        if done > prev_done:
            stagnant = 0
            prev_done = done
        else:
            stagnant += 1
            if stagnant >= max_stagnant:
                print(
                    f"\n{stagnant} 回連続でタスクが完了しませんでした。中断します。"
                    f"（{workdir / TODO_FILE} を確認してください）",
                    flush=True,
                )
                return 1

    print(f"\nイテレーション上限（{max_iterations} 回）に達しました。中断します。", flush=True)
    return 1


def main() -> None:
    config = load_config_or_exit()
    parser = argparse.ArgumentParser(description="todo.json / NEXT.md 駆動の自律タスク実行ループ")
    parser.add_argument("goal", help="達成したい目標")
    add_model_arg(parser, config, "使うモデル")
    add_loop_args(parser, config, WORKFLOW, workdir_default="todo_workspace")
    args = parser.parse_args()
    check_args(parser, args, config)
    exit_code = anyio.run(
        lambda: run(
            args.goal,
            Path(args.workdir).resolve(),
            config,
            cli_model=args.model,
            max_iterations=args.max_iterations,
            max_turns=args.max_turns,
            max_stagnant=args.max_stagnant,
        )
    )
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
