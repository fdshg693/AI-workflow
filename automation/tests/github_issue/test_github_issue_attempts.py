from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from automation.triggers.github_issue.attempts import AttemptStore, read_attempts


def make_store(tmp_path: Path) -> AttemptStore:
    return AttemptStore(tmp_path / "state.db")


def test_record_attempt_start_first_time_returns_true(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    assert store.record_attempt_start(1) is True


def test_record_attempt_start_second_time_returns_false(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.record_attempt_start(1)
    assert store.record_attempt_start(1) is False


def test_record_attempt_result_updates_fields(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.record_attempt_start(1)
    store.record_attempt_result(1, success=True, detail="ok", log_file="issues/1.log")

    attempt = store.get_attempt(1)
    assert attempt["success"] == 1
    assert attempt["detail"] == "ok"
    assert attempt["log_file"] == "issues/1.log"
    assert attempt["finished_at"] is not None


def test_get_attempt_missing_returns_none(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    assert store.get_attempt(999) is None


def test_reset_removes_record_and_allows_retry(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    store.record_attempt_start(1)

    assert store.reset(1) is True
    assert store.get_attempt(1) is None
    assert store.record_attempt_start(1) is True


def test_reset_missing_record_returns_false(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    assert store.reset(999) is False


def test_existing_database_from_issue_agent_keeps_working(tmp_path: Path) -> None:
    """旧 issue-agent が作った state.db（同じ DDL）をそのまま開き、試行済みの判定を引き継ぐ。"""
    db_path = tmp_path / "state.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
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
    conn.execute(
        "INSERT INTO attempts (issue_number, started_at, finished_at, success, detail, log_file) "
        "VALUES (7, '2026-01-01T00:00:00+00:00', '2026-01-01T00:01:00+00:00', 0, "
        "'command exited with code 1', 'logs/issue-7.log')"
    )
    conn.commit()
    conn.close()

    store = AttemptStore(db_path)
    assert store.record_attempt_start(7) is False
    assert store.get_attempt(7)["detail"] == "command exited with code 1"


def test_read_attempts_without_database_creates_nothing(tmp_path: Path) -> None:
    assert read_attempts(tmp_path / "data" / "state.db") == []
    assert not (tmp_path / "data").exists()


def test_read_attempts_returns_all_records_newest_first(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    # 番号の順ではなく開始時刻の順になることを確かめるため、後から始めた方の番号を小さくする。
    store.record_attempt_start(9)
    store.record_attempt_result(9, success=True, detail="ok")
    store.record_attempt_start(3)

    attempts = read_attempts(tmp_path / "state.db")

    assert [attempt["issue_number"] for attempt in attempts] == [3, 9]
    assert attempts[0] == store.get_attempt(3)
    assert attempts[1] == store.get_attempt(9)


def test_read_attempts_does_not_create_the_table(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    db_path.touch()

    with pytest.raises(sqlite3.OperationalError):
        read_attempts(db_path)

    assert db_path.read_bytes() == b""
