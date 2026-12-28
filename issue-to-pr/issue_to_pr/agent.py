"""`model:` ラベルの解決と、claude-docker の単体実行入口の呼び出し。

どのラベルで起動するかはトリガーの routes が決める。ここでは起動後の実行内容だけを扱う。
"""

from __future__ import annotations

import logging
from pathlib import Path

from claude_docker.runner import Result, run

from .config import PLACES, Config
from .prompts import ISSUE_PROMPT

logger = logging.getLogger(__name__)

MODEL_LABEL_PREFIX = "model:"


class ModelLabelError(RuntimeError):
    """ISSUE の `model:` ラベルを解決できない。"""


def resolve_model_label(labels: list[str], config: Config) -> str:
    """ISSUE のラベル一覧から `model:` ラベルを解決する。無指定なら既定のエイリアス。"""
    model_labels = [label for label in labels if label.startswith(MODEL_LABEL_PREFIX)]
    if not model_labels:
        return config.default_model
    if len(model_labels) > 1:
        raise ModelLabelError(f"model:ラベルが複数見つかりました: {model_labels}")
    alias = model_labels[0].removeprefix(MODEL_LABEL_PREFIX)
    if alias not in config.models:
        raise ModelLabelError(f"未対応のmodel:エイリアスです: {alias}")
    return alias


def run_agent(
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
        env_files=PLACES.env_candidates(),
    )
    if result.log:
        logger.info("%s", result.log.rstrip())
    return result
