"""コアが、ツールの結果を `tool_result` の output（1 つの文字列）にするための部品。縮めるのは `common.run`。"""

from __future__ import annotations

import json
from typing import Any

# 対応する呼び出しが見つからない結果に付けるツール名
UNKNOWN_TOOL = "（不明なツール）"


def _is_block(item: Any) -> bool:
    return isinstance(item, dict) and isinstance(item.get("type"), str)


def output_text(value: Any) -> str:
    """文字列はそのまま、`type` を持つブロックの並びは文字の部分をつなぎ、ほかの構造は JSON にする。

    画像など文字でないブロックは `[image]` のような種類名に置き換える（base64 の本文を記録に混ぜない）。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(_is_block(item) for item in value):
        return "\n".join(
            item["text"] if isinstance(item.get("text"), str) else f"[{item['type']}]"
            for item in value
        )
    return json.dumps(value, ensure_ascii=False, default=str)
