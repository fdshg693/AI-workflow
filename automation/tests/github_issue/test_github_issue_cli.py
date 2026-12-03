from __future__ import annotations

from pathlib import Path

import yaml
from typer.testing import CliRunner

from automation.cli import app
from automation.triggers.github_issue import github

runner = CliRunner()


def write_config(tmp_path: Path) -> Path:
    data = {
        "repository": "owner/repo",
        "allowed_logins": ["operator"],
        "routes": [{"label": "tool:claude-code", "command": ["example"], "timeout_seconds": 10}],
        "max_issues_per_cycle": 1,
        "state_db_path": "data/state.db",
        "log_dir": "data/logs",
    }
    path = tmp_path / "config" / "github-issue.yaml"
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_issue_group_is_registered_with_poll_and_attempts() -> None:
    result = runner.invoke(app, ["issue", "--help"])
    assert result.exit_code == 0
    assert "poll" in result.output
    assert "attempts" in result.output

    result = runner.invoke(app, ["issue", "attempts", "--help"])
    assert result.exit_code == 0
    assert "show" in result.output
    assert "reset" in result.output


def test_attempts_show_and_reset_use_the_config_database(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    from automation.triggers.github_issue.attempts import AttemptStore
    from automation.triggers.github_issue.config import load_config

    store = AttemptStore(load_config(config).state_db_path)
    store.record_attempt_start(12)
    store.record_attempt_result(12, success=False, detail="boom", log_file="x.log")

    shown = runner.invoke(app, ["issue", "attempts", "show", "--config", str(config), "12"])
    assert shown.exit_code == 0
    assert "issue_number: 12" in shown.output
    assert "detail: boom" in shown.output
    assert "log_file: x.log" in shown.output

    reset = runner.invoke(app, ["issue", "attempts", "reset", "--config", str(config), "12"])
    assert reset.exit_code == 0
    assert "試行記録を削除しました" in reset.output

    again = runner.invoke(app, ["issue", "attempts", "reset", "--config", str(config), "12"])
    assert "試行記録は見つかりませんでした" in again.output
    missing = runner.invoke(app, ["issue", "attempts", "show", "--config", str(config), "12"])
    assert "試行記録は見つかりませんでした" in missing.output


def test_missing_config_is_reported_with_exit_code_1(tmp_path: Path) -> None:
    result = runner.invoke(app, ["issue", "poll", "--config", str(tmp_path / "missing.yaml")])
    assert result.exit_code == 1
    assert "設定ファイルが見つかりません" in result.output


def test_poll_runs_one_cycle_without_touching_github(tmp_path: Path, monkeypatch) -> None:
    config = write_config(tmp_path)
    monkeypatch.setattr(github, "list_issues_with_label", lambda owner, repo, label: [])

    result = runner.invoke(app, ["issue", "poll", "--config", str(config)])

    assert result.exit_code == 0
    assert (config.parent / "data" / "state.db").exists()


def test_poll_reports_github_errors_with_exit_code_1(tmp_path: Path, monkeypatch) -> None:
    config = write_config(tmp_path)

    def failing(owner, repo, label):
        raise github.GitHubError("gh issue list failed: no auth")

    monkeypatch.setattr(github, "list_issues_with_label", failing)

    result = runner.invoke(app, ["issue", "poll", "--config", str(config)])

    assert result.exit_code == 1
    assert "no auth" in result.output
