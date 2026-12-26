"""NEXT.md の読み取りと消去のテスト。"""

from pathlib import Path

from agentflow_workflows.todo.handoff import NEXT_FILE, read_and_clear_handoff


def test_missing_handoff(tmp_path: Path) -> None:
    assert read_and_clear_handoff(tmp_path) == ""
    assert not (tmp_path / NEXT_FILE).exists()


def test_read_and_clear_handoff(tmp_path: Path) -> None:
    path = tmp_path / NEXT_FILE
    path.write_text("\n 次はテストを実行する。\n結果を確認する。 \n", encoding="utf-8")

    assert read_and_clear_handoff(tmp_path) == "次はテストを実行する。\n結果を確認する。"
    assert path.read_text(encoding="utf-8") == ""
    assert read_and_clear_handoff(tmp_path) == ""
