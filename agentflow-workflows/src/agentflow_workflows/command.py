"""ワークフローのエントリスクリプトが共有する CLI の小道具（設定の読み込み・共通オプション・extra の検査）。

オプション名は旧 claude-wrapper と互換にする（--model / --max-iterations / --max-turns / --max-stagnant / --workdir）。
"""

from __future__ import annotations

import argparse
import math
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import anyio
from agentflow.common.ask import AskOptions
from agentflow.common.config import Config, Resolved, load_config
from agentflow.common.registry import CORE_MODULES, Registry
from agentflow.common.env import load_dotenv
from agentflow.common.interface import AgentEvent
from agentflow.common.loop import LoopOptions, resolve_loop_options
from agentflow.common.paths import (
    CONFIG_ENV,
    LOG_DIR_ENV,
    ensure_state_dir,
    env_files,
    log_file_in,
    resolve_config_path,
    resolve_log_dir,
    state_dir,
    use_app_dir,
)
from agentflow.common.run import print_event, print_final, print_results
from agentflow.common.verify import VERIFY_TIMEOUT_SECONDS, parse_command
from agentflow_workflows.entries import workflow_specs

# --max-turns が上書きするコアとキー。ほかのコアの上限は単位が違うので上書きしない。
MAX_TURNS_CORE = "claude"
MAX_TURNS_KEY = "max_turns"

# コマンドの名前。各ワークフローのパーサの prog と meta.json の argv の先頭に使う。
PROG = "agentflow-workflows"

# --show の値と、run() の on_event に渡す表示関数。記録はどれを選んでも同じ細かさで残る。
SHOW_PRINTERS: dict[str, Callable[[AgentEvent], None]] = {
    "final": print_final,
    "tools": print_event,
    "results": print_results,
}
DEFAULT_SHOW = "tools"

# src/agentflow_workflows/command.py → parents[2] が workflow/agentflow-workflows/（pyproject.toml のある場所）
PACKAGE_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class PathArgs:
    """--config / --log-dir の事前パースの結果。common/paths.py の解決順で決めた絶対パス。"""

    config: Path
    log_dir: Path

    @property
    def log_file(self) -> Path:
        return log_file_in(self.log_dir)

    def describe(self) -> str:
        """起動時に出す 1 行（使う設定・読んだ .env・ログの場所）。"""
        envs = "、".join(str(p) for p in env_files() if p.is_file()) or "なし"
        return f"設定: {self.config} ／ .env: {envs} ／ ログ: {self.log_dir}"


def add_path_args(parser: argparse.ArgumentParser) -> None:
    """--config / --log-dir。事前パース用と本体のパーサ（--help に出すため）の両方に登録する。"""
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            f"config.toml のパス（既定: {CONFIG_ENV}、無ければ <作業先の Git ルート>/.agentflow/config.toml"
            " → ~/.config/agentflow/config.toml → agentflow-workflows/config.toml の最初にあるもの）"
        ),
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            f"agent.jsonl・runs/・コアの専用 home を置くディレクトリ"
            f"（既定: {LOG_DIR_ENV}、無ければ <作業先の Git ルート>/.agentflow/logs）"
        ),
    )


def preparse_path_args(argv: Sequence[str]) -> PathArgs:
    """本体のパーサより前に --config / --log-dir だけを読む。

    本体のパーサは config から --model の許可一覧やループ上限の既定値を作るので、config を先に決める必要がある。
    ほかの引数（--help を含む）は読み飛ばし、本体のパーサに任せる。省略形（--conf など）は本体のパーサと同じく受ける。
    未指定のものは common/paths.py の解決順で決める。設定がどこにも無ければ、探した場所を添えて終了する。
    利用者が手で作った作業先の `.agentflow/`（config.toml や .env だけ）にも、ここで `.gitignore` を書く。
    ログディレクトリより先に `--commit` の起動時検査が走り、未追跡の差分として数えられるため。
    """
    use_app_dir(PACKAGE_ROOT)
    pre = argparse.ArgumentParser(add_help=False)
    add_path_args(pre)
    args, _ = pre.parse_known_args(list(argv))
    if state_dir().is_dir():
        ensure_state_dir()
    try:
        config = resolve_config_path(args.config)
    except FileNotFoundError as exc:
        raise SystemExit(f"設定を読めません: {exc}") from exc
    return PathArgs(config=config, log_dir=resolve_log_dir(args.log_dir))


