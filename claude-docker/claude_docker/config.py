"""Shared model catalog and execution limits for CLI and workflow callers."""

import os
import tomllib
from collections.abc import Sequence
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .paths import Places

ROOT = Path(__file__).resolve().parent.parent
PLACES = Places("claude-docker", ROOT, "CLAUDE_DOCKER_CONFIG")
IMAGE = "claude-docker:local"
CLEANUP_MARGIN = 20


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Model(StrictModel):
    id: str = Field(min_length=1, pattern=r"\S")


class Catalog(StrictModel):
    models: dict[str, Model]
    default_model: str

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


class AgentLimits(StrictModel):
    max_turns: int = Field(gt=0)
    agent_timeout_seconds: int = Field(gt=0)
    max_budget_usd: float = Field(gt=0, allow_inf_nan=False)


class Config(Catalog):
    limits: AgentLimits

    @classmethod
    def load(cls, path: Path) -> "Config":
        path = path.resolve()
        try:
            with path.open("rb") as file:
                data = tomllib.load(file)
            data["default_model"] = data["models"].pop("default")
            return cls.model_validate(data)
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            raise ValueError(f"{path}: invalid configuration: {exc}") from exc


def api_key(env_files: Sequence[Path] = ()) -> str:
    """環境変数 → 呼び出し側の ``.env`` → claude-docker の ``.env`` の順に探す。空の値は無いものとする。"""
    if key := os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return key
    files = [*env_files, *PLACES.env_candidates()]
    for path in files:
        value = dotenv_values(path, interpolate=False).get("ANTHROPIC_API_KEY")
        if key := (value or "").strip():
            return key
    listed = "\n".join(f"  {path}" for path in files)
    raise ValueError(f"Set ANTHROPIC_API_KEY in the environment or one of:\n{listed}")
