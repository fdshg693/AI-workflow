""".env の読み込み。場所は `claude_docker.paths` が決め、作業先のフォルダは探さない。

作業先は他人も書ける対象リポジトリでありうる。`.env` の変数はすべて環境に入るので、コミットされた
`GIT_SSH_COMMAND` などで任意のコマンドが動いてしまう。

既存の環境変数と、先に読んだ `.env` の値は上書きしない（`override=False`）。
"""

from __future__ import annotations

from dotenv import load_dotenv

from .config import PLACES


def load_environment() -> None:
    for path in PLACES.env_candidates():
        load_dotenv(path, override=False)