def workflow_parser(workflow: str, description: str) -> argparse.ArgumentParser:
    """`agentflow-workflows <workflow>` のパーサ。--config / --log-dir を登録済み。"""
    parser = argparse.ArgumentParser(prog=f"{PROG} {workflow}", description=description)
    add_path_args(parser)
    return parser


def recorded_argv(workflow: str, argv: Sequence[str]) -> list[str]:
    """meta.json に残す argv。起動のしかた（コマンド / python -m）によらず `agentflow-workflows <workflow> ...` にそろえる。"""
    return [PROG, workflow, *argv]


def shown_command(*words: str, log_dir: Path | None = None) -> str:
    """画面で案内する `agentflow-workflows ...`。log_dir は、--log-dir を付けて動かしているときだけ渡す。

    words には、後で置き換える `{run_id}` などをそのまま渡せる（引用符を付けない）。
    """
    where = ["--log-dir", shlex.quote(str(log_dir))] if log_dir is not None else []
    return " ".join([PROG, *words, *where])


def load_config_or_exit(path: Path | None = None, *, workflow: str | None = None) -> Config:
    """.env（common/paths.py の env_files()）を環境変数に読み込んでから config.toml を読む。

    path が None なら resolve_config_path() で探す。
    workflow を渡すと、その [workflows.<name>] が無いときも（--help を含めて）ここで終了する。
    ほかのワークフローのテーブルは無くてよい。
    """
    load_dotenv()
    try:
        config = load_config(path, workflows=workflow_specs())
        if workflow is not None:
            config.workflow(workflow)
        return config
    except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        raise SystemExit(f"設定を読めません: {exc}") from exc


def add_model_arg(parser: argparse.ArgumentParser, config: Config, help_prefix: str) -> None:
    parser.add_argument(
        "--model",
        default=None,
        help=(
            f"{help_prefix}（省略時は config.toml のコンポーネントの model、無ければ "
            f"{config.catalog.default_id}）。許可: {config.catalog.allowed_text()}"
        ),
    )


def add_show_arg(parser: argparse.ArgumentParser) -> None:
    """--show。選ばれた値の表示関数は SHOW_PRINTERS から引く。"""
    parser.add_argument(
        "--show",
        choices=tuple(SHOW_PRINTERS),
        default=DEFAULT_SHOW,
        help=(
            "エージェントの出力の見せ方。final: 呼び出しごとに最後の応答だけ"
            "（終わるまで何も出ない。失敗したときは原因を標準エラーに出す）、"
            "tools: 途中の発話・ツール名と入力の要約・終了の要約、"
            "results: tools に加えて、ツールの結果（500 文字までの 1 行）"
            f"（既定: {DEFAULT_SHOW}）。ログに残す内容は変わらない"
        ),
    )


def positive_number(text: str) -> float:
    """argparse の type。0 以下・nan・inf は引数エラーにする（上限として効かないため）。"""
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError(f"正の数が必要です: {text}")
    return value


