from __future__ import annotations

import json
import os
import plistlib
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from automation import cli
from automation.runner import RunResult
from automation.triggers.timer import cli as timer_cli
from automation.triggers.timer import fire as fire_module
from automation.triggers.timer import sync as sync_module
from automation.triggers.timer.backends import launchd, schtasks
from automation.triggers.timer.backends.launchd import (
    LaunchAgentError,
    LaunchAgents,
    agent_label,
    build_plist,
)
from automation.triggers.timer.config import load_config
from automation.triggers.timer.history import History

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
    result = runner.invoke(cli.app, ["timer", "run", "--", str(config), name])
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
    result = runner.invoke(cli.app, ["timer", "run", str(path), "test"])
    assert result.exit_code == 8
    assert result.stdout.strip() == ascii(str(tmp_path.resolve()))


@pytest.mark.parametrize("jobs", [[], [make_job("test", enabled=False)]])
def test_run_skips_deleted_or_disabled_job(tmp_path, monkeypatch, jobs) -> None:
    def unexpected_run(*args, **kwargs):
        pytest.fail("無効または削除済みのジョブが起動しました")

    monkeypatch.setattr(fire_module, "run_command", unexpected_run)
    path = write_config(tmp_path / "jobs.yaml", jobs)
    result = runner.invoke(cli.app, ["timer", "run", str(path), "test"])
    assert result.exit_code == 0
    assert "スキップ" in result.stdout


def test_run_rejects_invalid_config_even_when_job_is_missing(tmp_path: Path) -> None:
    path = write_config(tmp_path / "jobs.yaml", [make_job("other", command=[123])])
    result = runner.invoke(cli.app, ["timer", "run", str(path), "test"])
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
    result = runner.invoke(cli.app, ["timer", "run", str(path), "test"])
    assert result.exit_code == exit_code
    assert message in result.stderr


