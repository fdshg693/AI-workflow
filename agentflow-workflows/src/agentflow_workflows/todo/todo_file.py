"""todo.json の読み込みと完了判定、run_loop / RunRecorder に渡す文と名前。"""

from __future__ import annotations

import json
from pathlib import Path

TODO_FILE = "todo.json"


def load_todo_state(workdir: Path) -> dict | None:
    """todo.json を読み込む。未作成なら None、壊れていれば parse_error を返す。"""
    path = workdir / TODO_FILE
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"tasks": [], "parse_error": str(exc)}
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        return {"tasks": [], "parse_error": "todo.json に tasks リストがありません"}
    return {"tasks": tasks, "parse_error": None}


def count_done(state: dict | None) -> int:
    if not state:
        return 0
    return sum(1 for t in state["tasks"] if isinstance(t, dict) and t.get("status") == "done")


def count_open(state: dict | None) -> int:
    """done でないタスクの数（todo.json が無い・壊れていれば 0）。"""
    if not state:
        return 0
    return len(state["tasks"]) - count_done(state)


def is_all_done(state: dict | None) -> bool:
    if not state or state["parse_error"] or not state["tasks"]:
        return False
    return all(isinstance(t, dict) and t.get("status") == "done" for t in state["tasks"])


def newly_done_titles(before: dict | None, after: dict | None) -> list[str]:
    """before では done でなく after で done になったタスクの title（after の並び順）。"""

    def done_ids(state: dict | None) -> set:
        if not state:
            return set()
        return {
            t.get("id") for t in state["tasks"] if isinstance(t, dict) and t.get("status") == "done"
        }

    if not after:
        return []
    already = done_ids(before)
    return [
        str(t.get("title") or t.get("id"))
        for t in after["tasks"]
        if isinstance(t, dict) and t.get("status") == "done" and t.get("id") not in already
    ]


def newly_done_titles_between(before: Path, after: Path) -> list[str]:
    """state の写し before/ と after/ のディレクトリから、新しく done になったタスクの title（LoopHooks の commit_titles）。"""
    return newly_done_titles(load_todo_state(before), load_todo_state(after))


def _has_open_tasks(state: dict | None) -> bool:
    return state is not None and not state["parse_error"] and not is_all_done(state)


def resume_note(workdir: Path) -> str | None:
    """未完了の todo.json があれば、続きから始めることの説明（RunRecorder の resume_note）。無い・全完了・壊れているなら None。"""
    return f"未完了の {TODO_FILE} から再開" if _has_open_tasks(load_todo_state(workdir)) else None


def remaining_message(workdir: Path) -> str | None:
    """上限で止まったときの、残りのタスク数と続きから再開する方法（LoopHooks の remaining_message）。"""
    state = load_todo_state(workdir)
    if state is None or not _has_open_tasks(state):
        return None
    return (
        f"残り {count_open(state)} / {len(state['tasks'])} タスク（{workdir / TODO_FILE}）。"
        f"{TODO_FILE} を残したまま同じ目標・同じ --workdir で起動し直すと続きから始まります"
        "（--max-iterations は残りの分でよい）。"
    )
