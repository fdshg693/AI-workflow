from __future__ import annotations

from datetime import datetime
from pathlib import Path

import yaml
from typer.testing import CliRunner

from automation.cli import app
from automation.triggers.github_issue import github
from automation.triggers.github_issue.attempts import AttemptStore
from automation.triggers.github_issue.config import load_config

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
    assert "list" in result.output
    assert "show" in result.output
    assert "reset" in result.output


def test_attempts_show_and_reset_use_the_config_database(tmp_path: Path) -> None:
    config = write_config(tmp_path)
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


def test_attempts_list_shows_each_outcome_newest_first(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    store = AttemptStore(load_config(config).state_db_path)
    store.record_attempt_start(7)
    store.record_attempt_result(7, success=True, detail="command exited with code 0")
    store.record_attempt_start(8)
    store.record_attempt_result(8, success=False, detail="command exited with code 1")
    store.record_attempt_start(9)

    result = runner.invoke(app, ["issue", "attempts", "list", "--config", str(config)])

    assert result.exit_code == 0
    lines = result.output.splitlines()
    assert [line.split(" ", 2)[2] for line in lines] == [
        "#9: 終了の記録なし（実行中か中断）",
        "#8: 失敗 / command exited with code 1",
        "#7: 成功 / command exited with code 0",
    ]
    started_at = datetime.fromisoformat(store.get_attempt(9)["started_at"])
    assert lines[0].startswith(f"{started_at.astimezone():%Y-%m-%d %H:%M:%S} ")


def test_attempts_list_without_database_creates_nothing(tmp_path: Path) -> None:
    config = write_config(tmp_path)

    result = runner.invoke(app, ["issue", "attempts", "list", "--config", str(config)])

    assert result.exit_code == 0
    assert "試行記録はありません" in result.output
    assert not (config.parent / "data").exists()


def test_attempts_list_with_an_empty_table(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    AttemptStore(load_config(config).state_db_path)

    result = runner.invoke(app, ["issue", "attempts", "list", "--config", str(config)])

    assert result.exit_code == 0
    assert "試行記録はありません" in result.output


def test_attempts_list_reports_a_broken_database_with_exit_code_1(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    db_path = load_config(config).state_db_path
    db_path.parent.mkdir(parents=True)
    db_path.write_bytes(b"not a database" * 100)

    result = runner.invoke(app, ["issue", "attempts", "list", "--config", str(config)])

    assert result.exit_code == 1
    assert "エラー: " in result.output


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