def test_sync_dry_run_and_list_preserve_task_lifecycle(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(sync_module, "system", lambda: "Windows")
    jobs = [make_job("new"), make_job("old", enabled=False)]
    path = write_config(tmp_path / "jobs.yaml", jobs)
    monkeypatch.setattr(schtasks, "list_registered_names", lambda: ["old", "orphan"])
    changes = []
    monkeypatch.setattr(schtasks, "_run_create", lambda args, name: changes.append((name, args)))
    monkeypatch.setattr(schtasks, "delete_task", changes.append)

    dry_run = runner.invoke(cli.app, ["timer", "sync", str(path), "--dry-run"])
    assert dry_run.exit_code == 0
    assert "[dry-run] 作成: new" in dry_run.stdout
    assert "[dry-run] 削除: old" in dry_run.stdout
    assert "[dry-run] 削除: orphan" in dry_run.stdout
    assert changes == []

    listed = runner.invoke(cli.app, ["timer", "list", str(path)])
    assert listed.exit_code == 0
    assert "old: 無効 / 登録済み" in listed.stdout
    assert "orphan: 設定なし / 登録済み" in listed.stdout

    sync = runner.invoke(cli.app, ["timer", "sync", str(path)])
    assert sync.exit_code == 0
    assert changes == [
        ("new", schtasks.create_args(load_config(path).jobs[0], path.resolve())),
        "old",
        "orphan",
    ]


@pytest.mark.parametrize("failed_action", ["/Query", "/Create"])
def test_windows_sync_preserves_actions_and_failure_codes(tmp_path, monkeypatch, failed_action):
    monkeypatch.setattr(sync_module, "system", lambda: "Windows")
    path = write_config(tmp_path / "jobs.yaml", [make_job("old"), make_job("new")])
    calls = []

    def schtasks(args, **kwargs):
        calls.append(args)
        failed = args[1] == failed_action and (failed_action == "/Query" or args[3].endswith("old"))
        return subprocess.CompletedProcess(args, int(failed), "", "task error" if failed else "")

    monkeypatch.setattr(subprocess, "run", schtasks)
    result = runner.invoke(cli.app, ["timer", "sync", str(path)])
    assert "task error" in result.stderr
    assert calls[0] == ["schtasks", "/Query", "/FO", "CSV", "/NH"]
    if failed_action == "/Query":
        assert result.exit_code == 1
        assert len(calls) == 1
    else:
        assert result.exit_code == 0
        assert calls[1][1:5] == ["/Create", "/TN", r"\Automation\old", "/TR"]
        assert calls[2][1:5] == ["/Create", "/TN", r"\Automation\new", "/TR"]
        assert "automation.cli timer run --scheduled --" in calls[2][5]
        assert "エラー (old)" in result.stderr
        assert "作成: new" in result.stdout


@pytest.fixture
def macos_cli(monkeypatch):
    monkeypatch.setattr(sync_module, "system", lambda: "Darwin")

    def unexpected_windows_query():
        pytest.fail("macOS で Windows タスクを照会しました")

    monkeypatch.setattr(schtasks, "list_registered_names", unexpected_windows_query)


@pytest.mark.skipif(os.name != "posix", reason="the LaunchAgent adapter uses POSIX files")
def test_macos_cli_sync_and_list_lifecycle(tmp_path, monkeypatch, macos_cli):
    home = tmp_path / "home"
    agents = LaunchAgents(home)
    monkeypatch.setattr(launchd, "LaunchAgents", lambda: agents)
    loaded = {}
    calls = []

    def launchctl(args, **kwargs):
        binary, operation, target, *rest = args
        assert binary == "/bin/launchctl"
        calls.append(operation)
        status, output = 0, ""
        if operation == "print":
            if target in loaded:
                output = f"{target} = {{\n\tpath = {loaded[target]}\n}}\n"
            elif target != agents.domain:
                status = 113
        elif operation == "bootstrap":
            plist_path = Path(rest[0])
            label = plistlib.loads(plist_path.read_bytes())["Label"]
            loaded[f"{target}/{label}"] = plist_path
        elif operation == "bootout":
            del loaded[target]
        else:
            pytest.fail(f"unexpected launchctl operation: {operation}")
        return subprocess.CompletedProcess(args, status, output, "")

    monkeypatch.setattr(subprocess, "run", launchctl)
    path = write_config(tmp_path / "jobs.yaml", [make_job("old"), make_job("orphan")])

    def invoke(command, *options):
        result = runner.invoke(cli.app, ["timer", command, str(path), *options])
        assert result.exit_code == 0, result.output
        return result.stdout

    assert invoke("sync", "--dry-run").splitlines() == [
        "[dry-run] 作成: old",
        "[dry-run] 作成: orphan",
    ]
    assert "old: 有効 / 未登録" in invoke("list")
    assert set(calls) == {"print"}
    assert not home.exists()
    assert invoke("sync").splitlines() == ["作成: old", "作成: orphan"]
    assert "old: 有効 / ロード済み" in invoke("list")

    repaired = f"{agents.domain}/{agent_label('old')}"
    del loaded[repaired]
    assert "old: 有効 / 未ロード" in invoke("list")
    assert invoke("sync", "--dry-run").splitlines() == ["[dry-run] 修復: old"]
    assert repaired not in loaded
    assert invoke("sync").splitlines() == ["修復: old"]

    write_config(
        path, [make_job("old", schedule={"type": "daily", "time": "09:30"}), make_job("orphan")]
    )
    calls.clear()
    assert invoke("sync", "--dry-run").splitlines() == ["[dry-run] 更新: old"]
    assert set(calls) == {"print"}
    assert invoke("sync").splitlines() == ["更新: old"]
    calls.clear()
    assert invoke("sync").strip() == "変更はありません"
    assert set(calls) == {"print"}

    write_config(path, [make_job("old", enabled=False), make_job("new")])
    listed = invoke("list")
    assert "old: 無効 / ロード済み" in listed
    assert "new: 有効 / 未登録" in listed
    assert "orphan: 設定なし / ロード済み (sync実行で削除されます)" in listed
    contents = {file: file.read_bytes() for file in agents.directory.iterdir()}
    current_loaded = loaded.copy()
    calls.clear()
    dry_run = invoke("sync", "--dry-run").splitlines()
    assert dry_run == ["[dry-run] 作成: new", "[dry-run] 削除: old", "[dry-run] 削除: orphan"]
    assert {file: file.read_bytes() for file in agents.directory.iterdir()} == contents
    assert loaded == current_loaded
    assert set(calls) == {"print"}
    assert invoke("sync").splitlines() == [line.removeprefix("[dry-run] ") for line in dry_run]

    write_config(path, [])
    listed = invoke("list")
    assert "設定ファイルにジョブがありません" in listed
    assert "new: 設定なし / ロード済み" in listed
    assert invoke("sync").strip() == "削除: new"
    assert invoke("sync", "--dry-run").strip() == "変更はありません"


@pytest.mark.parametrize(
    ("command", "detail"),
    [
        ("list", "launchctl print gui/501 に失敗しました (終了コード 112)"),
        ("list", "'bad': サービスの登録元を確認できません"),
        ("sync", "'job' の create に失敗しました: launchctl bootstrap"),
        ("sync", "'old' の delete に失敗しました: bootout 後の停止確認が期限を超えました"),
    ],
)
def test_macos_cli_reports_adapter_failures(tmp_path, monkeypatch, macos_cli, command, detail):
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)  # Windows には無い
    path = write_config(tmp_path / "jobs.yaml", [make_job("job")])
    agents = LaunchAgents(tmp_path / "home")

    def fail(*args, **kwargs):
        raise LaunchAgentError(detail)

    monkeypatch.setattr(launchd, "LaunchAgents", lambda: agents)
    if command == "sync":
        monkeypatch.setattr(timer_cli, "sync_jobs", fail)
    else:
        monkeypatch.setattr(agents, "registrations", fail)
    result = runner.invoke(cli.app, ["timer", command, str(path)])
    assert result.exit_code == 1
    assert detail in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("command", ["sync", "list"])
