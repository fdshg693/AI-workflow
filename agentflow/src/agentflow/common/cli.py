"""ワークフローのエントリスクリプトが共有する CLI の小道具（設定の読み込み・共通オプション）。

オプション名は旧 claude-wrapper と互換にする（--model / --max-iterations / --max-turns / --max-stagnant / --workdir）。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from agentflow.common.config import Config, Resolved, load_config
from agentflow.common.env import load_dotenv
from agentflow.common.verify import VERIFY_TIMEOUT_SECONDS, parse_command

# --max-turns が上書きするコアとキー。ほかのコアの上限は単位が違うので上書きしない。
MAX_TURNS_CORE = "claude"
MAX_TURNS_KEY = "max_turns"


def load_config_or_exit(path: Path | None = None) -> Config:
    """agentflow/.env を環境変数に読み込んでから config.toml を読む。"""
    load_dotenv()
    try:
        return load_config(path)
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


def add_loop_args(
    parser: argparse.ArgumentParser, config: Config, workflow: str, *, workdir_default: str
) -> None:
    """todo 系ワークフロー共通の --workdir / --max-iterations / --max-turns / --max-stagnant / --commit / --verify / --verify-timeout。"""
    settings = config.workflow(workflow).settings
    parser.add_argument(
        "--workdir",
        default=workdir_default,
        help=f"todo.json / NEXT.md / 成果物を置く作業ディレクトリ（既定: ./{workdir_default}、CWD 基準）",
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
        "--commit",
        action="store_true",
        help=(
            "各反復の後で workdir の差分を git commit --no-verify する（state ファイルは除く）。"
            "dogfood/ で始まるブランチで、開始時に差分が無いときだけ起動できる"
        ),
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


def check_args(parser: argparse.ArgumentParser, args: argparse.Namespace, config: Config) -> None:
    for key in ("max_iterations", "max_turns", "max_stagnant", "verify_timeout"):
        value = getattr(args, key, None)
        if value is not None and value <= 0:
            parser.error(f"--{key.replace('_', '-')} は正の整数が必要です")
    if args.model is not None and not config.catalog.is_allowed(args.model):
        parser.error(
            f"不明な --model {args.model!r}（許可: {config.catalog.allowed_text()}）。"
            "実 ID はカタログの id に書いてください"
        )
    for command in getattr(args, "verify", None) or ():
        try:
            parse_command(command)
        except ValueError as exc:
            parser.error(f"--verify {command!r} を分けられません: {exc}")


def apply_max_turns(resolved: Resolved, max_turns: int | None) -> Resolved:
    if max_turns is None:
        return resolved
    return resolved.with_limit(MAX_TURNS_CORE, MAX_TURNS_KEY, max_turns)
