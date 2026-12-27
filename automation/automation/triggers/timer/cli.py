"""``automation timer`` の sync / list / run。引数の処理と表示だけを持つ。"""

from __future__ import annotations

import os
from pathlib import Path
from platform import system

import typer
import yaml

from ...runner import relay
from .backends.launchd import LAUNCH_AGENT_OPTION
from .backends.schtasks import SCHEDULED_OPTION
from .backends.systemd import SCHEDULED_ENV
from .config import load_config
from .fire import fire
from .sync import scheduler_backend, sync as sync_jobs

app = typer.Typer(
    help="設定YAMLの時刻ジョブを実行し、Windowsタスクスケジューラ・macOS LaunchAgent・Linux systemd --user タイマーへ同期する",
    no_args_is_help=True,
)

_ACTIONS = {"create": "作成", "update": "更新", "repair": "修復", "delete": "削除"}
_STATUSES = {"loaded": "ロード済み", "unloaded": "未ロード", "registered": "登録済み"}


def _fail(exc: Exception) -> typer.Exit:
    typer.secho(f"エラー: {exc}", fg=typer.colors.RED, err=True)
    return typer.Exit(code=1)


@app.command()
def sync(
    config: Path = typer.Argument(..., help="時刻トリガーの設定YAMLのパス"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="実際には変更せず、実行予定の操作のみ表示する"
    ),
) -> None:
    """設定ファイルの内容を Windows タスクスケジューラ・macOS LaunchAgent・Linux の systemd --user タイマーに同期する。"""
    try:
        backend = scheduler_backend()
        config = config.resolve()
        outcomes = sync_jobs(backend, load_config(config).jobs, config, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001 - CLIとしてエラー内容をそのまま伝える
        raise _fail(exc) from exc

    if not outcomes:
        typer.echo("変更はありません")
    prefix = "[dry-run] " if dry_run else ""
    for outcome in outcomes:
        name = outcome.change.name
        if outcome.error is None:
            typer.echo(f"{prefix}{_ACTIONS[outcome.change.action]}: {name}")
        else:
            typer.secho(f"エラー ({name}): {outcome.error}", fg=typer.colors.RED, err=True)


@app.command()
def run(
    config: Path = typer.Argument(..., help="時刻トリガーの設定YAMLのパス"),
    job_name: str = typer.Argument(..., help="実行するジョブ名"),
    launch_agent: bool = typer.Option(False, LAUNCH_AGENT_OPTION, hidden=True),
    scheduled: bool = typer.Option(False, SCHEDULED_OPTION, hidden=True),
) -> None:
    """有効なジョブを設定ファイルから読み込んで1回実行する。"""
    # 子に引き継ぐと、ジョブの中から呼んだ timer run までスケジューラーの起動と記録される。
    from_systemd = os.environ.pop(SCHEDULED_ENV, None) is not None
    try:
        fired = fire(
            config,
            job_name,
            source="scheduler" if launch_agent or scheduled or from_systemd else "manual",
            handle_sigterm=launch_agent and system() == "Darwin",
        )
    except (OSError, ValueError, yaml.YAMLError) as exc:
        typer.echo(f"エラー ({config.resolve()}): {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if fired is None:
        typer.echo(f"実行をスキップしました ({job_name}): 無効または設定なし")
        return

    relay(fired.result)
    if fired.detail:
        typer.echo(fired.detail, err=True)
    if fired.exit_code:
        raise typer.Exit(code=fired.exit_code)


@app.command("list")
def list_jobs(
    config: Path = typer.Argument(..., help="時刻トリガーの設定YAMLのパス"),
) -> None:
    """設定ファイルのジョブ一覧と、Windows・macOS・Linux での登録状況を表示する。"""
    try:
        backend = scheduler_backend()
        jobs = load_config(config).jobs
        existing = {
            name: _STATUSES[registered.status]
            for name, registered in backend.registrations().items()
        }
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc

    if not jobs:
        typer.echo("設定ファイルにジョブがありません")
    for job in jobs:
        state = "有効" if job.enabled else "無効"
        registered = existing.get(job.name, "未登録")
        typer.echo(f"{job.name}: {state} / {registered} / schedule={job.schedule.type}")

    orphans = sorted(existing.keys() - {job.name for job in jobs})
    for name in orphans:
        typer.echo(f"{name}: 設定なし / {existing[name]} (sync実行で削除されます)")
