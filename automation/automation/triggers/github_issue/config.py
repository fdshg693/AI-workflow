"""ISSUE トリガーの設定 YAML の読み込みとバリデーション。"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...runner import CommandSpec

REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TRIGGER_FIELDS = ("repository", "issue_number", "label")
"""ISSUE トリガーが ``{trigger: …}`` で公開する値。"""


class Route(CommandSpec):
    """ラベルに対応して起動するコマンド。``timeout_seconds`` は必須。"""

    label: str
    timeout_seconds: float = Field(strict=True, gt=0, allow_inf_nan=False)

    @field_validator("label")
    @classmethod
    def _check_label(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("label は空でない値にしてください")
        return value

    @model_validator(mode="after")
    def _check_route(self) -> Route:
        self.check_triggers(TRIGGER_FIELDS)
        return self


class GithubIssueConfig(BaseModel):
    """設定 YAML 全体。1 設定は 1 リポジトリを監視する。"""

    model_config = ConfigDict(extra="forbid")

    repository: str
    allowed_logins: list[str] = Field(default_factory=list)
    routes: list[Route] = Field(min_length=1)
    max_issues_per_cycle: int = Field(gt=0)
    state_db_path: Path
    log_dir: Path

    @field_validator("repository")
    @classmethod
    def _check_repository(cls, value: str) -> str:
        if not REPOSITORY_PATTERN.fullmatch(value):
            raise ValueError(f"repository は owner/repo の形式にしてください: {value!r}")
        return value

    @field_validator("allowed_logins")
    @classmethod
    def _check_logins(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("allowed_logins に空の値は使えません")
        return values

    @field_validator("state_db_path", "log_dir", mode="before")
    @classmethod
    def _check_path(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("パスは空にできません")
        return value

    @model_validator(mode="after")
    def _check_unique_labels(self) -> GithubIssueConfig:
        labels = [route.label for route in self.routes]
        dupes = sorted({label for label in labels if labels.count(label) > 1})
        if dupes:
            raise ValueError(f"routes の label が重複しています: {dupes}")
        return self

    @property
    def owner(self) -> str:
        return self.repository.split("/", 1)[0]

    @property
    def repo(self) -> str:
        return self.repository.split("/", 1)[1]


def load_config(path: Path) -> GithubIssueConfig:
    """設定を読み込む。相対の ``state_db_path``・``log_dir`` は設定ファイルのディレクトリ基準にする。"""
    if not path.exists():
        raise FileNotFoundError(f"設定ファイルが見つかりません: {path}")
    path = path.resolve()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    config = GithubIssueConfig.model_validate({} if data is None else data)
    base = path.parent
    return config.model_copy(
        update={
            "state_db_path": (base / config.state_db_path).resolve(),
            "log_dir": (base / config.log_dir).resolve(),
        }
    )
