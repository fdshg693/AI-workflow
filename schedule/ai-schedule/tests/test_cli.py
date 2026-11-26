from __future__ import annotations

import json
import os
import plistlib
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from ai_schedule import cli
from ai_schedule.macos_launch_agent import LaunchAgentError, LaunchAgents, agent_label, build_plist
from ai_schedule.runner import RunResult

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


def make_legacy_job(name: str, *, enabled: bool = True) -> dict:
    return {
        "name": name,
        "enabled": enabled,
        "script": "legacy.ps1",
        "args": ["-Name", "old value"],
        "schedule": {"type": "interval", "minutes": 10},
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
    monkeypatch.setattr(cli, "system", lambda: "Windows")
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


@pytest.mark.parametrize("failed_action", ["/Query", "/Create"])
def test_windows_sync_preserves_actions_and_failure_codes(tmp_path, monkeypatch, failed_action):
    monkeypatch.setattr(cli, "system", lambda: "Windows")
    path = write_config(tmp_path / "jobs.yaml", [make_legacy_job("old"), make_job("new")])
    calls = []

    def schtasks(args, **kwargs):
        calls.append(args)
        failed = args[1] == failed_action and (failed_action == "/Query" or args[3].endswith("old"))
        return subprocess.CompletedProcess(args, int(failed), "", "task error" if failed else "")

    monkeypatch.setattr(subprocess, "run", schtasks)
    result = runner.invoke(cli.app, ["sync", str(path)])
    assert "task error" in result.stderr
    assert calls[0] == ["schtasks", "/Query", "/FO", "CSV", "/NH"]
    if failed_action == "/Query":
        assert result.exit_code == 1
        assert len(calls) == 1
    else:
        assert result.exit_code == 0
        assert calls[1][1:5] == ["/Create", "/TN", r"\AI-Schedule\old", "/TR"]
        assert calls[1][5].startswith("powershell")
        assert '-File legacy.ps1 -Name "old value"' in calls[1][5]
        assert calls[2][1:5] == ["/Create", "/TN", r"\AI-Schedule\new", "/TR"]
        assert "ai_schedule.cli run --" in calls[2][5]
        assert "作成: new" in result.stdout


@pytest.fixture
def macos_cli(monkeypatch):
    monkeypatch.setattr(cli, "system", lambda: "Darwin")

    def unexpected_windows_query():
        pytest.fail("macOS で Windows タスクを照会しました")

    monkeypatch.setattr(cli, "list_registered_names", unexpected_windows_query)


@pytest.mark.skipif(os.name != "posix", reason="the LaunchAgent adapter uses POSIX files")
def test_macos_cli_sync_and_list_lifecycle(tmp_path, monkeypatch, macos_cli):
    home = tmp_path / "home"
    agents = LaunchAgents(home)
    monkeypatch.setattr(cli, "LaunchAgents", lambda: agents)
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
        result = runner.invoke(cli.app, [command, str(path), *options])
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

    write_config(path, [make_legacy_job("old", enabled=False), make_job("new")])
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


def test_macos_cli_requires_migration_only_for_enabled_legacy_jobs(
    tmp_path, monkeypatch, macos_cli
):
    path = write_config(
        tmp_path / "jobs.yaml",
        [
            make_job("modern"),
            make_legacy_job("one"),
            make_legacy_job("two"),
            make_legacy_job("off", enabled=False),
        ],
    )

    def unexpected_sync():
        pytest.fail("旧形式の検証前に LaunchAgent の操作を開始しました")

    monkeypatch.setattr(cli, "LaunchAgents", unexpected_sync)
    for options in ([], ["--dry-run"]):
        result = runner.invoke(cli.app, ["sync", str(path), *options])
        assert result.exit_code == 1
        assert all(part in result.stderr for part in ("'one'", "'two'", "command", "pwsh", "-File"))
        assert "'off'" not in result.stderr

    agents = LaunchAgents(tmp_path / "home")
    monkeypatch.setattr(cli, "LaunchAgents", lambda: agents)
    monkeypatch.setattr(agents, "registrations", lambda: {})
    result = runner.invoke(cli.app, ["list", str(path)])
    assert result.exit_code == 0
    assert result.stdout.count("command への移行が必要") == 2
    assert "off: 無効 / 未登録 / schedule=interval\n" in result.stdout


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
    path = write_config(tmp_path / "jobs.yaml", [make_job("job")])
    agents = LaunchAgents(tmp_path / "home")

    def fail(*args, **kwargs):
        raise LaunchAgentError(detail)

    monkeypatch.setattr(cli, "LaunchAgents", lambda: agents)
    monkeypatch.setattr(agents, "sync" if command == "sync" else "registrations", fail)
    result = runner.invoke(cli.app, [command, str(path)])
    assert result.exit_code == 1
    assert detail in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("command", ["sync", "list"])
def test_unsupported_os_rejects_scheduler_commands(tmp_path, monkeypatch, command):
    monkeypatch.setattr(cli, "system", lambda: "Linux")
    path = write_config(tmp_path / "jobs.yaml", [])
    result = runner.invoke(cli.app, [command, str(path)])
    assert result.exit_code == 1
    assert "Windows と macOS" in result.stderr
    assert "Linux" in result.stderr


@pytest.mark.parametrize(
    ("platform", "use_plist", "handle_sigterm"),
    [("Darwin", True, True), ("Darwin", False, False), ("Linux", False, False)],
)
def test_run_enables_sigterm_handling_only_for_launch_agent(
    tmp_path, monkeypatch, platform, use_plist, handle_sigterm
):
    monkeypatch.setattr(cli, "system", lambda: platform)
    name = "-日本語 job"
    path = write_config(tmp_path / "jobs.yaml", [make_job(name, timeout_seconds=1)])
    job = cli.load_config(path).jobs[0]
    argv = ["run", "--", str(path), name]
    if use_plist:
        plist = plistlib.loads(build_plist(job, path, tmp_path / "logs"))
        argv = plist["ProgramArguments"][4:]

    def run_command(argv, *, cwd, timeout_seconds, handle_sigterm):
        assert argv == job.command
        assert cwd == tmp_path.resolve()
        assert timeout_seconds == 1
        return RunResult(returncode=7 if handle_sigterm else 0)

    monkeypatch.setattr(cli, "run_command", run_command)
    result = runner.invoke(cli.app, argv)
    assert result.exit_code == (7 if handle_sigterm else 0), result.output
    assert "--launch-agent" not in runner.invoke(cli.app, ["run", "--help"]).stdout
