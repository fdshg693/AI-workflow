"""一回限りのクエリを送る最小動作確認（読み取り専用）。コンポーネントは `agent`。

使い方:
    agentflow-workflows minimal_agent ["プロンプト"] [--model <エイリアス>] [--show final|tools|results]
        [--config PATH] [--log-dir DIR]
    python -m agentflow_workflows.minimal_agent.minimal_agent ...（CLI を入れずに起動するとき）

設定の行と失敗の知らせは標準エラーに出す。`--show final` の標準出力は答えだけになる。
`--show results` は、既定の表示にツールの結果の行を足す（今は claude コアだけ）。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import anyio
from agentflow_workflows.command import (
    SHOW_PRINTERS,
    add_model_arg,
    add_show_arg,
    check_args,
    check_core_dependencies,
    load_config_or_exit,
    preparse_path_args,
    workflow_parser,
)
from agentflow.common.config import Config
from agentflow.common.interface import AgentEvent
from agentflow.common.run import print_event, run_agent

WORKFLOW = "minimal_agent"
COMPONENT = "agent"
DEFAULT_PROMPT = "自己紹介を1文でお願いします。"


async def run(
    config: Config,
    *,
    prompt: str = DEFAULT_PROMPT,
    cli_model: str | None = None,
    workdir: Path | None = None,
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
) -> int:
    try:
        resolved = config.resolve_component(WORKFLOW, COMPONENT, cli_model=cli_model)
    except ValueError as exc:
        print(f"モデルを決められません: {exc}", file=sys.stderr, flush=True)
        return 1
    result = await run_agent(
        resolved,
        prompt=prompt,
        system_prompt=None,
        workdir=workdir or Path.cwd(),
        access="read-only",
        on_event=on_event,
        log_file=log_file,
    )
    if result.status != "success":
        print(
            f"エージェントが異常終了しました（status={result.status} reason={result.terminal_reason}）",
            file=sys.stderr,
            flush=True,
        )
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    paths = preparse_path_args(argv)
    config = load_config_or_exit(paths.config, workflow=WORKFLOW)
    parser = workflow_parser(WORKFLOW, "一回限りのクエリを送る最小動作確認（読み取り専用）")
    parser.add_argument(
        "prompt",
        nargs="?",
        default=DEFAULT_PROMPT,
        help=f"送るプロンプト（既定: {DEFAULT_PROMPT}）",
    )
    add_model_arg(parser, config, "使うモデル")
    add_show_arg(parser)
    args = parser.parse_args(argv)
    check_args(parser, args, config)
    check_core_dependencies(config, WORKFLOW, args.model)
    print(paths.describe(), file=sys.stderr, flush=True)
    return anyio.run(
        lambda: run(
            config,
            prompt=args.prompt,
            cli_model=args.model,
            on_event=SHOW_PRINTERS[args.show],
            log_file=paths.log_file,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
