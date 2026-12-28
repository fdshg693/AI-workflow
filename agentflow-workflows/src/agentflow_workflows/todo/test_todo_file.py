"""todo.json の読み込みと完了判定のテスト。"""

import json
from pathlib import Path

import pytest

from agentflow_workflows.todo.todo_file import (
    TODO_FILE,
    count_done,
    is_all_done,
    load_todo_state,
    newly_done_titles,
    newly_done_titles_between,
    remaining_message,
    resume_note,
)


def test_missing_todo(tmp_path: Path) -> None:
    state = load_todo_state(tmp_path)

    assert state is None
    assert count_done(state) == 0
    assert not is_all_done(state)


def test_invalid_json(tmp_path: Path) -> None:
    (tmp_path / TODO_FILE).write_text("{", encoding="utf-8")

    state = load_todo_state(tmp_path)

    assert state is not None
    assert state["tasks"] == []
    assert state["parse_error"]
    assert count_done(state) == 0
    assert not is_all_done(state)


@pytest.mark.parametrize("data", [{}, {"tasks": {}}, []])
def test_missing_tasks_list(tmp_path: Path, data: dict | list) -> None:
    (tmp_path / TODO_FILE).write_text(json.dumps(data), encoding="utf-8")

    assert load_todo_state(tmp_path) == {
        "tasks": [],
        "parse_error": "todo.json に tasks リストがありません",
    }


@pytest.mark.parametrize(
    ("tasks", "done", "all_done"),
    [
        ([], 0, False),
        ([{"status": "done"}, {"status": "pending"}], 1, False),
        ([{"status": "done"}, "done"], 1, False),
        ([{"status": "done"}, {"status": "done"}], 2, True),
    ],
)
def test_task_progress(tmp_path: Path, tasks: list, done: int, all_done: bool) -> None:
    (tmp_path / TODO_FILE).write_text(json.dumps({"tasks": tasks}), encoding="utf-8")

    state = load_todo_state(tmp_path)

    assert state == {"tasks": tasks, "parse_error": None}
    assert count_done(state) == done
    assert is_all_done(state) is all_done


def _state(*tasks):
    return {
        "tasks": [dict(zip(("id", "title", "status"), t, strict=True)) for t in tasks],
        "parse_error": None,
    }


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (None, None, []),
        (None, _state((1, "a", "done"), (2, "b", "pending")), ["a"]),
        (_state((1, "a", "done")), _state((1, "a", "done"), (2, "b", "done")), ["b"]),
        (_state((1, "a", "in_progress")), _state((1, "a", "in_progress")), []),
    ],
)
def test_newly_done_titles(before, after, expected) -> None:
    assert newly_done_titles(before, after) == expected


def _write(directory: Path, *statuses: str) -> None:
    directory.mkdir(exist_ok=True)
    tasks = [{"id": i, "title": f"t{i}", "status": s} for i, s in enumerate(statuses, 1)]
    (directory / TODO_FILE).write_text(json.dumps({"tasks": tasks}), encoding="utf-8")


def test_newly_done_titles_between_snapshots(tmp_path: Path) -> None:
    before, after = tmp_path / "before", tmp_path / "after"
    _write(before, "done", "pending", "pending")
    _write(after, "done", "done", "done")

    assert newly_done_titles_between(before, after) == ["t2", "t3"]
    assert newly_done_titles_between(tmp_path / "none", after) == ["t1", "t2", "t3"]


def test_open_tasks_give_resume_note_and_remaining_message(tmp_path: Path) -> None:
    _write(tmp_path, "done", "pending", "in_progress")

    assert resume_note(tmp_path) == "未完了の todo.json から再開"
    message = remaining_message(tmp_path)
    assert message is not None
    assert message.startswith(f"残り 2 / 3 タスク（{tmp_path / TODO_FILE}）。")
    assert "同じ目標・同じ --workdir で起動し直すと続きから始まります" in message


@pytest.mark.parametrize("content", [None, "{", '{"tasks": [{"id": 1, "status": "done"}]}'])
def test_no_open_tasks_give_neither(tmp_path: Path, content: str | None) -> None:
    """todo.json が無い・壊れている・全完了のときは、続きでも残りありでもない。"""
    if content is not None:
        (tmp_path / TODO_FILE).write_text(content, encoding="utf-8")

    assert resume_note(tmp_path) is None
    assert remaining_message(tmp_path) is None
