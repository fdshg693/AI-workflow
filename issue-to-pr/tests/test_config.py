from __future__ import annotations

from pathlib import Path

import pytest

from issue_to_pr.config import Config

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"


@pytest.fixture(autouse=True)
def clear_overrides(monkeypatch):
    for name in list(__import__("os").environ):
        if name.startswith("ISSUE_AGENT_"):
            monkeypatch.delenv(name)


def test_example_loads_worker_settings() -> None:
    config = Config.from_env(EXAMPLE)

    assert config.owner == "fdshg693"
    assert config.repo == "AI"
    assert config.max_turns == 40
    assert config.agent_timeout_seconds == 1100
    assert config.worker_timeout_seconds == 1200
    assert config.worktree_root == "../../../ai-worktrees"
    assert config.default_model == "sonnet"


def test_from_env_reads_overrides(monkeypatch) -> None:
    monkeypatch.setenv("ISSUE_AGENT_OWNER", "someone")
    monkeypatch.setenv("ISSUE_AGENT_REPO", "somerepo")
    monkeypatch.setenv("ISSUE_AGENT_MAX_TURNS", "7")
    monkeypatch.setenv("ISSUE_AGENT_WORKER_TIMEOUT_SECONDS", "1600")
    monkeypatch.setenv("ISSUE_AGENT_WORKTREE_ROOT", "custom-worktrees")

    config = Config.from_env(EXAMPLE)

    assert config.owner == "someone"
    assert config.repo == "somerepo"
    assert config.max_turns == 7
    assert config.worker_timeout_seconds == 1600
    assert config.worktree_root == "custom-worktrees"


def test_from_env_blank_string_falls_back_to_file_value(monkeypatch) -> None:
    monkeypatch.setenv("ISSUE_AGENT_OWNER", "   ")

    assert Config.from_env(EXAMPLE).owner == "fdshg693"


@pytest.mark.parametrize(
    "extra",
    [
        '\n[execution]\ncommand = ["python", "-c", "print(1)"]\n',
        '\n[github]\nowner = "x"\n',
    ],
)
def test_rejects_removed_monitor_sections(tmp_path, extra) -> None:
    path = tmp_path / "config.toml"
    path.write_text(EXAMPLE.read_text(encoding="utf-8") + extra, encoding="utf-8")
    with pytest.raises(ValueError, match="config.toml"):
        Config.from_env(path)


@pytest.mark.parametrize(
    "key",
    ["tracked_tool_labels", "supported_tool_labels", "allowed_logins"],
)
def test_rejects_monitor_keys_in_github_section(tmp_path, key) -> None:
    original = EXAMPLE.read_text(encoding="utf-8")
    path = tmp_path / "config.toml"
    path.write_text(original.replace('repo = "AI"', f'repo = "AI"\n{key} = []'), encoding="utf-8")
    with pytest.raises(ValueError, match="config.toml"):
        Config.from_env(path)


def test_rejects_unknown_keys_bad_alias_and_timeout(tmp_path) -> None:
    original = EXAMPLE.read_text(encoding="utf-8")
    cases = [
        original + "\nunknown = 1\n",
        original.replace('default = "sonnet"', 'default = "missing"'),
        original.replace("agent_timeout_seconds = 1100", "agent_timeout_seconds = 1200"),
    ]
    for content in cases:
        path = tmp_path / "config.toml"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(ValueError, match="config.toml"):
            Config.from_env(path)


def test_example_independent_of_current_directory(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = Config.from_env(EXAMPLE)
    assert config.models[config.default_model].id == "sonnet"
