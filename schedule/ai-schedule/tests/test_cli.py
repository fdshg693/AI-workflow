from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from ai_schedule import cli

runner = CliRunner()


def write_config(path: Path, jobs: list[dict]) -> Path:
    path.write_text(yaml.safe_dump({"jobs": jobs}, allow_unicode=True), encoding="utf-8")
    return path


def make_job(name: str, **overrides) -> dict:
    return {
        "name": name,
        "command": [sys.executable, "-c", "print('configured')"],
        "schedule": {"type": "interval", "minutes": 10},
        **overrides,
    }


def test_run_reads_current_config_and_passes_literal_argv_and_working_directory(
    tmp_path: Path,
) -> None:
    name = "-日本語 ジョブ"
    config = write_config(tmp_path / "日本語 jobs.yaml", [make_job(name)])
    cwd = tmp_path / "作業 フォルダ"
    cwd.mkdir()
    argument = '日本語 "quoted" \\ & * ; $(echo literal)'
    script = (
        "import json, pathlib, sys; print(json.dumps([str(pathlib.Path.cwd()), *sys.argv[1:]]))"
    )
    edited = make_job(
        name,
        command=[
            sys.executable,
            "-c",
            script,
            "",
            argument,
            {"trigger": "job_name"},
            {"trigger": "started_at"},
        ],
        cwd=cwd.name,
    )
    write_config(config, [edited])
    before = datetime.now(timezone.utc)
    result = runner.invoke(cli.app, ["run", "--", str(config), name])
    after = datetime.now(timezone.utc)
    assert result.exit_code == 0, result.output
    actual_cwd, empty, literal, job_name, started_at = json.loads(result.stdout)
    assert Path(actual_cwd).resolve() == cwd.resolve()
    assert empty == ""
    assert literal == argument
    assert job_name == name
    assert before <= datetime.fromisoformat(started_at) <= after


def test_run_propagates_exit_and_defaults_cwd_to_config_directory(tmp_path: Path) -> None:
    job = make_job(
        "test",
        command=[sys.executable, "-c", "import os, sys; print(ascii(os.getcwd())); sys.exit(8)"],
    )
    path = write_config(tmp_path / "jobs.yaml", [job])
    result = runner.invoke(cli.app, ["run", str(path), "test"])
    assert result.exit_code == 8
    assert result.stdout.strip() == ascii(str(tmp_path.resolve()))


@pytest.mark.parametrize("jobs", [[], [make_job("test", enabled=False)]])
def test_run_skips_deleted_or_disabled_job(tmp_path, monkeypatch, jobs) -> None:
    def unexpected_run(*args, **kwargs):
        pytest.fail("無効または削除済みのジョブが起動しました")

    monkeypatch.setattr(cli, "run_command", unexpected_run)
    path = write_config(tmp_path / "jobs.yaml", jobs)
    result = runner.invoke(cli.app, ["run", str(path), "test"])
    assert result.exit_code == 0
    assert "スキップ" in result.stdout


def test_run_rejects_invalid_config_even_when_job_is_missing(tmp_path: Path) -> None:
    path = write_config(tmp_path / "jobs.yaml", [make_job("other", command=[123])])
    result = runner.invoke(cli.app, ["run", str(path), "test"])
    assert result.exit_code == 1
    assert str(path) in result.stderr


@pytest.mark.parametrize(("failure", "exit_code"), [("missing", 1), ("timeout", 124)])
def test_run_reports_execution_failure(tmp_path: Path, failure: str, exit_code: int) -> None:
    if failure == "missing":
        job = make_job("test", command=[str(tmp_path / "missing.exe")])
        message = "起動エラー"
    else:
        job = make_job(
            "test",
            command=[sys.executable, "-c", "import time; time.sleep(5)"],
            timeout_seconds=0.2,
        )
        message = "タイムアウト"
    path = write_config(tmp_path / "jobs.yaml", [job])
    result = runner.invoke(cli.app, ["run", str(path), "test"])
    assert result.exit_code == exit_code
    assert message in result.stderr


def test_sync_dry_run_and_list_preserve_task_lifecycle(tmp_path: Path, monkeypatch) -> None:
    jobs = [make_job("new"), make_job("old", enabled=False)]
    path = write_config(tmp_path / "jobs.yaml", jobs)
    monkeypatch.setattr(cli, "list_registered_names", lambda: ["old", "orphan"])
    changes = []
    monkeypatch.setattr(
        cli, "create_or_update_task", lambda job, config: changes.append((job.name, config))
    )
    monkeypatch.setattr(cli, "delete_task", changes.append)

    dry_run = runner.invoke(cli.app, ["sync", str(path), "--dry-run"])
    assert dry_run.exit_code == 0
    assert "[dry-run] 作成: new" in dry_run.stdout
    assert "[dry-run] 削除: old" in dry_run.stdout
    assert "[dry-run] 削除: orphan" in dry_run.stdout
    assert changes == []

    listed = runner.invoke(cli.app, ["list", str(path)])
    assert listed.exit_code == 0
    assert "old: 無効 / 登録済み" in listed.stdout
    assert "orphan: 設定なし / 登録済み" in listed.stdout

    sync = runner.invoke(cli.app, ["sync", str(path)])
    assert sync.exit_code == 0
    assert changes == [("new", path.resolve()), "old", "orphan"]