def add_loop_args(
    parser: argparse.ArgumentParser,
    config: Config,
    workflow: str,
    *,
    workdir_default: str,
    workdir_help: str,
) -> None:
    """反復するワークフロー共通の、作業先・上限・検証・やり直し・質問の期限。

    todo 系だけのもの（--commit など）は add_todo_args() が足す。
    """
    settings = config.workflow(workflow).settings
    parser.add_argument(
        "--workdir",
        default=workdir_default,
        help=workdir_help,
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=settings["max_iterations"],
        help=f"エージェント呼び出しの上限回数（既定: {settings['max_iterations']}）",
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        default=None,
        help=(
            f"1 回の実行内のターン上限。{MAX_TURNS_CORE} コアの limits.{MAX_TURNS_CORE}.{MAX_TURNS_KEY} "
            "だけを全コンポーネントで上書きする（ほかのコアには効かない。既定: config.toml）"
        ),
    )
    parser.add_argument(
        "--max-stagnant",
        type=int,
        default=settings["max_stagnant"],
        help=f"前進しないまま許容する連続回数（既定: {settings['max_stagnant']}）",
    )
    parser.add_argument(
        "--verify",
        action="append",
        default=None,
        metavar="COMMAND",
        help=(
            "各反復の後でアプリが workdir で実行する検証コマンド（複数回指定可。順に実行し最初の失敗で止める）。"
            "シェルを通さず shlex で分ける（環境変数は `env KEY=VALUE cmd`）。"
            "失敗したら出力の末尾を次の反復のプロンプトに足す。コマンドはエージェントが書き換えたコードを実行しうる"
        ),
    )
    parser.add_argument(
        "--verify-timeout",
        type=int,
        default=VERIFY_TIMEOUT_SECONDS,
        help=f"検証コマンド 1 つあたりの上限秒数。超えたら失敗として記録する（既定: {VERIFY_TIMEOUT_SECONDS}）",
    )
    parser.add_argument(
        "--max-total-cost-usd",
        type=positive_number,
        default=None,
        metavar="USD",
        help=(
            "実行全体の費用の上限（既定: なし）。使った額に 1 回の上限（limits.claude.max_budget_usd の"
            "一番大きい値）を足して超えるなら、次の反復を始めずに止める（終了コード 1）。"
            "1 回の費用の上限を持たないコア（claude 以外）を使いうるときと、1 回の上限より小さいときは起動しない"
        ),
    )
    parser.add_argument(
        "--max-total-minutes",
        type=positive_number,
        default=None,
        metavar="MINUTES",
        help=(
            "実行全体の時間の上限（既定: なし。どのコアでも使える）。起動からこの時間が過ぎたら、"
            "次の反復を始めずに止める（終了コード 1）。動いている呼び出しは途中で止めない"
        ),
    )
    parser.add_argument(
        "--wait",
        action="store_true",
        help=(
            "エージェントが失敗したとき、待ってから同じ反復の中でやり直す（--max-total-minutes が要る）。"
            "利用上限は解けるまで（時刻が不明なら 15 分ずつ）、過負荷は間隔を広げて 5 回、"
            "理由の分からない失敗は 30 秒後に 1 回。利用上限と過負荷を見分けるのは claude だけ。"
            "認証・1 回の上限・タイムアウトはやり直さない。待つと実行全体の上限に当たるなら、待たずに止める"
        ),
    )
    parser.add_argument(
        "--ask-timeout-minutes",
        type=positive_number,
        default=None,
        metavar="MINUTES",
        help=(
            "1 つの質問の答えを待つ時間（既定: config.toml の [ask] timeout_minutes、"
            f"今は {config.ask.timeout_minutes:g}）"
        ),
    )


def add_todo_args(parser: argparse.ArgumentParser, config: Config) -> None:
    """todo 系ワークフローだけの --commit / --require-verify / --fix-final-verify / --ask。"""
    parser.add_argument(
        "--commit",
        action="store_true",
        help=(
            "各反復の後で workdir の差分を git commit --no-verify する（state ファイルは除く）。"
            f"{' / '.join(config.commit_branch_prefixes)} で始まるブランチ（config.toml の"
            " [git] commit_branch_prefixes）で、開始時に差分が無いときだけ起動できる"
        ),
    )
    parser.add_argument(
        "--require-verify",
        action="store_true",
        help=(
            "全タスクが完了しても最後の検証が失敗していたら終了コードを 1 にする（--verify が要る。"
            "stop_reason は all_done のまま）。起動時点で全完了なら検証を 1 回走らせて決める"
        ),
    )
    parser.add_argument(
        "--fix-final-verify",
        action="store_true",
        help=(
            "反復の中で全タスクが完了したとき最後の検証が失敗していたら、--max-iterations の残りから"
            "検証を通すことだけをする反復を 1 回足す（--verify が要る。todo.json は書き込み禁止）。"
            "上限の回に全完了したとき・起動時点で全完了のときは足さない"
        ),
    )
    parser.add_argument(
        "--ask",
        action="store_true",
        help=(
            "エージェントが実行中に起動者へ質問できるようにする（claude・codex だけ）。"
            f"質問は `{PROG} asks wait <run_id>` で待ち、`{PROG} asks answer` で答える"
            "（コマンドは起動時に出す）。答えが無ければ、エージェントが決めた進め方で続ける。"
            "待つ時間は 1 回の上限に数えず、--max-total-minutes には数える"
        ),
    )


