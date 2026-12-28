from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest

from issue_to_pr.config import ISSUE_TO_PR_ROOT, PLACES, Config
from issue_to_pr.environment import load_environment

EXAMPLE = ISSUE_TO_PR_ROOT / "config.example.toml"


@pytest.fixture(autouse=True)
def clear_overrides(monkeypatch):
    for name in list(os.environ):
        if name.startswith("ISSUE_TO_PR_"):
            monkeypatch.delenv(name)


def test_example_loads_settings() -> None:
    config = Config.from_env(EXAMPLE)

    assert config.limits.max_turns == 40
    assert config.limits.agent_timeout_seconds == 1100
    assert config.limits.total_timeout_seconds == 1200
    assert config.paths.worktree_root == str((Path.home() / "ai-worktrees").resolve())
    assert config.default_model == "sonnet"


def test_example_independent_of_current_directory(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = Config.from_env(EXAMPLE)
    assert config.models[config.default_model].id == "claude-sonnet-5-6"


def test_from_env_reads_overrides(monkeypatch) -> None:
    monkeypatch.setenv("ISSUE_TO_PR_MAX_TURNS", "7")
    monkeypatch.setenv("ISSUE_TO_PR_TOTAL_TIMEOUT_SECONDS", "1600")
    monkeypatch.setenv("ISSUE_TO_PR_WORKTREE_ROOT", "custom-worktrees")

    config = Config.from_env(EXAMPLE)

    assert config.limits.max_turns == 7
    assert config.limits.total_timeout_seconds == 1600
    assert config.paths.worktree_root == str((EXAMPLE.parent / "custom-worktrees").resolve())


def test_blank_override_falls_back_to_file_value(monkeypatch) -> None:
    monkeypatch.setenv("ISSUE_TO_PR_MAX_TURNS", "   ")

    assert Config.from_env(EXAMPLE).limits.max_turns == 40


def test_override_is_validated_against_the_other_timeout(monkeypatch) -> None:
    monkeypatch.setenv("ISSUE_TO_PR_AGENT_TIMEOUT_SECONDS", "1300")

    with pytest.raises(ValueError, match="agent_timeout_seconds must be less"):
        Config.from_env(EXAMPLE)


@pytest.mark.parametrize(
    "extra",
    [
        '\n[github]\nowner = "fdshg693"\nrepo = "AI"\n',
        '\n[execution]\ncommand = ["python", "-c", "print(1)"]\n',
    ],
)
def test_rejects_removed_sections(tmp_path, extra) -> None:
    path = tmp_path / "config.toml"
    path.write_text(EXAMPLE.read_text(encoding="utf-8") + extra, encoding="utf-8")
    with pytest.raises(ValueError, match="config.toml"):
        Config.from_env(path)


def test_rejects_unknown_keys_bad_alias_and_timeouts(tmp_path) -> None:
    original = EXAMPLE.read_text(encoding="utf-8")
    cases = [
        original + "\nunknown = 1\n",
        original.replace('default = "sonnet"', 'default = "missing"'),
        original.replace("agent_timeout_seconds = 1100", "agent_timeout_seconds = 1200"),
        original.replace("agent_timeout_seconds = 1100", "agent_timeout_seconds = 1300"),
    ]
    for content in cases:
        path = tmp_path / "config.toml"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(ValueError, match="config.toml"):
            Config.from_env(path)


def test_missing_file_names_the_setup_command(tmp_path) -> None:
    with pytest.raises(ValueError, match="issue-to-pr init"):
        Config.from_env(tmp_path / "config.toml")


def test_relative_worktree_root_is_based_on_the_config_folder(tmp_path, monkeypatch) -> None:
    path = tmp_path / "a" / "config.toml"
    path.parent.mkdir()
    text = EXAMPLE.read_text(encoding="utf-8").replace("~/ai-worktrees", "../trees")
    path.write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path.parent)
    assert Config.from_env(path).paths.worktree_root == str((tmp_path / "trees").resolve())


def test_old_worktree_root_in_the_clone_stays_beside_the_umbrella(monkeypatch) -> None:
    # 前の見本から作った config.toml は、clone の中にある限り今までと同じ場所を指す。
    monkeypatch.setenv("ISSUE_TO_PR_WORKTREE_ROOT", "../../../ai-worktrees")
    expected = ISSUE_TO_PR_ROOT.parents[2] / "ai-worktrees"
    assert Config.from_env(EXAMPLE).paths.worktree_root == str(expected)


def test_env_files_are_read_from_known_places_only(tmp_path, monkeypatch) -> None:
    clone, work = tmp_path / "clone", tmp_path / "work"
    user = tmp_path / "xdg" / "issue-to-pr"
    for directory in (clone, work, user):
        directory.mkdir(parents=True)
    monkeypatch.setattr("issue_to_pr.environment.PLACES", replace(PLACES, project=clone))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.chdir(work)
    (user / ".env").write_text("ITP_A=user\nITP_B=user\n", encoding="utf-8")
    (clone / ".env").write_text("ITP_B=clone\nITP_C=clone\nITP_D=clone\n", encoding="utf-8")
    (work / ".env").write_text("ITP_E=work\n", encoding="utf-8")
    environ = {**os.environ, "ITP_D": "process"}
    monkeypatch.setattr(os, "environ", environ)

    load_environment()

    found = {key: value for key, value in environ.items() if key.startswith("ITP_")}
    assert found == {"ITP_A": "user", "ITP_B": "user", "ITP_C": "clone", "ITP_D": "process"}