def test_unsupported_os_rejects_scheduler_commands(tmp_path, monkeypatch, command):
    monkeypatch.setattr(sync_module, "system", lambda: "FreeBSD")
    path = write_config(tmp_path / "jobs.yaml", [])
    result = runner.invoke(cli.app, ["timer", command, str(path)])
    assert result.exit_code == 1
    assert "Windows・macOS・Linux" in result.stderr
    assert "FreeBSD" in result.stderr


@pytest.mark.parametrize(
    ("platform", "use_plist", "handle_sigterm"),
    [("Darwin", True, True), ("Darwin", False, False), ("Linux", False, False)],
)
def test_run_enables_sigterm_handling_only_for_launch_agent(
    tmp_path, monkeypatch, platform, use_plist, handle_sigterm
):
    monkeypatch.setattr(timer_cli, "system", lambda: platform)
    name = "-日本語 job"
    path = write_config(tmp_path / "jobs.yaml", [make_job(name, timeout_seconds=1)])
    job = load_config(path).jobs[0]
    argv = ["timer", "run", "--", str(path), name]
    if use_plist:
        plist = plistlib.loads(build_plist(job, path, tmp_path / "logs"))
        argv = plist["ProgramArguments"][4:]

    def run_command(argv, *, cwd, timeout_seconds, handle_sigterm, extra_path=()):
        assert argv == job.command
        assert cwd == tmp_path.resolve()
        assert timeout_seconds == 1
        return RunResult(returncode=7 if handle_sigterm else 0)

    monkeypatch.setattr(fire_module, "run_command", run_command)
    result = runner.invoke(cli.app, argv)
    assert result.exit_code == (7 if handle_sigterm else 0), result.output
    assert "--launch-agent" not in runner.invoke(cli.app, ["timer", "run", "--help"]).stdout