# 単独では使えないオプションと、一緒に要るもの（--wait では、待つ長さの上限になる）
_NEEDED_OPTIONS = {
    "require_verify": "verify",
    "fix_final_verify": "verify",
    "wait": "max_total_minutes",
    "ask_timeout_minutes": "ask",
}


def _flag(name: str) -> str:
    return f"--{name.replace('_', '-')}"


def check_args(parser: argparse.ArgumentParser, args: argparse.Namespace, config: Config) -> None:
    for key in ("max_iterations", "max_turns", "max_stagnant", "verify_timeout"):
        value = getattr(args, key, None)
        if value is not None and value <= 0:
            parser.error(f"{_flag(key)} は正の整数が必要です")
    if args.model is not None and not config.catalog.is_allowed(args.model):
        parser.error(
            f"不明な --model {args.model!r}（許可: {config.catalog.allowed_text()}）。"
            "実 ID はカタログの id に書いてください"
        )
    for option, needed in _NEEDED_OPTIONS.items():
        if getattr(args, option, False) and not getattr(args, needed, None):
            parser.error(f"{_flag(option)} は {_flag(needed)} と一緒に使います")
    for command in getattr(args, "verify", None) or ():
        try:
            parse_command(command)
        except ValueError as exc:
            parser.error(f"--verify {command!r} を分けられません: {exc}")


def core_names(config: Config, workflow: str, cli_model: str | None = None) -> set[str]:
    """ワークフローのコンポーネントが使いうるコア（model・allowed_models から決まる）と、--model のコア。"""
    names: set[str] = set()
    for component in config.workflow(workflow).components.values():
        names |= component.cores
    if cli_model is not None:
        model = config.catalog.get(cli_model)
        if model is not None:
            names.add(model.core)
    return names


def usable_components(
    config: Config, workflow: str, cli_model: str | None, *, task_models: bool
) -> list[Resolved]:
    """この実行で使いうる、コンポーネントとモデルの組。

    core_names() と違い、実際に選ばれうるものだけを返す（カタログにあるだけのコアは入れない）。
    task_models（タスクごとに model を選べるワークフロー）なら、許すモデルの全部も入れる。
    上限の無いコアのモデルを選んでいれば ValueError。
    """
    settings = config.workflow(workflow)
    return [
        config.resolve_component(workflow, component, task_model=task_model, cli_model=cli_model)
        for component in sorted(settings.components)
        for task_model in (None, *(settings.allowed if task_models else ()))
    ]


def call_cost_cap(
    parser: argparse.ArgumentParser,
    config: Config,
    workflow: str,
    args: argparse.Namespace,
    *,
    task_models: bool,
) -> float | None:
    """--max-total-cost-usd の判定に使う、1 回の費用の上限（使いうるものの最大）。指定が無ければ None。

    守れない指定（上限の分からないコアを使いうる・1 回も動けない）なら引数エラーで終了する。
    """
    total = args.max_total_cost_usd
    if total is None:
        return None
    try:
        usable = usable_components(config, workflow, args.model, task_models=task_models)
    except ValueError as exc:
        parser.error(f"--max-total-cost-usd の 1 回の上限を決められません: {exc}")
    caps = [(resolved.core.call_cost_cap(resolved.limits), resolved) for resolved in usable]
    unknown = sorted({f"{r.alias}（コア {r.core.name}）" for cap, r in caps if cap is None})
    if unknown:
        where = "--model・components.<c>.model"
        if task_models:
            where += "・allowed_models"
        parser.error(
            "--max-total-cost-usd は、1 回の費用の上限を持つコア（claude）だけで使えます。"
            f"この実行で使いうるモデル: {', '.join(unknown)}。"
            f"{where} を claude のモデルだけにするか、--max-total-minutes を使ってください"
        )
    cap, largest = max(((c, r) for c, r in caps if c is not None), key=lambda pair: pair[0])
    if cap > total:
        parser.error(
            f"--max-total-cost-usd {total:g} は 1 回の上限 {cap:g} より小さいので、1 回も動けません。"
            f"上限を上げるか、{config.path} の [workflows.{workflow}.components.{largest.component}] の "
            f"limits.{largest.core.name}.max_budget_usd を下げてください"
        )
    return cap


