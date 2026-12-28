"""複数の呼び出しを合わせた、費用と時間の上限の判定。

使った額と時間は持たない。数え方と保存（再開で引き継ぐかなど）は使う側が決め、判定のたびに渡す。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

BudgetStop = Literal["max_cost", "max_minutes"]


@dataclass(frozen=True)
class Budget:
    """全体の上限。None はその上限なし。"""

    max_cost_usd: float | None = None
    max_minutes: float | None = None

    def exceeded(
        self,
        *,
        cost_usd: float,
        seconds: float,
        next_cost_usd: float = 0.0,
        wait_seconds: float = 0.0,
    ) -> BudgetStop | None:
        """次へ進めないなら、止める理由。進めるなら None。両方に当たるときは max_minutes。

        - 時間: 使った秒数に、これから待つ秒数を足して、上限以上なら止める
        - 費用: 使った額に、次の呼び出しの上限を足して、上限を超えるなら止める（ちょうどなら進む）
        """
        if self.max_minutes is not None and (seconds + wait_seconds) / 60 >= self.max_minutes:
            return "max_minutes"
        if self.max_cost_usd is not None and cost_usd + next_cost_usd > self.max_cost_usd:
            return "max_cost"
        return None
