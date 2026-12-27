"""エージェントに JSON で答えさせるときの部品。答えの取り出しと、聞き直すプロンプト。

エージェントは呼ばない。聞き直す回数と、それでも使えないときの扱いは、使う側が決める。
"""

from __future__ import annotations

import json
import re
from typing import Any

PREVIOUS_ANSWER_LIMIT = 6000  # 聞き直しに載せる前回の答えの長さ（末尾からの文字数）


class OutputError(ValueError):
    """エージェントの出力が決めた形になっていない。文は聞き直しのプロンプトに載る。"""


def last_json(text: str) -> Any:
    """最後の ```json ブロックの中身。無いか、読めなければ OutputError。"""
    blocks = re.findall(r"^```json\s*\n(.*?)^```", text, re.DOTALL | re.MULTILINE)
    if not blocks:
        raise OutputError("```json ブロックがありません")
    try:
        return json.loads(blocks[-1])
    except json.JSONDecodeError as exc:
        raise OutputError(f"JSON として読めません: {exc}") from exc


def ask_again_prompt(prompt: str, error: OutputError, answer: str) -> str:
    """元のプロンプトに、使えなかった理由と前回の答えを足した、聞き直しのプロンプト。"""
    return (
        f"{prompt}\n\n## 前回の答えの誤り\n\n前回の答えは次の理由で使えませんでした。"
        f"直して、全体を答え直してください。\n\n{error}\n\n"
        f"前回の答え:\n\n{answer[-PREVIOUS_ANSWER_LIMIT:]}"
    )
