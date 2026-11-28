"""スケジュール設定YAMLの読み込みとバリデーション。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .runner import CommandArgument, CommandSpec

VALID_DAYS = {"MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"}
TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
SCHEDULE_TRIGGER_FIELDS = ("job_name", "started_at")


class JobSchedule(BaseModel):
    """1ジョブ分の実行周期。``type`` によって必須フィールドが変わる。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["daily", "weekly", "interval"]
    time: str | None = None
    days: list[str] | None = None
    minutes: int | None = None

    @model_validator(mode="after")
    def _check_fields(self) -> JobSchedule:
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


class Job(BaseModel):
    """1件のスケジュールジョブ定義。"""

    model_config = ConfigDict(extra="forbid")

    name: str
    enabled: bool = True
    script: Path | None = None
    args: list[str] = Field(default_factory=list)
    command: list[CommandArgument] | None = None
    cwd: Path | None = None
    timeout_seconds: float | None = Field(default=None, strict=True, gt=0, allow_inf_nan=False)
    schedule: JobSchedule

    @model_validator(mode="after")
    def _check_job(self) -> Job:
        if not self.name.strip() or "\\" in self.name or "/" in self.name:
            raise ValueError(
                f"name は空文字・パス区切り文字を含めない値にしてください: {self.name!r}"
            )
        if (self.script is None) == (self.command is None):
            raise ValueError("script または command のどちらか一方を指定してください")
        if self.command is not None:
            if self.model_fields_set & {"script", "args"}:
                raise ValueError("command と script / args は併用できません")
            self.command_spec().check_triggers(SCHEDULE_TRIGGER_FIELDS)
        elif self.model_fields_set & {"command", "cwd", "timeout_seconds"}:
            raise ValueError("command / cwd / timeout_seconds は新形式専用です")
        return self

    def command_spec(self) -> CommandSpec:
        if self.command is None:
            raise ValueError("command 形式のジョブではありません")
        return CommandSpec(command=self.command, cwd=self.cwd, timeout_seconds=self.timeout_seconds)

    def powershell_argv(self) -> list[str]:
        if self.script is None:
            raise ValueError("PowerShell ジョブには script が必要です")
        return [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self.script),
            *self.args,
        ]


class ScheduleConfig(BaseModel):
    """設定YAML全体(ジョブのリスト)。"""

    model_config = ConfigDict(extra="forbid")

    jobs: list[Job] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_unique_names(self) -> ScheduleConfig:
        names = [job.name for job in self.jobs]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"job名が重複しています: {dupes}")
        return self


def load_config(path: Path) -> ScheduleConfig:
    if not path.exists():
        raise FileNotFoundError(f"設定ファイルが見つかりません: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ScheduleConfig.model_validate({} if data is None else data)