def ask_options(
    parser: argparse.ArgumentParser,
    config: Config,
    workflow: str,
    args: argparse.Namespace,
    *,
    task_models: bool,
) -> AskOptions | None:
    """--ask の選択肢（待つ時間と、画面に出すコマンド）。指定が無ければ None。

    質問ツールを渡せないコアを使いうるなら、引数エラーで終了する（途中の回で初めて失敗させない）。
    """
    if not args.ask:
        return None
    try:
        usable = usable_components(config, workflow, args.model, task_models=task_models)
    except ValueError as exc:
        parser.error(f"--ask を使えるかを確かめられません: {exc}")
    unsupported = sorted(
        {f"{r.alias}（コア {r.core.name}）" for r in usable if not r.core.capabilities.ask}
    )
    if unsupported:
        where = "--model・components.<c>.model" + ("・allowed_models" if task_models else "")
        parser.error(
            "--ask は、質問に対応したコア（claude・codex）だけで使えます。"
            f"この実行で使いうるモデル: {', '.join(unsupported)}。{where} を見直してください"
        )
    limits = config.ask
    if args.ask_timeout_minutes is not None:
        limits = replace(limits, timeout_minutes=args.ask_timeout_minutes)
    log_dir = resolve_log_dir(args.log_dir) if args.log_dir is not None else None

    def asks(*words: str) -> str:
        return shown_command("asks", *words, log_dir=log_dir)

    return AskOptions(
        limits,
        start_hint=(
            f"質問か終了を待つ: {asks('wait', '{run_id}')}\n"
            f"人間が別の端末で答える: {asks('reply', '{run_id}')}"
        ),
        question_hint=(
            '答える（後ろに --select <番号>、--text "答え"、--delegate（任せる）のどれかを付ける）:\n'
            f"  {asks('answer', '{run_id}', '{number}')}"
        ),
    )


def loop_options(
    parser: argparse.ArgumentParser,
    config: Config,
    workflow: str,
    args: argparse.Namespace,
    *,
    task_models: bool,
    **chosen: Any,
) -> LoopOptions:
    """add_loop_args() の引数と、ワークフローが足した選択（chosen）から LoopOptions を作る。

    守れない指定（費用の上限を持たないコアでの --max-total-cost-usd など）なら引数エラーで終了する。
    """
    return resolve_loop_options(
        config,
        workflow,
        max_iterations=args.max_iterations,
        max_stagnant=args.max_stagnant,
        verify=tuple(args.verify or ()),
        verify_timeout=args.verify_timeout,
        max_total_cost_usd=args.max_total_cost_usd,
        call_cost_cap_usd=call_cost_cap(parser, config, workflow, args, task_models=task_models),
        max_total_minutes=args.max_total_minutes,
        wait=args.wait,
        ask=ask_options(parser, config, workflow, args, task_models=task_models),
        **chosen,
    )


def missing_extras(config: Config, names: set[str]) -> list[str]:
    """names のコアのうち SDK が入っていないものの extra 名（重複なし・ソート済み）。"""
    return sorted(
        {e for n in names if n in config.cores and (e := config.cores[n].missing_dependency())}
    )


def installed_extras() -> list[str]:
    """登録済みのコアのうち、SDK が入っている extra 名（入れ直しで落とさないため案内に含める）。"""
    registry = Registry()
    extras = set()
    for name in CORE_MODULES:
        core = registry.get(name)
        if core.sdk_extra is not None and core.missing_dependency() is None:
            extras.add(core.sdk_extra)
    return sorted(extras)


