"""設定 YAML のジョブを実行し、OS のスケジューラへ同期する CLI。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from platform import system

import typer
import yaml

from .config import Job, load_config
from .macos_launch_agent import LAUNCH_AGENT_OPTION, LaunchAgents
from .runner import resolve_argv, run_command
from .windows_task import create_or_update_task, delete_task, list_registered_names

app = typer.Typer(
    name="ai-schedule",
    help="設定YAMLのジョブを実行し、WindowsタスクスケジューラまたはmacOS LaunchAgentへ同期するCLI",
    no_args_is_help=True,
    add_completion=False,
)


def _scheduler_platform() -> str:
    platform = system()
    if platform not in ("Windows", "Darwin"):
        raise ValueError(f"sync と list の対応 OS は Windows と macOS です (現在: {platform})")
    return platform


def _sync_launch_agents(jobs: list[Job], config: Path, dry_run: bool) -> None:
    legacy_names = [repr(job.name) for job in jobs if job.enabled and job.command is None]
    if legacy_names:
        raise ValueError(
            f"{', '.join(legacy_names)}: macOS では script / args を command に移行してください "
            "(PowerShell を使う場合は pwsh の絶対パス、-File、スクリプトと引数を配列で指定)"
        )
    changes = LaunchAgents().sync(jobs, config, dry_run=dry_run)
    if not changes:
        typer.echo("変更はありません")
    prefix = "[dry-run] " if dry_run else ""
    actions = {"create": "作成", "update": "更新", "repair": "修復", "delete": "削除"}
    for change in changes:
        typer.echo(f"{prefix}{actions[change.action]}: {change.name}")


@app.command()
def sync(
    config: Path = typer.Argument(..., help="スケジュール設定YAMLのパス"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="実際には変更せず、実行予定の操作のみ表示する"
    ),
) -> None:
    """設定ファイルの内容を Windows タスクスケジューラまたは macOS LaunchAgent に同期する。"""
    try:
        platform = _scheduler_platform()
        config = config.resolve()
        schedule_config = load_config(config)
        if platform == "Darwin":
            _sync_launch_agents(schedule_config.jobs, config, dry_run)
            return
        existing = set(list_registered_names())
    except Exception as exc:  # noqa: BLE001 - CLIとしてエラー内容をそのまま伝える
        typer.secho(f"エラー: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    desired = {job.name: job for job in schedule_config.jobs if job.enabled}
    to_delete = sorted(existing - desired.keys())

    for job in desired.values():
        action = "更新" if job.name in existing else "作成"
        if dry_run:
            typer.echo(f"[dry-run] {action}: {job.name}")
            continue
        try:
            create_or_update_task(job, config)
            typer.echo(f"{action}: {job.name}")
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"エラー ({job.name}): {exc}", fg=typer.colors.RED, err=True)

    for name in to_delete:
        if dry_run:
            typer.echo(f"[dry-run] 削除: {name}")
            continue
        try:
            delete_task(name)
            typer.echo(f"削除: {name}")
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"エラー ({name}): {exc}", fg=typer.colors.RED, err=True)

    if not desired and not to_delete:
        typer.echo("変更はありません")


@app.command()
def run(
    config: Path = typer.Argument(..., help="スケジュール設定YAMLのパス"),
    job_name: str = typer.Argument(..., help="実行するジョブ名"),
    launch_agent: bool = typer.Option(False, LAUNCH_AGENT_OPTION, hidden=True),
) -> None:
    """有効なジョブを設定ファイルから読み込んで1回実行する。"""
    started_at = datetime.now(timezone.utc).isoformat()
    try:
        config = config.resolve()
        schedule_config = load_config(config)
        job = next((job for job in schedule_config.jobs if job.name == job_name), None)
        if job is None or not job.enabled:
            typer.echo(f"実行をスキップしました ({job_name}): 無効または設定なし")
            return
        cwd = None
        if job.command is None:
            argv = job.powershell_argv()
        else:
            argv = resolve_argv(job.command, {"job_name": job.name, "started_at": started_at})
            cwd = (config.parent / (job.cwd or Path("."))).resolve()
            executable = Path(argv[0])
            if executable.name != argv[0]:
                argv[0] = str(cwd / executable)
        result = run_command(
            argv,
            cwd=cwd,
            timeout_seconds=job.timeout_seconds,
            handle_sigterm=launch_agent and system() == "Darwin",
        )
    except (OSError, ValueError, yaml.YAMLError) as exc:
        typer.echo(f"エラー ({config}): {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if result.stdout and sys.stdout is not None:
        sys.stdout.buffer.write(result.stdout)
        sys.stdout.buffer.flush()
    if result.stderr and sys.stderr is not None:
        sys.stderr.buffer.write(result.stderr)
        sys.stderr.buffer.flush()
    if result.launch_error is not None:
        typer.echo(f"起動エラー ({job_name}): {result.launch_error}", err=True)
        raise typer.Exit(code=1)
    if result.timed_out:
        typer.echo(f"タイムアウト ({job_name}): {job.timeout_seconds:g} 秒", err=True)
        raise typer.Exit(code=124)
    if result.returncode:
        code = result.returncode
        raise typer.Exit(code=128 - code if code < 0 else code)


@app.command("list")
def list_jobs(
    config: Path = typer.Argument(..., help="スケジュール設定YAMLのパス"),
) -> None:
    """設定ファイルのジョブ一覧と、Windows または macOS での登録状況を表示する。"""
    try:
        platform = _scheduler_platform()
        schedule_config = load_config(config)
        if platform == "Darwin":
            states = {"loaded": "ロード済み", "unloaded": "未ロード"}
            existing = {
                name: states[state] for name, state in LaunchAgents().registrations().items()
            }
        else:
            existing = dict.fromkeys(list_registered_names(), "登録済み")
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"エラー: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    if not schedule_config.jobs:
        typer.echo("設定ファイルにジョブがありません")

    for job in schedule_config.jobs:
        state = "有効" if job.enabled else "無効"
        registered = existing.get(job.name, "未登録")
        migration = ""
        if platform == "Darwin" and job.enabled and job.command is None:
            migration = " / command への移行が必要"
        typer.echo(f"{job.name}: {state} / {registered} / schedule={job.schedule.type}{migration}")

    orphans = sorted(existing.keys() - {job.name for job in schedule_config.jobs})
    for name in orphans:
        typer.echo(f"{name}: 設定なし / {existing[name]} (sync実行で削除されます)")


@app.command()
def help(ctx: typer.Context) -> None:
    """コマンド一覧とヘルプを表示する。"""
    typer.echo(ctx.parent.get_help())


def main() -> None:
    app()


if __name__ == "__main__":
    main()
