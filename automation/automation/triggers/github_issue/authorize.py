"""ラベルを付与したユーザーが、自動処理を許可された人かを判定する。"""

from __future__ import annotations

from . import github
from .config import GithubIssueConfig


def is_authorized(config: GithubIssueConfig, actor: str | None) -> bool:
    """``allowed_logins`` が空なら、リポジトリの collaborator 一覧と照合する。"""
    if actor is None:
        return False
    allowed = (
        frozenset(config.allowed_logins)
        if config.allowed_logins
        else github.get_collaborator_logins(config.owner, config.repo)
    )
    return actor in allowed
