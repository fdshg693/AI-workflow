""".env の読み込み。`workflow/issue-to-pr/.env`（gitignore 対象）を `ISSUE_TO_PR_ROOT` 基準の固定パスで解決する。

カレントディレクトリ探索ではなく固定パスにしているのは、リポジトリルート等どこから起動しても
同じ `.env` を拾えるようにするため。既存の環境変数を `.env` の値で上書きしない（`override=False`）。
"""

from __future__ import annotations

from dotenv import load_dotenv

from .config import ISSUE_TO_PR_ROOT

ENV_PATH = ISSUE_TO_PR_ROOT / ".env"


def load_environment() -> None:
    load_dotenv(ENV_PATH, override=False)
