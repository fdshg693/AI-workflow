"""失敗した呼び出しを、待ってやり直すか、やめるかの判定。

判定だけをし、sleep・表示・記録は使う側がする。利用上限の待ちには回数の上限が無いので、時間の上限
（``budget.py`` の ``max_minutes``）と一緒に使う。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from agentflow.common.interface import AgentResult

OVERLOAD_WAITS = (30, 60, 120, 300, 600)
FAILURE_WAITS = (30,)  # 理由の分からない失敗は 1 回だけやり直す
UNKNOWN_RESET_WAIT = 900  # 利用上限が解ける時刻が分からないとき
RESET_MARGIN = 60

FailureReason = Literal["call_limit", "auth", "usage_limit", "overloaded", "unknown"]

# 画面と記録の表示に使う、理由の呼び名
REASON_LABELS: dict[str, str] = {
    "call_limit": "1 回の上限",
    "auth": "認証",
    "usage_limit": "利用上限",
    "overloaded": "過負荷",
    "unknown": "理由の分からない失敗",
}


@dataclass(frozen=True)
class RetryDecision:
    """判定の結果。

    - reason: 失敗の理由。call_limit は 1 回の呼び出しの上限（タイムアウトを含む）、unknown は理由の分からない失敗
    - wait: やり直すまでに待つ秒数。None ならやめる
    """

    reason: FailureReason
    wait: float | None


class RetryPolicy:
    """やり直しの残り回数を持つ。呼び出し 1 つ（やり直しを含む）ごとに作る。"""

    def __init__(self) -> None:
        self._overloads = iter(OVERLOAD_WAITS)
        self._failures = iter(FAILURE_WAITS)

    def decide(self, result: AgentResult, now: float) -> RetryDecision:
        """失敗した結果と今の時刻（Unix 秒）から決める。回数に限りのある待ちは、呼ぶたびに 1 つ使う。"""
        if result.status == "success":
            raise ValueError("成功した結果は判定できません")
        if result.status in ("timeout", "limit_exceeded"):
            return RetryDecision("call_limit", None)
        if result.error_kind == "auth":
            return RetryDecision("auth", None)
        if result.error_kind == "usage_limit":
            if result.retry_at is None:
                return RetryDecision("usage_limit", UNKNOWN_RESET_WAIT)
            return RetryDecision("usage_limit", max(0.0, result.retry_at - now) + RESET_MARGIN)
        if result.error_kind == "overloaded":
            return RetryDecision("overloaded", next(self._overloads, None))
        return RetryDecision("unknown", next(self._failures, None))
