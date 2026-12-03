"""実行結果の出力を親プロセスへ中継する、またはログファイルへ保存する。"""

from __future__ import annotations

import sys
from pathlib import Path

from .process import RunResult


def relay(result: RunResult) -> None:
    """子プロセスの標準出力・標準エラーを、バイト列のまま親の同じストリームへ書く。"""
    for data, stream in ((result.stdout, sys.stdout), (result.stderr, sys.stderr)):
        if data and stream is not None:
            stream.buffer.write(data)
            stream.buffer.flush()


def save_log(result: RunResult, path: Path, detail: str) -> None:
    """標準出力・標準エラーを 1 ファイルに保存する。

    起動エラー・タイムアウトのときは、出力だけでは原因が分からないため ``detail`` を末尾に足す。
    書き込みの失敗は ``OSError`` のまま呼び出し側へ返す。
    """
    output = result.stdout + result.stderr
    if result.launch_error is not None or result.timed_out:
        output += b"\n" + detail.encode("utf-8", errors="backslashreplace") + b"\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(output)
