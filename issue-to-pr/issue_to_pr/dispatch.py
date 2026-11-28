"""Resolve ISSUE labels and invoke the standalone Claude Docker runner."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from claude_docker.runner import Result, run

from .config import Config
from .prompts import ISSUE_PROMPT

logger = logging.getLogger(__name__)

TOOL_LABEL_PREFIX = "tool:"
MODEL_LABEL_PREFIX = "model:"


class DispatchError(RuntimeError):
    """An ISSUE requested an unsupported tool or model."""


def resolve_tool_label(labels: list[str]) -> str:
    """issueのラベル一覧から`tool:`ラベルを1つ取り出す。0件/複数件はエラー。"""
    tool_labels = [label for label in labels if label.startswith(TOOL_LABEL_PREFIX)]
    if len(tool_labels) != 1:
        raise DispatchError(
            f"tool:ラベルが{len(tool_labels)}件見つかりました（1件である必要があります）: {tool_labels}"
        )
    return tool_labels[0]


def resolve_model_label(labels: list[str], config: Config) -> str:
    """issueのラベル一覧から`model:`ラベルを解決する。無指定ならデフォルトエイリアス。"""
    model_labels = [label for label in labels if label.startswith(MODEL_LABEL_PREFIX)]
    if not model_labels:
        return config.default_model
    if len(model_labels) > 1:
        raise DispatchError(f"model:ラベルが複数見つかりました: {model_labels}")
    alias = model_labels[0].removeprefix(MODEL_LABEL_PREFIX)
    if alias not in config.models:
        raise DispatchError(f"未対応のmodel:エイリアスです: {alias}")
    return alias


def resolve_handler(tool_label: str) -> Callable[..., Result]:
    tool_name = tool_label.removeprefix(TOOL_LABEL_PREFIX)
    handler = _HANDLERS.get(tool_name)
    if handler is None:
        raise DispatchError(f"未対応のtool:ラベルです: {tool_label}")
    return handler


def run_claude_code(
    *,
    issue: dict,
    workdir: Path,
    model: str,
    config: Config,
    deadline: float,
) -> Result:
    prompt = ISSUE_PROMPT.format(
        issue_number=issue["number"],
        issue_title=issue.get("title") or "",
        issue_body=issue.get("body") or "（本文なし）",
    )
    result = run(
        workdir,
        prompt=prompt,
        alias=model,
        model=config.models[model].id,
        limits=config.limits,
        deadline=deadline,
    )
    if result.log:
        logger.info("%s", result.log.rstrip())
    return result


_HANDLERS: dict[str, Callable[..., Result]] = {"claude-code": run_claude_code}
