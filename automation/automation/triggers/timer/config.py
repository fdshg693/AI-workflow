"""時刻トリガーの設定 YAML の読み込みとバリデーション。"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...runner import CommandSpec

VALID_DAYS = {"MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"}
TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
TRIGGER_FIELDS = ("job_name", "started_at")
"""時刻トリガーが ``{trigger: …}`` で公開する値。"""
ON_CHANGE_FIELDS = (*TRIGGER_FIELDS, "event", "result", "exit_code", "log_file")
"""``on_change`` のコマンドに公開する値。"""


class Schedule(BaseModel):
    """1ジョブ分の実行周期。``type`` によって必須フィールドが変わる。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["daily", "weekly", "interval"]
    time: str | None = None
    days: list[str] | None = None
    minutes: int | None = None

    @model_validator(mode="after")
    def _check_fields(self) -> Schedule:
        if self.type == "daily":
            self._require_time()
            self._forbid("days", "minutes")
        elif self.type == "weekly":
            self._require_time()
            if not self.days:
                raise ValueError("schedule.type=weekly には days が必要です")
            unknown = [d for d in self.days if d.upper() not in VALID_DAYS]
            if unknown:
                raise ValueError(f"不明な曜日です: {unknown} (使用可能: {sorted(VALID_DAYS)})")
            self._forbid("minutes")
        elif self.type == "interval":
            if not self.minutes or self.minutes <= 0:
                raise ValueError("schedule.type=interval には正の minutes が必要です")
            self._forbid("time", "days")
        return self

    def _require_time(self) -> None:
        if not self.time or not TIME_PATTERN.fullmatch(self.time):
            raise ValueError(f"schedule.type={self.type} には time (HH:MM, 24時間制) が必要です")

    def _forbid(self, *fields: str) -> None:
        for field in fields:
            if getattr(self, field) is not None:
                raise ValueError(f"schedule.type={self.type} では {field} は指定できません")


class TimerJob(CommandSpec):
    """1 件の時刻ジョブ。実行するコマンドは ``CommandSpec`` の ``command``・``cwd``・``timeout_seconds``。"""

    name: str
    enabled: bool = True
    schedule: Schedule

    @model_validator(mode="after")
    def _check_job(self) -> TimerJob:
        if not self.name.strip() or "\\" in self.name or "/" in self.name:
            raise ValueError(
                f"name は空文字・パス区切り文字を含めない値にしてください: {self.name!r}"
            )
        self.check_triggers(TRIGGER_FIELDS)
        return self


class OnChange(CommandSpec):
    """ジョブが失敗に変わったときと直ったときに起動するコマンド。全ジョブ共通。"""

    # 固まっても次の回を長く妨げないよう、省略時も上限を持つ。
    timeout_seconds: float = Field(default=60, strict=True, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _check_on_change(self) -> OnChange:
        self.check_triggers(ON_CHANGE_FIELDS)
        return self


class TimerConfig(BaseModel):
    """設定 YAML 全体（ジョブのリスト、実行履歴の置き場所・残す回数、状態が変わったときのコマンド）。"""

    model_config = ConfigDict(extra="forbid")

    jobs: list[TimerJob] = Field(default_factory=list)
    history_dir: Path = Path("timer-history")
    keep_runs: int = Field(default=100, ge=1, strict=True)
    on_change: OnChange | None = None
    extra_path: list[Path] = Field(default_factory=list)
    """ジョブと ``on_change`` の PATH の先頭に加えるフォルダ。"""

    @field_validator("history_dir", mode="before")
    @classmethod
    def _check_history_dir(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("history_dir は空にできません")
        return value

    @field_validator("extra_path")
    @classmethod
    def _check_extra_path(cls, value: list[Path]) -> list[Path]:
        directories = [path.expanduser() for path in value]
        for path in directories:
            if not path.is_absolute():
                raise ValueError(f"extra_path は絶対パスか ~/ で始まるパスにしてください: {path}")
            if os.pathsep in str(path):
                raise ValueError(f"extra_path は 1 要素に 1 フォルダを書いてください: {path}")
        return directories

    @model_validator(mode="after")
    def _check_unique_names(self) -> TimerConfig:
        names = [job.name for job in self.jobs]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"job名が重複しています: {dupes}")
        return self


def load_config(path: Path) -> TimerConfig:
    """設定を読み込む。相対の ``history_dir`` は設定ファイルのディレクトリ基準にする。"""
    if not path.exists():
        raise FileNotFoundError(f"設定ファイルが見つかりません: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    config = TimerConfig.model_validate({} if data is None else data)
    history_dir = (path.resolve().parent / config.history_dir).resolve()
    return config.model_copy(update={"history_dir": history_dir})
