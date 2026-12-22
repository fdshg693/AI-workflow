from __future__ import annotations

import os

import pytest

from issue_to_pr.config import ISSUE_TO_PR_ROOT, Config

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
    assert config.paths.worktree_root == "../../../ai-worktrees"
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
    assert config.paths.worktree_root == "custom-worktrees"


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
    with pytest.raises(ValueError, match="cp config.example.toml config.toml"):
        Config.from_env(tmp_path / "config.toml")
