"""answer.py の単体テスト。"""

from __future__ import annotations

import pytest

from agentflow.common.answer import OutputError, ask_again_prompt, last_json


def test_takes_the_last_block():
    text = '```json\n{"a": 1}\n```\nと\n```json\n{"b": "`x`"}\n```\n以上'
    assert last_json(text) == {"b": "`x`"}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("none", "```json ブロックがありません"),
        ('```\n{"a": 1}\n```', "```json ブロックがありません"),
        (
            '```json\n{"a": 1}\n```\n```json\n{\n```',
            "JSON として読めません: ",
        ),  # 前のものには戻らない
    ],
)
def test_unusable_answers(text, message):
    with pytest.raises(OutputError, match=message):
        last_json(text)


def test_ask_again_prompt_is_fixed():
    """文を変えると答えの質が変わりうるので、全体を固定する。"""
    answer = "捨" + "あ" * 6000
    assert ask_again_prompt("調べて", OutputError("files が無い"), answer) == (
        "調べて\n\n## 前回の答えの誤り\n\n"
        "前回の答えは次の理由で使えませんでした。直して、全体を答え直してください。\n\n"
        "files が無い\n\n前回の答え:\n\n" + "あ" * 6000
    )