def install_hint(extras: list[str]) -> str:
    """足りない extra を入れ直すコマンド。ソース（pyproject.toml）が見つからなければプレースホルダにする。"""
    root = str(PACKAGE_ROOT) if (PACKAGE_ROOT / "pyproject.toml").is_file() else f"<{PROG} のパス>"
    joined = f"[{','.join(extras)}]" if extras else ""
    flags = "".join(f" --extra {e}" for e in extras)
    return (
        f'  uv tool で入れているなら: uv tool install --reinstall --editable "{root}{joined}"\n'
        f"  アンブレラの中で使うなら: uv sync --package {PROG}{flags}\n"
        f"`skill-tools tools install {PROG}` を実行し直すと extra は [claude] だけに戻るので、"
        "そのときはもう一度入れ直してください"
    )


def check_core_dependencies(config: Config, workflow: str, cli_model: str | None = None) -> None:
    """起動時（エージェントを呼ぶ前）に、使いうるコアの SDK が入っているかを確かめ、足りなければ終了する。

    実行の途中でタスクの model のコアに切り替わって初めて import に失敗するのを防ぐ。
    --help では呼ばない（各ワークフローの main が parse_args の後で呼ぶ）。
    """
    missing = missing_extras(config, core_names(config, workflow, cli_model))
    if not missing:
        return
    extras = sorted(set(missing) | set(installed_extras()))
    raise SystemExit(
        f"[workflows.{workflow}] が使いうるコアの SDK が入っていません（足りない extra: "
        f"{', '.join(missing)}）。入っている extra と合わせて入れ直してください:\n{install_hint(extras)}"
    )


def keep_awake() -> None:
    """Mac が放置でスリープすると、無人の実行が止まる。このプロセスが終わるまで防ぐ（蓋を閉じた場合は防げない）。"""
    if command := shutil.which("caffeinate"):
        subprocess.Popen([command, "-i", "-w", str(os.getpid())])


def run_todo_loop(
    workflow: str,
    description: str,
    run: Callable[..., Awaitable[int]],
    argv: Sequence[str] | None,
    *,
    model_help: str,
    workdir_default: str,
    task_models: bool,
) -> int:
    """todo 系ワークフロー（todo_runner / todo_detail_runner）共通の main() の本体。
    引数を読んで run() を実行し、終了コードを返す。

    task_models は、タスクごとに model を選べるか（使いうるコアの範囲が変わる）。
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    paths = preparse_path_args(argv)
    config = load_config_or_exit(paths.config, workflow=workflow)
    parser = workflow_parser(workflow, description)
    parser.add_argument("goal", help="達成したい目標")
    add_model_arg(parser, config, model_help)
    add_loop_args(
        parser,
        config,
        workflow,
        workdir_default=workdir_default,
        workdir_help=(
            f"todo.json / NEXT.md / 成果物を置く作業ディレクトリ（既定: ./{workdir_default}、CWD 基準）"
        ),
    )
    add_todo_args(parser, config)
    add_show_arg(parser)
    args = parser.parse_args(argv)
    check_args(parser, args, config)
    options = loop_options(
        parser,
        config,
        workflow,
        args,
        task_models=task_models,
        commit=args.commit,
        require_verify=args.require_verify,
        fix_final_verify=args.fix_final_verify,
    )
    check_core_dependencies(config, workflow, args.model)
    print(paths.describe(), flush=True)
    if args.wait:
        keep_awake()
    exit_code = anyio.run(
        lambda: run(
            args.goal,
            Path(args.workdir).resolve(),
            config,
            options=options,
            cli_model=args.model,
            max_turns=args.max_turns,
            on_event=SHOW_PRINTERS[args.show],
            log_file=paths.log_file,
            argv=recorded_argv(workflow, argv),
        )
    )
    return exit_code


def apply_max_turns(resolved: Resolved, max_turns: int | None) -> Resolved:
    if max_turns is None:
        return resolved
    return resolved.with_limit(MAX_TURNS_CORE, MAX_TURNS_KEY, max_turns)
