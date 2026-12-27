"""budget.py の単体テスト。"""

from __future__ import annotations

import pytest

from agentflow.common.budget import Budget


@pytest.mark.parametrize(
    ("used", "stop"),
    [
        ({"cost_usd": 0, "seconds": 0}, None),
        ({"cost_usd": 6, "seconds": 599, "next_cost_usd": 2}, None),  # 費用はちょうどなら進む
        ({"cost_usd": 6.5, "seconds": 0, "next_cost_usd": 2}, "max_cost"),
        ({"cost_usd": 0, "seconds": 600}, "max_minutes"),  # 時間はちょうどで止める
        ({"cost_usd": 0, "seconds": 500, "wait_seconds": 99}, None),
        ({"cost_usd": 0, "seconds": 500, "wait_seconds": 100}, "max_minutes"),
        ({"cost_usd": 9, "seconds": 600}, "max_minutes"),  # 両方なら時間が先
    ],
)
def test_boundaries(used, stop):
    assert Budget(max_cost_usd=8, max_minutes=10).exceeded(**used) == stop


def test_missing_limits_are_not_checked():
    used = {"cost_usd": 1e6, "seconds": 1e9}
    assert Budget().exceeded(**used) is None
    assert Budget(max_cost_usd=1).exceeded(**used) == "max_cost"
    assert Budget(max_minutes=1).exceeded(**used) == "max_minutes"
