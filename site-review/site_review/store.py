"""記録の置き場所。

``data/<サイト名>/`` に、溜めていくもの（サイトの記録）と、1 回ごとのもの（実行の証跡）を分けて置く。

- ``site.json`` — サイトの記録。ページごとの指紋・初めて見た実行・最後に見た実行
- ``map.html`` — 最後の実行の地図
- ``ledger.json`` — 評価をまたぐ台帳。形は ``ledger.py``
- ``runs/<実行 ID>/run.json`` — 巡回の状態。1 ページごとに保存し、途中から続けられる
- ``runs/<実行 ID>/pages/<番号>/`` — 画像
- ``reviews/<評価 ID>/`` — 評価 1 回の結果（``review.json``）と、それへのユーザーの判断（``feedback.json``）
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import shutil
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parent.parent / "data"
DONE = "done"


class StoreError(RuntimeError):
    pass


@dataclass
class Run:
    id: str
    start: str
    scope: str
    settings: dict
    status: str = "running"  # running / done / auth / blocked / interrupted / error
    reason: str = ""
    candidates: dict[str, str] = field(default_factory=dict)  # URL → 見つけた場所（link / sitemap）
    pages: dict[str, dict] = field(default_factory=dict)
    aliases: dict[str, dict] = field(default_factory=dict)  # 別の URL へ移ったもの
    files: dict[str, dict] = field(default_factory=dict)  # HTML でないもの
    skipped: dict[str, str] = field(default_factory=dict)  # たどらなかった理由
    external: dict[str, str] = field(default_factory=dict)  # 別オリジン・範囲外 → 表示名
    checks: dict[str, int] = field(default_factory=dict)  # 開いていない URL の HTTP の状態
    sitemap: list[str] = field(default_factory=list)
    robots: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    prepared: bool = False
    opened: int = 0  # 開いた回数。上限はこれで数える
    seconds: float = 0.0


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    for attempt in range(10):
        try:
            temporary.replace(path)
            return
        except PermissionError:  # Windows ではウイルス対策などが一瞬つかむことがある
            if attempt == 9:
                raise
            time.sleep(0.1)


def write_json(path: Path, data: Any) -> None:
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StoreError(f"記録を読めません: {path}: {exc}") from exc


@dataclass(frozen=True)
class Site:
    name: str
    data: Path = DATA

    @property
    def home(self) -> Path:
        return self.data / self.name

    @property
    def map_file(self) -> Path:
        return self.home / "map.html"

    def run_dir(self, run_id: str) -> Path:
        return self.home / "runs" / run_id

    def record(self) -> dict:
        path = self.home / "site.json"
        return read_json(path) if path.is_file() else {"name": self.name, "pages": {}}

    def update(self, **values: Any) -> None:
        write_json(self.home / "site.json", self.record() | values)

    def new_run(self, start: str, scope: str, settings: dict) -> Run:
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        while self.run_dir(run_id).exists():
            time.sleep(0.2)
            run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        return Run(run_id, start, scope, settings)

    def save(self, run: Run) -> None:
        write_json(self.run_dir(run.id) / "run.json", dataclasses.asdict(run))

    def latest(self) -> Run | None:
        files = sorted((self.home / "runs").glob("*/run.json"))
        return self.load_run(files[-1].parent.name) if files else None

    def load_run(self, run_id: str) -> Run:
        path = self.run_dir(run_id) / "run.json"
        try:
            return Run(**read_json(path))
        except TypeError as exc:
            raise StoreError(f"記録の形式が違います: {path}: {exc}") from exc

    def merge(self, run: Run) -> None:
        """実行の結果を、サイトの記録に足す。"""
        pages = self.record()["pages"]
        for url, page in run.pages.items():
            if page["state"] != "ok":
                continue
            old = pages.get(url, {"first_run": run.id})
            pages[url] = old | {
                "title": page["title"],
                "fingerprint": page["fingerprint"],
                "last_run": run.id,
                "page_id": page["id"],
            }
        self.update(start=run.start, scope=run.scope, last_run=run.id, pages=pages)

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """同じサイトの二重起動を止める。プロセスが落ちれば OS が外す。"""
        self.home.mkdir(parents=True, exist_ok=True)
        with (self.home / "lock").open("a+") as file:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise StoreError(f"ほかのプロセスがこのサイトを使用中です: {self.name}") from exc
            yield

    def delete(self) -> None:
        with self.lock():
            pass  # 使用中なら、ここで止まる
        shutil.rmtree(self.home)


def sites(data: Path = DATA) -> list[Site]:
    if not data.is_dir():
        return []
    return [Site(p.name, data) for p in sorted(data.iterdir()) if (p / "site.json").is_file()]
