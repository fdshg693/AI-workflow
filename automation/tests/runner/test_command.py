from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from automation.runner import CommandSpec, TriggerArgument, resolve_argv


def test_resolve_argv_replaces_only_explicit_references() -> None:
    command = ["python", "{job_name}", TriggerArgument(trigger="job_name")]
    value = '名前 "そのまま" & echo'
    assert resolve_argv(command, {"job_name": value}) == ["python", "{job_name}", value]


@pytest.mark.parametrize(
    ("trigger", "message"), [({}, "未定義"), ({"key": None}, "値がありません")]
)
def test_resolve_argv_rejects_unavailable_trigger_values(trigger, message) -> None:
    with pytest.raises(ValueError, match=message):
        resolve_argv(["python", TriggerArgument(trigger="key")], trigger)


def test_command_spec_parses_trigger_references_from_yaml_shape() -> None:
    spec = CommandSpec.model_validate({"command": ["tool", {"trigger": "issue_number"}]})
    assert spec.command[1] == TriggerArgument(trigger="issue_number")
    spec.check_triggers(["issue_number"])
    with pytest.raises(ValueError, match="未定義"):
        spec.check_triggers(["job_name"])


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), "10", True])
def test_command_spec_rejects_invalid_timeout(timeout) -> None:
    with pytest.raises(ValidationError):
        CommandSpec(command=["tool"], timeout_seconds=timeout)


def test_command_spec_resolves_cwd_from_config_directory(tmp_path: Path) -> None:
    spec = CommandSpec(command=["tool", TriggerArgument(trigger="name")], cwd=Path("work"))
    resolved = spec.resolve({"name": "x"}, tmp_path)
    assert resolved.cwd == (tmp_path / "work").resolve()
    assert resolved.argv == ["tool", "x"]
    assert resolved.timeout_seconds is None


def test_command_spec_defaults_cwd_to_config_directory(tmp_path: Path) -> None:
    resolved = CommandSpec(command=["tool"], timeout_seconds=5).resolve({}, tmp_path)
    assert resolved.cwd == tmp_path.resolve()
    assert resolved.timeout_seconds == 5


def test_command_spec_resolves_relative_executable_with_directory_from_cwd(
    tmp_path: Path,
) -> None:
    spec = CommandSpec(command=["bin/tool"], cwd=Path("work"))
    resolved = spec.resolve({}, tmp_path)
    assert resolved.argv[0] == str((tmp_path / "work").resolve() / "bin" / "tool")


def test_command_spec_keeps_absolute_cwd(tmp_path: Path) -> None:
    resolved = CommandSpec(command=["tool"], cwd=tmp_path).resolve({}, Path("/elsewhere"))
    assert resolved.cwd == tmp_path.resolve()
