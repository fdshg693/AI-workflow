"""認可済みの GitHub ISSUE 1 件を処理する入口。

    issue-to-pr --repository owner/repo --issue-number N [--checkout <対象の clone>]
    issue-to-pr init

`python -m issue_to_pr` でも同じ。`init` は設定を見本から作る。
結果は 1 行の JSON で標準出力に出す。終了コードは次のとおり。
0 は PR を確認できた場合、1 は処理に失敗した場合、2 は引数または設定が不正な場合。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from claude_docker.config import api_key

from .config import PLACES, Config
from .environment import load_environment
from .git_target import split_repository
from .pipeline import run

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


def _repository(value: str) -> str:
    try:
        split_repository(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return value


def _issue_number(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("正の整数を指定してください") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("正の整数を指定してください")
    return number


def _checkout(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_dir():
        raise argparse.ArgumentTypeError(f"フォルダがありません: {path}")
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="issue-to-pr",
        description="認可済みの ISSUE 1 件を Docker で処理し、GitHub 上の PR を確認する",
        epilog="issue-to-pr init で、設定を見本から作る",
    )
    parser.add_argument(
        "--repository", type=_repository, required=True, help="対象リポジトリ（owner/repo）"
    )
    parser.add_argument(
        "--issue-number", type=_issue_number, required=True, help="処理する ISSUE の番号"
    )
    parser.add_argument(
        "--checkout",
        type=_checkout,
        help="対象リポジトリの手元の clone。省略時は、起動したフォルダ、workflow/、その親の順に、"
        "origin が一致するものを使う",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help=f"設定ファイル。省略時は {PLACES.variable}、init の作る場所、clone の中の順に探す",
    )
    return parser


def _init(argv: Sequence[str]) -> int:
    argparse.ArgumentParser(
        prog="issue-to-pr init", description=f"{PLACES.config_candidates()[0]} を見本から作る"
    ).parse_args(argv)
    try:
        print("\n".join(PLACES.init()))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "init":
        return _init(argv[1:])
    args = build_parser().parse_args(argv)
    load_environment()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr
    )
    try:
        path = PLACES.find_config(args.config)
        print(f"設定: {path}", file=sys.stderr)
        config = Config.from_env(path)
        # 無いときの説明には手元のパスが入る。ISSUE に投稿されないよう、GitHub を呼ぶ前に確かめる。
        api_key(PLACES.env_candidates())
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    result = run(config, args.repository, args.issue_number, args.checkout)
    print(json.dumps(result, ensure_ascii=False))
    return EXIT_OK if result["success"] else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
