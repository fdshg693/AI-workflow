from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from automation.triggers.github_issue.config import GithubIssueConfig, load_config

EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "github-issue.example.yaml"


def base_data(**overrides) -> dict:
    data = {
        "repository": "owner/repo",
        "routes": [
            {
                "label": "tool:claude-code",
                "command": ["example", {"trigger": "repository"}, {"trigger": "issue_number"}],
                "timeout_seconds": 60,
            }
        ],
        "max_issues_per_cycle": 1,
        "state_db_path": "data/state.db",
        "log_dir": "data/logs",
    }
    data.update(overrides)
    return data


def write_yaml(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def test_example_loads_and_resolves_paths_against_config_directory() -> None:
    config = load_config(EXAMPLE)

    assert config.repository == "fdshg693/AI"
    assert config.owner == "fdshg693"
    assert config.repo == "AI"
    assert config.allowed_logins == []
    assert config.max_issues_per_cycle == 1
    assert config.state_db_path == (EXAMPLE.parent / "../data/state.db").resolve()
    assert config.log_dir == (EXAMPLE.parent / "../data/logs").resolve()
    assert [route.label for route in config.routes] == ["tool:claude-code", "tool:echo"]
    assert all(route.timeout_seconds > 0 for route in config.routes)


def test_relative_paths_resolve_against_config_file_directory(tmp_path: Path) -> None:
    config_path = write_yaml(tmp_path / "cfg" / "github-issue.yaml", base_data())

    config = load_config(config_path)

    assert config.state_db_path == (tmp_path / "cfg" / "data" / "state.db").resolve()
    assert config.log_dir == (tmp_path / "cfg" / "data" / "logs").resolve()


def test_absolute_paths_are_kept(tmp_path: Path) -> None:
    absolute = tmp_path / "elsewhere"
    config_path = write_yaml(
        tmp_path / "github-issue.yaml",
        base_data(state_db_path=str(absolute / "state.db"), log_dir=str(absolute / "logs")),
    )

    config = load_config(config_path)

    assert config.state_db_path == absolute / "state.db"
    assert config.log_dir == absolute / "logs"


def test_allowed_logins_default_is_empty_and_is_listed(tmp_path: Path) -> None:
    assert load_config(write_yaml(tmp_path / "a.yaml", base_data())).allowed_logins == []

    config = load_config(
        write_yaml(tmp_path / "b.yaml", base_data(allowed_logins=["alice", "bob"]))
    )
    assert config.allowed_logins == ["alice", "bob"]


def test_route_timeout_is_required(tmp_path: Path) -> None:
    route = {"label": "tool:claude-code", "command": ["example"]}
    with pytest.raises(ValueError, match="timeout_seconds"):
        load_config(write_yaml(tmp_path / "a.yaml", base_data(routes=[route])))


@pytest.mark.parametrize("timeout", [0, -1, "60", True])
def test_route_timeout_must_be_a_positive_number(tmp_path: Path, timeout) -> None:
    route = {"label": "tool:claude-code", "command": ["example"], "timeout_seconds": timeout}
    with pytest.raises(ValueError):
        load_config(write_yaml(tmp_path / "a.yaml", base_data(routes=[route])))


def test_route_accepts_fractional_timeout(tmp_path: Path) -> None:
    route = {"label": "tool:claude-code", "command": ["example"], "timeout_seconds": 1.5}
    config = load_config(write_yaml(tmp_path / "a.yaml", base_data(routes=[route])))
    assert config.routes[0].timeout_seconds == 1.5


@pytest.mark.parametrize(
    "command",
    [
        [{"trigger": "body"}],
        ["example", {"trigger": "job_name"}],
        ["example", {"trigger": "issue_number", "extra": True}],
    ],
)
def test_route_rejects_unpublished_trigger_values(tmp_path: Path, command) -> None:
    route = {"label": "tool:claude-code", "command": command, "timeout_seconds": 60}
    with pytest.raises(ValueError):
        load_config(write_yaml(tmp_path / "a.yaml", base_data(routes=[route])))


def test_route_accepts_each_published_trigger_value(tmp_path: Path) -> None:
    route = {
        "label": "tool:echo",
        "command": [
            "example",
            {"trigger": "repository"},
            {"trigger": "issue_number"},
            {"trigger": "label"},
        ],
        "timeout_seconds": 60,
    }
    config = load_config(write_yaml(tmp_path / "a.yaml", base_data(routes=[route])))
    assert config.routes[0].label == "tool:echo"


def test_duplicate_route_labels_are_rejected(tmp_path: Path) -> None:
    route = {"label": "tool:a", "command": ["example"], "timeout_seconds": 1}
    with pytest.raises(ValueError, match="重複"):
        load_config(write_yaml(tmp_path / "a.yaml", base_data(routes=[route, dict(route)])))


def test_routes_must_not_be_empty(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        load_config(write_yaml(tmp_path / "a.yaml", base_data(routes=[])))


@pytest.mark.parametrize("repository", ["owner", "owner/repo/extra", "/repo", "owner/", "a b/c"])
def test_repository_must_be_owner_and_repo(tmp_path: Path, repository: str) -> None:
    with pytest.raises(ValueError, match="repository"):
        load_config(write_yaml(tmp_path / "a.yaml", base_data(repository=repository)))


@pytest.mark.parametrize(
    "override",
    [
        {"supported_tool_labels": ["tool:claude-code"]},
        {"execution": {"command": ["example"]}},
        {"max_issues_per_cycle": 0},
        {"state_db_path": ""},
        {"allowed_logins": [" "]},
    ],
)
def test_rejects_removed_keys_and_invalid_values(tmp_path: Path, override) -> None:
    with pytest.raises(ValueError):
        load_config(write_yaml(tmp_path / "a.yaml", base_data(**override)))


def test_max_issues_per_cycle_is_required(tmp_path: Path) -> None:
    data = base_data()
    del data["max_issues_per_cycle"]
    with pytest.raises(ValueError, match="max_issues_per_cycle"):
        load_config(write_yaml(tmp_path / "a.yaml", data))


def test_empty_file_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "a.yaml"
    path.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(path)


def test_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.yaml")


def test_model_is_strict_about_unknown_top_level_keys() -> None:
    with pytest.raises(ValueError):
        GithubIssueConfig.model_validate({**base_data(), "unknown": 1})
