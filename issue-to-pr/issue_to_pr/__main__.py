"""認可済みの GitHub ISSUE 1 件を処理する入口。

    python -m issue_to_pr --repository owner/repo --issue-number N

結果は 1 行の JSON で標準出力に出す。終了コードは次のとおり。
0 は PR を確認できた場合、1 は処理に失敗した場合、2 は引数または設定が不正な場合。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence

from .config import Config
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m issue_to_pr",
        description="認可済みの ISSUE 1 件を Docker で処理し、GitHub 上の PR を確認する",
    )
    parser.add_argument(
        "--repository", type=_repository, required=True, help="対象リポジトリ（owner/repo）"
    )
    parser.add_argument(
        "--issue-number", type=_issue_number, required=True, help="処理する ISSUE の番号"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_environment()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr
    )
    try:
        config = Config.from_env()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    result = run(config, args.repository, args.issue_number)
    print(json.dumps(result, ensure_ascii=False))
    return EXIT_OK if result["success"] else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
