"""retry.py の単体テスト。"""

from __future__ import annotations

import pytest

from agentflow.common.interface import AgentResult
from agentflow.common.retry import RetryDecision, RetryPolicy


def failed(**fields) -> AgentResult:
    return AgentResult(**{"status": "failed", **fields})


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (failed(status="timeout"), "call_limit"),
        (failed(status="limit_exceeded"), "call_limit"),
        (failed(status="timeout", error_kind="overloaded"), "call_limit"),  # status が先
        (failed(error_kind="auth"), "auth"),
    ],
)
def test_gives_up_at_once(result, reason):
    assert RetryPolicy().decide(result, 0) == RetryDecision(reason, None)


@pytest.mark.parametrize(
    ("retry_at", "wait"),
    [(1500, 560), (1000, 60), (0, 60), (None, 900)],  # 過ぎた時刻でも余裕の 1 分は待つ
)
def test_waits_until_the_usage_limit_resets(retry_at, wait):
    policy = RetryPolicy()
    for _ in range(20):  # 回数の上限は無い
        decision = policy.decide(failed(error_kind="usage_limit", retry_at=retry_at), 1000)
        assert decision == RetryDecision("usage_limit", wait)


def test_overloads_and_unknown_failures_are_counted_separately():
    policy = RetryPolicy()
    overloaded, unknown = failed(error_kind="overloaded"), failed()
    assert policy.decide(overloaded, 0).wait == 30
    assert policy.decide(unknown, 0) == RetryDecision("unknown", 30)
    assert [policy.decide(overloaded, 0).wait for _ in range(4)] == [60, 120, 300, 600]
    assert policy.decide(overloaded, 0) == RetryDecision("overloaded", None)
    assert policy.decide(unknown, 0) == RetryDecision("unknown", None)
    assert RetryPolicy().decide(overloaded, 0).wait == 30  # 次の呼び出しは数え直す


def test_success_is_refused():
    with pytest.raises(ValueError, match="成功"):
        RetryPolicy().decide(AgentResult(status="success"), 0)