def run_history(path: Path) -> History:
    config = load_config(path)
    return History(config.history_dir, config.keep_runs)


@pytest.mark.parametrize(
    ("overrides", "outcome", "exit_code", "log"),
    [
        ({}, "success", 0, "configured"),
        (
            {"command": [sys.executable, "-c", "import sys; print('out'); sys.exit('err')"]},
            "failed",
            1,
            "err",
        ),
        (
            {
                "command": [
                    sys.executable,
                    "-c",
                    "import time; print('partial', flush=True); time.sleep(9)",
                ],
                "timeout_seconds": 1,
            },
            "timeout",
            124,
            "タイムアウト (job): 1 秒",
        ),
        ({"command": ["/missing/executable"]}, "launch_error", 1, "起動エラー (job)"),
    ],
)
def test_run_records_outcome_and_log(tmp_path, overrides, outcome, exit_code, log) -> None:
    path = write_config(tmp_path / "jobs.yaml", [make_job("job", **overrides)])
    result = runner.invoke(cli.app, ["timer", "run", str(path), "job"])
    assert result.exit_code == exit_code
    history = run_history(path)
    [run] = history.runs(limit=20)
    assert (run.job_name, run.source) == ("job", "manual")
    assert (run.outcome, run.exit_code) == (outcome, exit_code)
    assert run.finished_at >= run.started_at
    contents = history.log_path(run).read_text(encoding="utf-8")
    assert log in contents
    if outcome == "timeout":
        assert "partial" in contents


def test_run_records_stop_request_separately_from_failure(tmp_path, monkeypatch) -> None:
    path = write_config(tmp_path / "jobs.yaml", [make_job("job")])
    monkeypatch.setattr(
        fire_module, "run_command", lambda *args, **kwargs: RunResult(returncode=-15, stopped=True)
    )
    result = runner.invoke(cli.app, ["timer", "run", str(path), "job"])
    assert result.exit_code == 143
    assert [run.outcome for run in run_history(path).runs(limit=20)] == ["stopped"]


@pytest.mark.parametrize("marker", ["--launch-agent", "--scheduled", "environment"])
def test_run_records_scheduler_as_source_without_leaking_it_to_the_job(
    tmp_path, monkeypatch, marker
) -> None:
    script = "import os; print('AUTOMATION_TIMER_SCHEDULED' in os.environ)"
    path = write_config(
        tmp_path / "jobs.yaml", [make_job("job", command=[sys.executable, "-c", script])]
    )
    options = [marker]
    if marker == "environment":
        monkeypatch.setenv("AUTOMATION_TIMER_SCHEDULED", "1")
        options = []
    result = runner.invoke(cli.app, ["timer", "run", *options, "--", str(path), "job"])
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "False"
    assert [run.source for run in run_history(path).runs(limit=20)] == ["scheduler"]


@pytest.mark.parametrize("jobs", [[], [make_job("job", enabled=False)]])
def test_skipped_run_is_not_recorded(tmp_path, jobs) -> None:
    path = write_config(tmp_path / "jobs.yaml", jobs)
    assert runner.invoke(cli.app, ["timer", "run", str(path), "job"]).exit_code == 0
    assert not load_config(path).history_dir.exists()


