"""``timer run`` の起動ごとの記録を SQLite に、出力をログファイルに残す。

開始を先に書き、終わったら同じ行を更新する。途中で強制終了された回は、終了の無い行として残る。
ジョブの最後の成功と最後に知らせた状態は、回の記録とは別の表に持つので、古い回を消しても失われない。

書き込みも読み出しも、失敗は ``HISTORY_ERRORS`` のまま呼び出し側へ返す。
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

Source = Literal["scheduler", "manual"]
Outcome = Literal["success", "failed", "timeout", "launch_error", "stopped"]
Event = Literal["failure", "recovery"]

HISTORY_ERRORS = (OSError, sqlite3.Error)
DB_NAME = "history.db"

# jobs.notified_state は on_change で最後に知らせた Event。まだ知らせていなければ NULL。
_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_name TEXT NOT NULL,
        source TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        outcome TEXT,
        exit_code INTEGER,
        log_file TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS runs_by_job ON runs (job_name, id)",
    """
    CREATE TABLE IF NOT EXISTS jobs (
        job_name TEXT PRIMARY KEY,
        last_success_at TEXT,
        last_success_source TEXT,
        notified_state TEXT
    )
    """,
)


@dataclass(frozen=True)
class Run:
    """1 回分の記録。``finished_at`` が ``None`` なら実行中か、記録の前に中断した回。"""

    id: int
    job_name: str
    source: Source
    started_at: datetime
    finished_at: datetime | None
    outcome: Outcome | None
    exit_code: int | None
    log_file: str | None
    """``history_dir`` からの相対のファイル名。"""


@dataclass(frozen=True)
class JobSummary:
    last_run: Run
    last_success_at: datetime | None
    last_success_source: Source | None


class History:
    """1 つの ``history_dir`` の記録。ジョブの実行中に DB を開いたままにしないよう、操作ごとに接続する。"""

    def __init__(self, directory: Path, keep_runs: int) -> None:
        self.directory = directory
        self.keep_runs = keep_runs
        self.db_path = directory / DB_NAME

    def start(self, job_name: str, source: Source, started_at: datetime) -> Run:
        """開始を記録し、``keep_runs`` を超えた古い回をログごと消す。"""
        self._create_directory()
        with self._write() as conn:
            run_id = conn.execute(
                "INSERT INTO runs (job_name, source, started_at) VALUES (?, ?, ?)",
                (job_name, source, started_at.isoformat()),
            ).lastrowid
            # ログの保存後、終了の記録前に止まってもログを消せるように、名前を先に書く。
            log_file = f"{run_id:06d}-{started_at.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}.log"
            conn.execute("UPDATE runs SET log_file = ? WHERE id = ?", (log_file, run_id))
            self._prune(conn, job_name)
        return Run(run_id, job_name, source, started_at, None, None, None, log_file)

    def finish(self, run: Run, outcome: Outcome, exit_code: int, *, has_log: bool) -> None:
        """終了を記録する。成功なら、ジョブの最後の成功も更新する。"""
        finished_at = datetime.now(timezone.utc).isoformat()
        with self._write() as conn:
            updated = conn.execute(
                "UPDATE runs SET finished_at = ?, outcome = ?, exit_code = ?, log_file = ? "
                "WHERE id = ?",
                (finished_at, outcome, exit_code, run.log_file if has_log else None, run.id),
            ).rowcount
            if outcome == "success":
                conn.execute(
                    "INSERT INTO jobs (job_name, last_success_at, last_success_source) "
                    "VALUES (?, ?, ?) ON CONFLICT (job_name) DO UPDATE SET "
                    "last_success_at = excluded.last_success_at, "
                    "last_success_source = excluded.last_success_source",
                    (run.job_name, finished_at, run.source),
                )
        if not updated and has_log:
            # 実行中に後の回が始まり、この回の行が古い回として消されていた。
            self.log_path(run).unlink(missing_ok=True)

    def notified_state(self, job_name: str) -> Event | None:
        """``on_change`` で最後に知らせた状態。まだ知らせていなければ ``None``。"""
        with self._read() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT notified_state FROM jobs WHERE job_name = ?", (job_name,)
            ).fetchone()
            return None if row is None else row["notified_state"]

    def set_notified_state(self, job_name: str, event: Event) -> None:
        with self._write() as conn:
            conn.execute(
                "INSERT INTO jobs (job_name, notified_state) VALUES (?, ?) "
                "ON CONFLICT (job_name) DO UPDATE SET notified_state = excluded.notified_state",
                (job_name, event),
            )

    def log_path(self, run: Run) -> Path:
        return self.directory / run.log_file

    def runs(self, job_name: str | None = None, *, limit: int) -> list[Run]:
        """新しい順の記録。履歴がまだ無ければ空。"""
        with self._read() as conn:
            if conn is None:
                return []
            where, params = ("", ()) if job_name is None else ("WHERE job_name = ?", (job_name,))
            rows = conn.execute(
                f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ?", (*params, limit)
            )
            return [_run(row) for row in rows]

    def summaries(self) -> dict[str, JobSummary]:
        """ジョブごとの最後の回と最後の成功。履歴がまだ無ければ空。"""
        with self._read() as conn:
            if conn is None:
                return {}
            rows = conn.execute(
                "SELECT runs.*, last_success_at, last_success_source "
                "FROM runs LEFT JOIN jobs USING (job_name) "
                "WHERE id IN (SELECT MAX(id) FROM runs GROUP BY job_name)"
            )
            return {
                row["job_name"]: JobSummary(
                    _run(row), _time(row["last_success_at"]), row["last_success_source"]
                )
                for row in rows
            }

    def _create_directory(self) -> None:
        try:
            self.directory.mkdir(parents=True)
        except FileExistsError:
            # 既にあるフォルダは利用者のものかもしれないので、.gitignore を足さない。
            return
        (self.directory / ".gitignore").write_text("*\n", encoding="utf-8")

    def _prune(self, conn: sqlite3.Connection, job_name: str) -> None:
        old = conn.execute(
            "SELECT id, log_file FROM runs WHERE job_name = ? ORDER BY id DESC LIMIT -1 OFFSET ?",
            (job_name, self.keep_runs),
        ).fetchall()
        for row in old:
            if row["log_file"] is not None:
                try:
                    (self.directory / row["log_file"]).unlink(missing_ok=True)
                except OSError:
                    continue  # 行を残し、次の回でもう一度消す。
            conn.execute("DELETE FROM runs WHERE id = ?", (row["id"],))

    @contextlib.contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with contextlib.closing(sqlite3.connect(self.db_path, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            # 例外で抜けたときは、接続を閉じると取り消される。
            for statement in _SCHEMA:
                conn.execute(statement)
            yield conn
            conn.execute("COMMIT")

    @contextlib.contextmanager
    def _read(self) -> Iterator[sqlite3.Connection | None]:
        if not self.db_path.exists():
            yield None
            return
        uri = self.db_path.absolute().as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn


def _time(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _run(row: sqlite3.Row) -> Run:
    return Run(
        id=row["id"],
        job_name=row["job_name"],
        source=row["source"],
        started_at=datetime.fromisoformat(row["started_at"]),
        finished_at=_time(row["finished_at"]),
        outcome=row["outcome"],
        exit_code=row["exit_code"],
        log_file=row["log_file"],
    )
