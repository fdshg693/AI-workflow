"""実行するコマンドの定義と、トリガー値による引数・作業ディレクトリの解決。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class TriggerArgument(BaseModel):
    """トリガー値を引数一つとして渡すための参照。"""

    model_config = ConfigDict(extra="forbid")
    trigger: str


CommandArgument = str | TriggerArgument


def resolve_argv(
    command: Sequence[CommandArgument], trigger: Mapping[str, str | None]
) -> list[str]:
    if not command or not isinstance(command[0], str) or not command[0].strip():
        raise ValueError("command の先頭には固定の実行ファイルを指定してください")
    argv = []
    for argument in command:
        if isinstance(argument, TriggerArgument):
            if argument.trigger not in trigger:
                raise ValueError(f"未定義のトリガー項目です: {argument.trigger}")
            value = trigger[argument.trigger]
            if value is None:
                raise ValueError(f"トリガー項目に値がありません: {argument.trigger}")
        else:
            value = argument
        if "\x00" in value:
            raise ValueError("command の引数に NUL は使用できません")
        argv.append(value)
    return argv


@dataclass(frozen=True)
class ResolvedCommand:
    """トリガー値と設定ファイルの場所を当てはめた、そのまま実行できるコマンド。"""

    argv: list[str]
    cwd: Path
    timeout_seconds: float | None


class CommandSpec(BaseModel):
    """トリガーから起動するコマンド。引数・作業ディレクトリ・タイムアウトをまとめて持つ。"""

    model_config = ConfigDict(extra="forbid")

    command: list[CommandArgument]
    cwd: Path | None = None
    timeout_seconds: float | None = Field(default=None, strict=True, gt=0, allow_inf_nan=False)

    def check_triggers(self, names: Iterable[str]) -> None:
        """トリガーが公開する項目だけを参照しているかを、設定の読み込み時に検証する。"""
        resolve_argv(self.command, dict.fromkeys(names, ""))

    def resolve(self, trigger: Mapping[str, str | None], base_dir: Path) -> ResolvedCommand:
        """相対 ``cwd`` は ``base_dir``（設定ファイルのディレクトリ）を基準にする。

        ディレクトリを含む相対の実行ファイルは ``cwd`` 基準にし、ファイル名だけなら
        実行環境の検索に任せる。
        """
        argv = resolve_argv(self.command, trigger)
        cwd = (base_dir / (self.cwd or Path("."))).resolve()
        executable = Path(argv[0])
        if executable.name != argv[0]:
            argv[0] = str(cwd / executable)
        return ResolvedCommand(argv=argv, cwd=cwd, timeout_seconds=self.timeout_seconds)