@pytest.mark.parametrize("broken", ["directory", "database", "log"])
def test_history_failure_does_not_change_the_job_result(tmp_path, monkeypatch, broken) -> None:
    command = [sys.executable, "-c", "import sys; print('ran'); sys.exit(8)"]
    path = write_config(tmp_path / "jobs.yaml", [make_job("job", command=command)])
    directory = load_config(path).history_dir
    if broken == "directory":
        directory.write_text("file")
    elif broken == "database":
        directory.mkdir()
        (directory / "history.db").write_bytes(b"not a database" * 100)
    else:

        def fail(*args):
            raise OSError("disk full")

        monkeypatch.setattr(fire_module, "save_log", fail)
    result = runner.invoke(cli.app, ["timer", "run", str(path), "job"])
    assert result.exit_code == 8
    assert result.stdout.strip() == "ran"
    assert "実行履歴を書けません" in result.stderr
    if broken == "log":
        [run] = run_history(path).runs(limit=20)
        assert (run.outcome, run.exit_code, run.log_file) == ("failed", 8, None)


def test_history_shows_newest_first_in_local_time(tmp_path) -> None:
    path = write_config(tmp_path / "jobs.yaml", [make_job("job")])

    def invoke(*args):
        result = runner.invoke(cli.app, ["timer", "history", str(path), *args])
        assert result.exit_code == 0, result.output
        return result.stdout.splitlines()

    assert invoke() == ["履歴なし"]
    history = run_history(path)
    assert not history.directory.exists()

    started = datetime(2026, 12, 27, 5, 0, tzinfo=timezone.utc)
    finished = history.start("job", "scheduler", started)
    history.finish(finished, "failed", 2, has_log=True)
    history.start("removed", "manual", started)
    local = f"{started.astimezone():%Y-%m-%d %H:%M:%S}"
    newest, oldest = invoke()
    assert newest == f"{local} removed: 終了の記録なし（実行中か中断） / 手動"
    assert oldest.startswith(f"{local} job: 失敗 (終了コード 2) / ")
    assert oldest.endswith(f" 秒 / スケジューラー / ログ: {history.log_path(finished)}")
    assert invoke("job") == [oldest]
    assert invoke("--limit", "1") == [newest]
    assert invoke("unknown") == ["履歴なし"]


def test_history_reports_unreadable_database(tmp_path) -> None:
    path = write_config(tmp_path / "jobs.yaml", [make_job("job")])
    history = run_history(path)
    history.directory.mkdir()
    history.db_path.write_bytes(b"not a database" * 100)
    result = runner.invoke(cli.app, ["timer", "history", str(path)])
    assert result.exit_code == 1
    assert "エラー" in result.stderr


def test_list_shows_last_result_and_last_success(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sync_module, "system", lambda: "Windows")
    monkeypatch.setattr(schtasks, "list_registered_names", lambda: ["job"])
    jobs = [make_job("job"), make_job("failing"), make_job("new")]
    path = write_config(tmp_path / "jobs.yaml", jobs)

    def invoke():
        result = runner.invoke(cli.app, ["timer", "list", str(path)])
        assert result.exit_code == 0, result.output
        return result

    history = run_history(path)
    assert invoke().stdout.count("履歴なし") == 3
    assert not history.directory.exists()

    now = datetime.now(timezone.utc)
    history.finish(history.start("job", "manual", now), "success", 0, has_log=False)
    history.finish(history.start("job", "scheduler", now), "failed", 2, has_log=False)
    history.finish(history.start("failing", "scheduler", now), "timeout", 124, has_log=False)
    with sqlite3.connect(history.db_path) as conn:
        conn.execute(
            "UPDATE jobs SET last_success_at = ?", ((now - timedelta(days=3)).isoformat(),)
        )
    conn.close()
    job, failing, new = invoke().stdout.splitlines()
    assert job.startswith(
        "job: 有効 / 登録済み / schedule=interval / 最後の結果=失敗 (終了コード 2)"
    )
    assert "(3 日前、手動)" in job
    assert "最後の結果=タイムアウト (終了コード 124)" in failing
    assert failing.endswith("最後の成功=なし")
    assert new.endswith("履歴なし")

    history.db_path.write_bytes(b"not a database" * 100)
    broken = invoke()
    assert "実行履歴を読めません" in broken.stderr
    assert "job: 有効 / 登録済み / schedule=interval\n" in broken.stdout
