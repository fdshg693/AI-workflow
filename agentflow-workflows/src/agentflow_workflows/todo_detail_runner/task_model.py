"""タスクの model の検証。todo.json の読み込み時と RESULT の適用時に使う。"""

from __future__ import annotations

from typing import Any

from agentflow.common.config import ModelCatalog


def normalize_model(
    value: Any, fallback: str | None, catalog: ModelCatalog
) -> tuple[str | None, str | None]:
    """catalog は Config.allowed_catalog(workflow) を渡す。戻り値は (エイリアス, エラー文)。
    値が空なら fallback を返す（fallback が None なら (None, None) で、「model を持たない」を表す）。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return fallback, None
    if not isinstance(value, str):
        return None, f"model は文字列である必要があります: {value!r}"
    alias = value.strip()
    if not catalog.is_allowed(alias):
        return (
            None,
            f"不明な model: {alias!r}（許可: {catalog.allowed_text()}）。実 ID はカタログの id に書いてください",
        )
    return alias, None


def resolve_task_model(
    task: dict | None, fallback: str | None, catalog: ModelCatalog
) -> tuple[str | None, str | None]:
    return normalize_model(task.get("model") if task else None, fallback, catalog)


def invalid_tasks_model_error(tasks: list, catalog: ModelCatalog) -> str | None:
    for task in tasks:
        if isinstance(task, dict):
            _, err = normalize_model(task.get("model"), catalog.default_id, catalog)
            if err:
                return f"id={task.get('id')} {err}"
    return None
