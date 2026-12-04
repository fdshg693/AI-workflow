"""OS のスケジューラーへの登録。差分計算は ``sync.py`` が持ち、ここは 1 件の操作だけを持つ。"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from ..config import TimerJob

Action = Literal["create", "update", "repair", "delete"]
Status = Literal["loaded", "unloaded", "registered"]


@dataclass(frozen=True)
class Change:
    action: Action
    name: str


@dataclass(frozen=True)
class Registered:
    """登録済みの 1 ジョブ。

    ``status`` が ``unloaded`` なら修復の対象。``definition`` が ``None`` のときは
    登録内容を照会できないため、有効なジョブを毎回更新する。
    """

    status: Status
    definition: object | None = None


class Backend(Protocol):
    continue_on_error: bool
    """True なら 1 件の失敗で止めずに残りを適用する。"""

    def definition(self, job: TimerJob, config: Path) -> object:
        """登録する内容を作り、検証する。書き込み前に全ジョブ分を呼ぶ。"""

    def lock(self) -> AbstractContextManager[None]: ...

    def registrations(self) -> dict[str, Registered]: ...

    def check_new(self, name: str) -> None:
        """未登録のジョブを作成してよいか確かめる。"""

    def apply(self, change: Change, definition: object | None, current: Registered | None) -> None:
        """1 件の作成・更新・修復・削除を適用する。削除のとき ``definition`` は ``None``。"""
