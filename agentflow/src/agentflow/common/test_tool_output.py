import pytest

from agentflow.common.tool_output import output_text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, ""),
        ("a\nb", "a\nb"),
        ([], ""),
        ([{"type": "text", "text": "a"}, {"type": "image", "data": "BASE64"}], "a\n[image]"),
        ([{"type": "text", "text": None}], "[text]"),
        ({"path": "あ.py", "n": 1}, '{"path": "あ.py", "n": 1}'),
        (["a", "b"], '["a", "b"]'),
        ({"x": {1}}, '{"x": "{1}"}'),  # JSON にできない値でも落ちない
    ],
)
def test_output_text(value, expected):
    assert output_text(value) == expected
