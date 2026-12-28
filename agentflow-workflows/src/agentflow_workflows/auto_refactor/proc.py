"""子プロセスの起動と片付け。環境変数の掃除をここに集める。"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

# 起動側の状態がクローンの中の処理へ漏れると、別の venv や別のリポジトリを見てしまう。
_DROP_PREFIXES = ("CLAUDE", "GIT_", "COVERAGE_", "PYTEST_")
_DROP_NAMES = frozenset({"VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT", "UV_NO_SYNC"})


class ProcError(RuntimeError):
    """終了コードが 0 でなかった。"""


def clean_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(_DROP_PREFIXES) and key not in _DROP_NAMES
    }
    # 変更前後のファイルを短時間で入れ替えるので、古い .pyc を読ませない。
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(extra or {})
    return env


def run(
    args: Sequence[str | Path],
    cwd: Path,
    *,
    env: Mapping[str, str] | None = None,
    check: bool = True,
    timeout: float | None = None,
    stdin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [str(arg) for arg in args],
        cwd=cwd,
        env=dict(env) if env is not None else clean_env(),
        input=stdin,
        stdin=subprocess.DEVNULL if stdin is None else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip())[-2000:]
        raise ProcError(f"{' '.join(str(a) for a in args[:6])}（{cwd}）: {detail}")
    return result


def git(cwd: Path, *args: str, check: bool = True) -> str:
    return run(["git", *args], cwd, check=check).stdout


# --- 残ったプロセスの片付け ---

_SWEEPS = 5  # 止める直前に子を作られることがあるので、新しく見つからなくなるまで探し直す


def kill_marked(name: str, value: str) -> set[int]:
    """環境変数 name が value のプロセスをすべて止め、止めた番号を返す。

    value は実行ごとに違う値にする。失敗しても例外にせず、警告だけを出す。
    """
    killed: set[int] = set()
    try:
        for _ in range(_SWEEPS):
            found = _marked(name, value) - killed - {os.getpid()}
            if not found:
                break
            for pid in found:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass  # 探した後に自分で終わった
            killed |= found
    except (OSError, subprocess.SubprocessError, ProcError) as exc:
        print(f"警告: テストが残したプロセスを片付けられません: {exc}", file=sys.stderr)
    return killed


def _marked(name: str, value: str) -> set[int]:
    if sys.platform == "linux":
        return _marked_linux(Path("/proc"), f"{name}={value}".encode())
    # -E は、コマンドラインの後ろに環境変数を空白区切りで並べる。
    listing = run(["ps", "-axww", "-E", "-o", "pid=,command="], Path("/"), timeout=30).stdout
    mark = re.compile(rf"\s{re.escape(f'{name}={value}')}(?!\S)")
    return {int(line.split(None, 1)[0]) for line in listing.splitlines() if mark.search(line)}


def _marked_linux(proc: Path, entry: bytes) -> set[int]:
    found = set()
    for directory in proc.iterdir():
        if not directory.name.isdigit():
            continue
        try:
            environ = (directory / "environ").read_bytes()
        except OSError:
            continue  # 終わったか、ほかのユーザーのプロセス
        if entry in environ.split(b"\0"):
            found.add(int(directory.name))
    return found
