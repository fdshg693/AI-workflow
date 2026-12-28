"""変更前のテストと解析の結果の置き場。

- クローンの中（``Workspace.cache``）: そのクローンでだけ使う
- クローンの外（``<home の親>/.results``）: 同じ内容・同じ環境の、別のクローンでも使う。開始時の
  コミットの結果で、失敗の無いものだけを置き、``MAX_AGE_DAYS`` で捨てる

キーのどれか 1 つでも違えば使わない。ロックに無いもの（``--with`` のパッケージなど）はキーに入れられないので、
期限で補う。
"""

from __future__ import annotations

import hashlib
import json
import platform
import tempfile
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from agentflow_workflows.auto_refactor.config import PROJECT_DIR
from agentflow_workflows.auto_refactor.proc import run
from agentflow_workflows.auto_refactor.workspace import Workspace

SHARED = ".results"  # クローンの ID は英数字で始まるので、名前がぶつからない
MAX_AGE_DAYS = 7
_HOME = "{auto-refactor-home}"
# 結果の作り方と形を決めるコード。変わったら、前の結果は使わない。
_CODE = ("config.py", "measure.py", "proc.py", "results.py", "testing.py", "pytest_plugin")


@lru_cache
def _code() -> str:
    digest = hashlib.sha256()
    for name in _CODE:
        path = PROJECT_DIR / name
        for file in sorted(path.glob("*.py")) if path.is_dir() else [path]:
            digest.update(file.read_bytes())
    return digest.hexdigest()


def environment(ws: Workspace) -> list[str]:
    """ツリーに無い条件。クローンの中で動くものの版を聞く。"""
    found = [platform.system(), platform.release(), platform.machine()]
    for command in ([ws.python, "-VV"], *([name, "--version"] for name in ("uv", "node", "pnpm"))):
        try:
            done = run(command, ws.root, env=ws.env(), check=False, timeout=60)
            found.append(f"{done.returncode} {done.stdout.strip()}")
        except FileNotFoundError:
            found.append("なし")
    return found


class Results:
    """いまのツリーの結果を読み書きする。ツリーを変えたら作り直す。"""

    def __init__(self, ws: Workspace):
        self.ws = ws
        self.shared = ws.home.parent / SHARED
        self.tree = ws.tree_key()
        self.common = [self.tree, _code(), environment(ws)]
        # テスト名などにクローンの場所が入る。決まった文字列に置き換えて保存し、読むときに戻す。
        self.place = json.dumps(str(ws.home), ensure_ascii=False)[1:-1]

    def _name(self, kind: str, parts: list[Any]) -> str:
        key = json.dumps([*self.common, *parts], sort_keys=True)
        return f"{kind}-{hashlib.sha256(key.encode()).hexdigest()[:32]}.json"

    def load(self, kind: str, parts: list[Any], *, shared_only: bool = False) -> dict | None:
        """無い・壊れている・古いなら None。"""
        name = self._name(kind, parts)
        folders = [self.shared] if shared_only else [self.ws.cache, self.shared]
        for folder in folders:
            path = folder / name
            try:
                if folder == self.shared and _expired(path):
                    continue
                data = json.loads(path.read_text(encoding="utf-8").replace(_HOME, self.place))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                return data
        return None

    def save(self, kind: str, parts: list[Any], data: dict, *, share: bool) -> None:
        """share は、失敗の無い結果のときだけ真にする。"""
        name = self._name(kind, parts)
        text = json.dumps(data, ensure_ascii=False).replace(self.place, _HOME)
        _write(self.ws.cache / name, text)
        # 途中のツリーは、ほかのクローンに現れない。
        if share and self.tree == self.ws.start_key():
            self.shared.mkdir(exist_ok=True)
            for old in self.shared.iterdir():
                if _expired(old):
                    old.unlink(missing_ok=True)
            _write(self.shared / name, text)


def _expired(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime > MAX_AGE_DAYS * 86400
    except FileNotFoundError:
        return True  # 同時に動く別の run が消した


def _write(path: Path, text: str) -> None:
    """同時に動く run があるので、書き終えたものだけを見せる。"""
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=".tmp-", delete=False
    ) as file:
        file.write(text)
    Path(file.name).replace(path)
