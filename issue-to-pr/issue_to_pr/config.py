"""issue-to-pr の TOML 設定と環境変数による一時上書き。

対象リポジトリは起動引数（`--repository`）で受け取るため、設定に含めない。
ISSUE の検知・認可・試行記録は `workflow/automation` の github_issue トリガーが行う。
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Self

from claude_docker.config import AgentLimits, Catalog, StrictModel
from pydantic import Field, model_validator

ISSUE_TO_PR_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ISSUE_TO_PR_ROOT / "config.toml"

SECTIONS = ("limits", "paths")

ENV_OVERRIDES = {
    "ISSUE_TO_PR_MAX_TURNS": ("limits", "max_turns"),
    "ISSUE_TO_PR_AGENT_TIMEOUT_SECONDS": ("limits", "agent_timeout_seconds"),
    "ISSUE_TO_PR_TOTAL_TIMEOUT_SECONDS": ("limits", "total_timeout_seconds"),
    "ISSUE_TO_PR_MAX_BUDGET_USD": ("limits", "max_budget_usd"),
    "ISSUE_TO_PR_WORKTREE_ROOT": ("paths", "worktree_root"),
}


class Limits(AgentLimits):
    total_timeout_seconds: int = Field(gt=0)

    @model_validator(mode="after")
    def check_timeouts(self):
        if self.agent_timeout_seconds >= self.total_timeout_seconds:
            raise ValueError("agent_timeout_seconds must be less than total_timeout_seconds")
        return self


class Paths(StrictModel):
    worktree_root: str = Field(min_length=1, pattern=r"\S")


class Config(Catalog):
    """モデルのカタログ、実行上限、worktree の置き場。"""

    limits: Limits
    paths: Paths

    @classmethod
    def from_env(cls, path: Path | None = None) -> Self:
        path = Path(path or CONFIG_FILE).resolve()
        if not path.is_file():
            raise ValueError(
                f"{path}: 設定がありません。cp config.example.toml config.toml を実行してください"
            )
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
            unknown = data.keys() - {"models", *SECTIONS}
            if unknown:
                raise ValueError(f"unknown configuration sections: {', '.join(sorted(unknown))}")
            for section in SECTIONS:
                if not isinstance(data.get(section), dict):
                    raise ValueError(f"[{section}] table is required")
            cls._prepare(data)
            for key, value in data["limits"].items():
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"limits.{key}: 数値が必要です")
            for env, (section, key) in ENV_OVERRIDES.items():
                value = os.environ.get(env, "").strip()
                if value:
                    data[section][key] = value
            return cls.model_validate(data)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{path}: invalid configuration: {exc}") from exc

    @staticmethod
    def _prepare(data: dict) -> None:
        if not isinstance(data.get("models"), dict) or "default" not in data["models"]:
            raise ValueError("models.default is required")
        data["default_model"] = data["models"].pop("default")
