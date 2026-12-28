from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from claude_docker.runner import Result
from issue_to_pr import agent
from issue_to_pr.config import ISSUE_TO_PR_ROOT, PLACES, Config

CONFIG = Config.from_env(ISSUE_TO_PR_ROOT / "config.example.toml")


def test_default_model_when_no_model_label() -> None:
    assert agent.resolve_model_label(["bug"], CONFIG) == "sonnet"


def test_tool_labels_do_not_affect_model_resolution() -> None:
    assert agent.resolve_model_label(["tool:anything", "bug"], CONFIG) == "sonnet"


def test_known_model_alias() -> None:
    assert agent.resolve_model_label(["tool:claude-code", "model:opus"], CONFIG) == "opus"


def test_unknown_model_alias_is_rejected() -> None:
    with pytest.raises(agent.ModelLabelError, match="unknown-model"):
        agent.resolve_model_label(["model:unknown-model"], CONFIG)


def test_multiple_model_labels_are_rejected() -> None:
    with pytest.raises(agent.ModelLabelError):
        agent.resolve_model_label(["model:sonnet", "model:opus"], CONFIG)


def test_run_agent_passes_model_id_limits_and_prompt(monkeypatch) -> None:
    fake = Mock(return_value=Result(0, "success", "sess-1", "", b"patch", "log text"))
    monkeypatch.setattr(agent, "run", fake)
    issue = {"number": 7, "title": "直す", "body": "本文です"}

    result = agent.run_agent(
        issue=issue,
        workdir=Path("/work"),
        model="opus",
        config=CONFIG,
        deadline=123.0,
    )

    assert result.patch == b"patch"
    args, kwargs = fake.call_args
    assert args == (Path("/work"),)
    assert kwargs["alias"] == "opus"
    assert kwargs["model"] == CONFIG.models["opus"].id
    assert kwargs["limits"] is CONFIG.limits
    assert kwargs["deadline"] == 123.0
    assert kwargs["env_files"] == PLACES.env_candidates()
    assert "ISSUE #7「直す」" in kwargs["prompt"]
    assert "--- ISSUE 本文 ---\n本文です\n" in kwargs["prompt"]


def test_run_agent_uses_placeholder_for_empty_body(monkeypatch) -> None:
    fake = Mock(return_value=Result(0, "success", "sess-1", "", b"", ""))
    monkeypatch.setattr(agent, "run", fake)

    agent.run_agent(
        issue={"number": 3, "title": None, "body": None},
        workdir=Path("/work"),
        model="sonnet",
        config=CONFIG,
        deadline=None,
    )

    prompt = fake.call_args.kwargs["prompt"]
    assert "（本文なし）" in prompt
