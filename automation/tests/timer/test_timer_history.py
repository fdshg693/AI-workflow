from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from automation.triggers.timer.history import HISTORY_ERRORS, History

STARTED = datetime(2026, 12, 27, 5, 0, tzinfo=timezone.utc)


@pytest.fixture
def history(tmp_path: Path) -> History:
    # SQLite の URI で特別な意味を持つ記号を入れる。? は Windows のファイル名に使えない。
    name = "履歴 #1" if os.name == "nt" else "履歴 #1?"
    return History(tmp_path / name, keep_runs=3)


def record(history: History, name="job", outcome="success", exit_code=0, source="manual"):
    run = history.start(name, source, STARTED)
    history.log_path(run).write_text(outcome)
    history.finish(run, outcome, exit_code, has_log=True)
    return run


def logs(history: History) -> set[str]:
    return {path.name for path in history.directory.glob("*.log")}


def test_reading_missing_history_creates_nothing(history: History) -> None:
    assert history.runs(limit=20) == []
    assert history.summaries() == {}
    assert not history.directory.exists()


def test_start_is_visible_before_finish_updates_the_same_row(history: History) -> None:
    run = history.start("job", "scheduler", STARTED)
    assert history.runs(limit=20) == [run]
    assert run.finished_at is None and run.outcome is None
    assert run.log_file == "000001-20261227T050000Z.log"

    history.finish(run, "failed", 7, has_log=False)
    [finished] = history.runs(limit=20)
    assert finished.id == run.id
    assert (finished.source, finished.started_at) == ("scheduler", STARTED)
    assert (finished.outcome, finished.exit_code, finished.log_file) == ("failed", 7, None)
    assert datetime.now(timezone.utc) - finished.finished_at < timedelta(minutes=1)


def test_runs_are_newest_first_with_filter_and_limit(history: History) -> None:
    for name in ("a", "b", "a"):
        record(history, name)
    assert [(run.id, run.job_name) for run in history.runs(limit=2)] == [(3, "a"), (2, "b")]
    assert [run.id for run in history.runs("a", limit=20)] == [3, 1]


def test_old_runs_and_logs_are_removed_per_job_but_last_success_remains(history: History) -> None:
    other = record(history, "other")
    record(history, source="scheduler")
    success_at = history.summaries()["job"].last_success_at
    kept = [record(history, outcome="failed", exit_code=1) for _ in range(5)][-3:]

    assert [run.id for run in history.runs("job", limit=20)] == [run.id for run in reversed(kept)]
    assert logs(history) == {run.log_file for run in (other, *kept)}
    summary = history.summaries()["job"]
    assert summary.last_run.outcome == "failed"
    assert summary.last_success_at == success_at is not None
    assert summary.last_success_source == "scheduler"


def test_run_removed_while_running_leaves_no_log(tmp_path: Path) -> None:
    history = History(tmp_path / "history", keep_runs=1)
    slow = history.start("job", "manual", STARTED)
    newer = record(history, outcome="failed")
    history.log_path(slow).write_text("slow")
    history.finish(slow, "success", 0, has_log=True)
    assert [run.id for run in history.runs(limit=20)] == [newer.id]
    assert logs(history) == {newer.log_file}
    assert history.summaries()["job"].last_success_at is not None


def test_undeletable_log_keeps_its_row_for_the_next_run(history: History) -> None:
    first = history.start("job", "manual", STARTED)
    history.log_path(first).mkdir()  # unlink が失敗する
    for _ in range(3):
        record(history)
    assert first.id in [run.id for run in history.runs(limit=20)]
    history.log_path(first).rmdir()
    record(history)
    assert first.id not in [run.id for run in history.runs(limit=20)]


def test_gitignore_is_written_only_into_a_new_directory(tmp_path: Path) -> None:
    created = History(tmp_path / "new", 3)
    record(created)
    assert (created.directory / ".gitignore").read_text() == "*\n"

    existing = History(tmp_path, 3)
    record(existing)
    assert not (tmp_path / ".gitignore").exists()


def test_broken_database_raises_history_errors(history: History) -> None:
    history.directory.mkdir()
    history.db_path.write_bytes(b"not a database" * 100)
    for operation in (
        history.summaries,
        lambda: history.runs(limit=1),
        lambda: history.start("job", "manual", STARTED),
    ):
        with pytest.raises(HISTORY_ERRORS) as caught:
            operation()
        assert isinstance(caught.value, sqlite3.Error)
