from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from automation import cli, setup
from automation.triggers.github_issue.config import load_config as load_issue_config
from automation.triggers.timer.config import load_config

EXAMPLE = setup.example(setup.TIMER).read_bytes()
ISSUE_EXAMPLE = setup.example(setup.ISSUE).read_bytes()


@pytest.fixture
def home(monkeypatch, tmp_path: Path) -> Path:
    """ホームと clone の設定を、一時フォルダにする。"""
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "timer.example.yaml").write_bytes(EXAMPLE)
    (clone / "github-issue.example.yaml").write_bytes(ISSUE_EXAMPLE)
    monkeypatch.setattr(setup, "CONFIG_DIR", clone)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    return tmp_path


def invoke(*args: str):
    return CliRunner().invoke(cli.app, ["init", *args])


def test_init_copies_example_whose_records_stay_beside_it(home: Path) -> None:
    result = invoke()
    path = home / "xdg/automation/timer.yaml"
    assert result.exit_code == 0
    assert str(path) in result.output
    assert "注意" not in result.output
    assert path.read_bytes() == EXAMPLE
    assert load_config(path).history_dir.is_relative_to(path.parent.resolve())


def test_init_uses_home_without_xdg(home: Path, monkeypatch) -> None:
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setattr(Path, "home", lambda: home / "me")
    assert setup.init()[0] == (home / "me/.config/automation/timer.yaml").resolve()


def test_init_never_overwrites(home: Path) -> None:
    path = home / "mine/timer.yaml"
    path.parent.mkdir()
    path.write_text("jobs: []\n", encoding="utf-8")
    result = invoke(str(path.parent))
    assert result.exit_code == 1
    assert "上書きしません" in result.output
    assert path.read_text(encoding="utf-8") == "jobs: []\n"


def test_init_warns_about_other_timer_yaml(home: Path) -> None:
    (home / "clone/timer.yaml").write_text("jobs: []\n", encoding="utf-8")
    result = invoke()
    assert result.exit_code == 0
    assert "注意" in result.output
    assert str((home / "clone/timer.yaml").resolve()) in result.output

    result = invoke(str(home / "mine"))
    assert str((home / "xdg/automation/timer.yaml").resolve()) in result.output


def test_init_issue_is_separate_from_the_timer(home: Path) -> None:
    assert invoke().exit_code == 0
    result = invoke("--issue")
    path = home / "xdg/automation/github-issue.yaml"
    assert result.exit_code == 0
    assert "注意" not in result.output
    assert path.read_bytes() == ISSUE_EXAMPLE
    assert load_issue_config(path).state_db_path.is_relative_to(path.parent.resolve())

    assert invoke("--issue").exit_code == 1
    result = invoke("--issue", str(home / "mine"))
    assert "二重に処理" in result.output
    assert str(path.resolve()) in result.output
