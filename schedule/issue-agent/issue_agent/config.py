"""TOML 設定と環境変数による一時上書き。"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

ISSUE_AGENT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ISSUE_AGENT_ROOT / "config.toml"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Model(StrictModel):
    id: str = Field(min_length=1, pattern=r"\S")


class Limits(StrictModel):
    max_turns: int = Field(gt=0)
    agent_timeout_seconds: int = Field(gt=0)
    worker_timeout_seconds: int = Field(gt=0)
    max_issues_per_cycle: int = Field(gt=0)
    max_budget_usd: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_timeouts(self):
        if self.agent_timeout_seconds >= self.worker_timeout_seconds:
            raise ValueError("agent_timeout_seconds must be less than worker_timeout_seconds")
        return self


class Github(StrictModel):
    owner: str = Field(min_length=1, pattern=r"\S")
    repo: str = Field(min_length=1, pattern=r"\S")
    tracked_tool_labels: tuple[str, ...] = Field(min_length=1)
    supported_tool_labels: frozenset[str] = Field(min_length=1)
    allowed_logins: frozenset[str]


class Paths(StrictModel):
    state_db_path: str = Field(min_length=1, pattern=r"\S")
    log_dir: str = Field(min_length=1, pattern=r"\S")
    worktree_root: str = Field(min_length=1, pattern=r"\S")


class Config(StrictModel):
    models: dict[str, Model]
    default_model: str
    limits: Limits
    github: Github
    paths: Paths

    @model_validator(mode="after")
    def validate_models(self):
        if self.default_model not in self.models:
            raise ValueError("models.default references an unknown alias")
        if any(not alias.strip() for alias in self.models):
            raise ValueError("model aliases must not be empty")
        ids = [model.id for model in self.models.values()]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate model IDs")
        return self

    def __getattr__(self, name):
        for section in ("github", "limits", "paths"):
            obj = self.__dict__.get(section)
            if obj is not None and name in type(obj).model_fields:
                value = getattr(obj, name)
                return None if name == "allowed_logins" and not value else value
        return super().__getattr__(name)

    @classmethod
    def from_env(cls, path: Path | None = None) -> Config:
        path = Path(path or CONFIG_FILE).resolve()
        if not path.is_file():
            raise ValueError(f"{path}: 設定がありません。cp config.example.toml config.toml を実行してください")
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
            if set(data) != {"models", "limits", "github", "paths"}:
                raise ValueError("config must contain only models, limits, github, paths")
            for key, value in data.get("limits", {}).items():
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"limits.{key}: 数値が必要です")
            raw_models = data.pop("models")
            default = raw_models.pop("default")
            overrides = {
                "ISSUE_AGENT_OWNER": ("github", "owner"),
                "ISSUE_AGENT_REPO": ("github", "repo"),
                "ISSUE_AGENT_TOOL_LABELS": ("github", "tracked_tool_labels"),
                "ISSUE_AGENT_SUPPORTED_TOOL_LABELS": ("github", "supported_tool_labels"),
                "ISSUE_AGENT_ALLOWED_LOGINS": ("github", "allowed_logins"),
                "ISSUE_AGENT_MAX_TURNS": ("limits", "max_turns"),
                "ISSUE_AGENT_AGENT_TIMEOUT_SECONDS": ("limits", "agent_timeout_seconds"),
                "ISSUE_AGENT_WORKER_TIMEOUT_SECONDS": ("limits", "worker_timeout_seconds"),
                "ISSUE_AGENT_MAX_ISSUES_PER_CYCLE": ("limits", "max_issues_per_cycle"),
                "ISSUE_AGENT_MAX_BUDGET_USD": ("limits", "max_budget_usd"),
                "ISSUE_AGENT_STATE_DB_PATH": ("paths", "state_db_path"),
                "ISSUE_AGENT_LOG_DIR": ("paths", "log_dir"),
                "ISSUE_AGENT_WORKTREE_ROOT": ("paths", "worktree_root"),
            }
            lists = {"tracked_tool_labels", "supported_tool_labels", "allowed_logins"}
            for env, (section, key) in overrides.items():
                value = os.environ.get(env, "").strip()
                if value:
                    data[section][key] = [x.strip() for x in value.split(",") if x.strip()] if key in lists else value
            return cls(models=raw_models, default_model=default, **data)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{path}: invalid configuration: {exc}") from exc
