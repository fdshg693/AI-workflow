"""タスクの model の検証のテスト。"""

from agentflow.common.config import ModelCatalog, ModelInfo
from agentflow_workflows.todo_detail_runner.task_model import (
    invalid_tasks_model_error,
    normalize_model,
    resolve_task_model,
)

CATALOG = ModelCatalog(
    (ModelInfo("sonnet", "claude", "s", "n"), ModelInfo("luna", "codex", "l", "n")), "sonnet"
)


def test_normalize_model():
    assert normalize_model(" luna ", "sonnet", CATALOG) == ("luna", None)
    assert normalize_model(None, "sonnet", CATALOG) == ("sonnet", None)
    assert normalize_model(" ", None, CATALOG) == (None, None)


def test_resolve_task_model():
    assert resolve_task_model({"model": "luna"}, "sonnet", CATALOG) == ("luna", None)
    assert resolve_task_model(None, "sonnet", CATALOG) == ("sonnet", None)


def test_invalid_tasks_model_error_names_the_task():
    assert "id=2" in invalid_tasks_model_error([{"id": 1}, {"id": 2, "model": "bad"}], CATALOG)
    assert invalid_tasks_model_error([{"id": 1, "model": "luna"}], CATALOG) is None
