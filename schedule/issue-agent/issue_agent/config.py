"""TOML 設定と環境変数による一時上書き。"""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path
from typing import Self

from ai_schedule.runner import CommandArgument, resolve_argv
from claude_docker.config import AgentLimits, Catalog, StrictModel
from pydantic import Field, model_validator

ISSUE_AGENT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ISSUE_AGENT_ROOT / "config.toml"

ENV_OVERRIDES = {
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
CSV_FIELDS = {"tracked_tool_labels", "supported_tool_labels", "allowed_logins"}


class MonitorLimits(StrictModel):
    worker_timeout_seconds: int = Field(gt=0)
    max_issues_per_cycle: int = Field(gt=0)


class Limits(MonitorLimits, AgentLimits):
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


class MonitorPaths(StrictModel):
    state_db_path: str = Field(min_length=1, pattern=r"\S")
    log_dir: str = Field(min_length=1, pattern=r"\S")


class Paths(MonitorPaths):
    worktree_root: str = Field(min_length=1, pattern=r"\S")


class Execution(StrictModel):
    command: tuple[CommandArgument, ...]

    def argv(self, repository: str, issue_number: int) -> list[str]:
        return resolve_argv(
            self.command, {"repository": repository, "issue_number": str(issue_number)}
        )

    @model_validator(mode="after")
    def validate_command(self):
        self.argv("owner/repo", 1)
        return self


class _BaseConfig(StrictModel):
    limits: MonitorLimits
    github: Github
    paths: MonitorPaths

    def __getattr__(self, name):
        for section in ("github", "limits", "paths"):
            obj = self.__dict__.get(section)
            if obj is not None and name in type(obj).model_fields:
                value = getattr(obj, name)
                return None if name == "allowed_logins" and not value else value
        return super().__getattr__(name)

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
            unknown = data.keys() - {"models", "limits", "github", "paths", "execution"}
            if unknown:
                raise ValueError(f"unknown configuration sections: {', '.join(sorted(unknown))}")
            for section in ("limits", "github", "paths"):
                if not isinstance(data.get(section), dict):
                    raise ValueError(f"[{section}] table is required")
            cls._prepare(data)
            for key, value in data["limits"].items():
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"limits.{key}: 数値が必要です")
            for env, (section, key) in ENV_OVERRIDES.items():
                if key not in cls.model_fields[section].annotation.model_fields:
                    continue
                value = os.environ.get(env, "").strip()
                if value:
                    if key in CSV_FIELDS:
                        value = [item.strip() for item in value.split(",") if item.strip()]
                    data[section][key] = value
            return cls.model_validate(data)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{path}: invalid configuration: {exc}") from exc


class MonitorConfig(_BaseConfig):
    execution: Execution | None = None

    @staticmethod
    def _prepare(data: dict) -> None:
        data.pop("models", None)
        for section, worker, monitor in (
            ("limits", Limits, MonitorLimits),
            ("paths", Paths, MonitorPaths),
        ):
            for key in worker.model_fields.keys() - monitor.model_fields.keys():
                data[section].pop(key, None)

    def resolve_command(self, issue_number: int) -> list[str]:
        if self.execution is None:
            return [sys.executable, "-m", "issue_agent.worker", "--issue-number", str(issue_number)]
        return self.execution.argv(f"{self.owner}/{self.repo}", issue_number)


class Config(_BaseConfig, Catalog):
    """既定 worker の設定。"""

    limits: Limits
    paths: Paths

    @staticmethod
    def _prepare(data: dict) -> None:
        data.pop("execution", None)
        if not isinstance(data.get("models"), dict) or "default" not in data["models"]:
            raise ValueError("models.default is required")
        data["default_model"] = data["models"].pop("default")
