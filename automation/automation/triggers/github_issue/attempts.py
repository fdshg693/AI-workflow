"""ISSUE ごとの試行記録を SQLite で保持し、1 ISSUE = 1 回までの自動試行に制限する。

poll は起動前に ``record_attempt_start`` を呼ぶ。既に記録済み（試行済み）なら ``False`` が返るため、
その ISSUE は起動しない。記録を先に書き、コマンド終了後に ``record_attempt_result`` で結果を上書きする
2 段階更新にしているのは、起動後・結果の記録前に監視プロセスが止まった場合の二重起動を防ぐため。

「1 回まで」は成功・失敗を問わず、一度試行を開始した ISSUE は二度と自動処理しないという決定に基づく。
記録の確認と再試行の許可は ``automation issue attempts`` で行う。

試行記録はリポジトリごとに別の DB に置く。キーは ISSUE 番号だけなので、複数リポジトリを 1 DB に混ぜると衝突する。
"""

from __future__ import annotations

import contextlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_attempts(db_path: Path) -> list[dict]:
    """全件の試行記録を新しい順に返す。DB が無ければ空。

    ``AttemptStore`` と違って読むだけで開き、フォルダ・DB・表を作らない。
    """
    if not db_path.exists():
        return []
    uri = db_path.absolute().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT issue_number, started_at, finished_at, success, detail, log_file "
            "FROM attempts ORDER BY started_at DESC, issue_number DESC"
        )
        return [dict(row) for row in rows]


class AttemptStore:
    """ISSUE 番号ごとの試行記録を保持する SQLite ストア。"""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS attempts (
                issue_number INTEGER PRIMARY KEY,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                success INTEGER,
                detail TEXT,
                log_file TEXT
            )
            """
        )
        self._conn.commit()

    def record_attempt_start(self, issue_number: int) -> bool:
        """試行開始を記録する。未試行だった場合は True、既に試行済みなら False。"""
        cursor = self._conn.execute(
            "INSERT OR IGNORE INTO attempts (issue_number, started_at) VALUES (?, ?)",
            (issue_number, _now_iso()),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def record_attempt_result(
        self, issue_number: int, success: bool, detail: str, log_file: str | None = None
    ) -> None:
        self._conn.execute(
            "UPDATE attempts SET finished_at = ?, success = ?, detail = ?, log_file = ? WHERE issue_number = ?",
            (_now_iso(), 1 if success else 0, detail, log_file, issue_number),
        )
        self._conn.commit()

    def reset(self, issue_number: int) -> bool:
        """指定 ISSUE の試行記録を削除し、次回の周期で再試行可能にする。削除した場合 True。"""
        cursor = self._conn.execute("DELETE FROM attempts WHERE issue_number = ?", (issue_number,))
        self._conn.commit()
        return cursor.rowcount > 0

    def get_attempt(self, issue_number: int) -> dict | None:
        """指定 ISSUE の試行記録を 1 件取得する。見つからなければ None。"""
        cursor = self._conn.execute(
            "SELECT issue_number, started_at, finished_at, success, detail, log_file "
            "FROM attempts WHERE issue_number = ?",
            (issue_number,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        columns = [column[0] for column in cursor.description]
        return dict(zip(columns, row, strict=False))
