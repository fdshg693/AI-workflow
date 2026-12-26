"""todo.json の保存・表示と、complete / split / plan の差し替え。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from agentflow.common.config import ModelCatalog
from agentflow_workflows.todo.todo_file import TODO_FILE
from agentflow_workflows.todo.todo_file import load_todo_state as load_todo_state
from .task_model import normalize_model


def normalize_detail(value: Any) -> str:
    """detail を 'false' / 'auto' / 'true' に正規化する。不明値は false。"""
    if value is True or value == "true":
        return "true"
    if value == "auto":
        return "auto"
    return "false"


def detail_for_json(detail: str) -> bool | str:
    if detail == "true":
        return True
    if detail == "auto":
        return "auto"
    return False


def task_id_sort_key(task: dict) -> tuple:
    tid = task.get("id", 10**9)
    try:
        return (0, int(tid))
    except (TypeError, ValueError):
        return (1, str(tid))


def next_open_task(tasks: list) -> dict | None:
    """未完了タスクのうち id が最小のものを返す。"""
    pending = [t for t in tasks if isinstance(t, dict) and t.get("status") != "done"]
    if not pending:
        return None
    return min(pending, key=task_id_sort_key)


def max_task_id(tasks: list) -> int:
    ids: list[int] = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        try:
            ids.append(int(t.get("id")))
        except (TypeError, ValueError):
            continue
    return max(ids) if ids else 0


def outcome_allowed(detail: str, outcome: str) -> bool:
    """detail モードと outcome の組み合わせが契約どおりか。"""
    if detail == "true":
        return outcome == "split"
    if detail == "false":
        return outcome == "completed"
    if detail == "auto":
        return outcome in ("completed", "split")
    return False


def apply_complete(tasks: list, target_id: Any) -> list:
    """当該 id だけ done にする。他は触らない。"""
    updated = []
    for t in tasks:
        if not isinstance(t, dict):
            updated.append(t)
            continue
        item = dict(t)
        if item.get("id") == target_id:
            item["status"] = "done"
        updated.append(item)
    return updated


def _task_from_child(
    child: dict,
    task_id: int,
    fallback_model: str | None,
    catalog: ModelCatalog,
) -> tuple[dict | None, str | None]:
    """fallback_model が None で子も model を省略したら、model キーを付けない（実行時に設定の既定で決まる）。"""
    model, err = normalize_model(child.get("model"), fallback_model, catalog)
    if err:
        return None, err
    task = {
        "id": task_id,
        "title": child["title"],
        "status": "pending",
        "detail": detail_for_json(child["detail"]),
    }
    if model is not None:
        task["model"] = model
    return task, None


def apply_split(
    tasks: list,
    target_id: Any,
    children: list[dict],
    *,
    fallback_model: str | None,
    catalog: ModelCatalog,
) -> tuple[list | None, str | None]:
    """当該 id のアイテムだけを children で置き換える。id はアプリが振る。"""
    idx = next(
        (i for i, t in enumerate(tasks) if isinstance(t, dict) and t.get("id") == target_id),
        None,
    )
    if idx is None:
        return None, f"対象タスク id={target_id} が見つかりません"
    next_id = max_task_id(tasks) + 1
    inserted = []
    for child in children:
        item, err = _task_from_child(child, next_id, fallback_model, catalog)
        if err:
            return None, err
        inserted.append(item)
        next_id += 1
    return tasks[:idx] + inserted + tasks[idx + 1 :], None


def apply_plan(
    children: list[dict],
    *,
    fallback_model: str | None,
    catalog: ModelCatalog,
) -> tuple[list | None, str | None]:
    """初回のタスクリストをアプリが採番して作る。"""
    tasks = []
    for i, child in enumerate(children, start=1):
        item, err = _task_from_child(child, i, fallback_model, catalog)
        if err:
            return None, err
        tasks.append(item)
    return tasks, None


def save_todo(workdir: Path, tasks: list) -> None:
    path = workdir / TODO_FILE
    path.write_text(
        json.dumps({"tasks": tasks}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def format_tasks(state: dict | None) -> str:
    if not state:
        return "  (todo.json なし)"
    if state.get("parse_error"):
        return f"  (parse_error: {state['parse_error']})"
    if not state["tasks"]:
        return "  (tasks 空)"
    lines = []
    for t in state["tasks"]:
        if not isinstance(t, dict):
            lines.append(f"  - (不正な要素: {t!r})")
            continue
        detail = normalize_detail(t.get("detail"))
        model = t.get("model") or "-"
        lines.append(
            f"  - id={t.get('id')} status={t.get('status')} detail={detail}"
            f" model={model} {t.get('title')}"
        )
    return "\n".join(lines)
