"""``automation timer`` の sync / list / run / history。引数の処理と表示だけを持つ。"""

from __future__ import annotations

import os
from datetime import datetime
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
from .history import HISTORY_ERRORS, History, JobSummary, Run
from .notify import notify
from .sync import scheduler_backend, sync as sync_jobs

app = typer.Typer(
    help="設定YAMLの時刻ジョブを実行し、Windowsタスクスケジューラ・macOS LaunchAgent・Linux systemd --user タイマーへ同期する",
    no_args_is_help=True,
)

_ACTIONS = {"create": "作成", "update": "更新", "repair": "修復", "delete": "削除"}
_STATUSES = {"loaded": "ロード済み", "unloaded": "未ロード", "registered": "登録済み"}
_OUTCOMES = {
    "success": "成功",
    "failed": "失敗",
    "timeout": "タイムアウト",
    "launch_error": "起動エラー",
    "stopped": "停止",
}
_SOURCES = {"scheduler": "スケジューラー", "manual": "手動"}


def _fail(exc: Exception) -> typer.Exit:
    typer.secho(f"エラー: {exc}", fg=typer.colors.RED, err=True)
    return typer.Exit(code=1)


def _local(time: datetime) -> str:
    return f"{time.astimezone():%Y-%m-%d %H:%M:%S}"


def _outcome(run: Run) -> str:
    if run.finished_at is None:
        return "終了の記録なし（実行中か中断）"
    return f"{_OUTCOMES[run.outcome]} (終了コード {run.exit_code})"


def _summary(summary: JobSummary | None) -> str:
    if summary is None:
        return "履歴なし"
    last = f"最後の結果={_outcome(summary.last_run)} {_local(summary.last_run.started_at)}"
    success_at = summary.last_success_at
    if success_at is None:
        return f"{last} / 最後の成功=なし"
    days = (datetime.now().date() - success_at.astimezone().date()).days
    ago = f"{days} 日前" if days > 0 else "今日"
    source = _SOURCES[summary.last_success_source]
    return f"{last} / 最後の成功={_local(success_at)} ({ago}、{source})"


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
    handle_sigterm = launch_agent and system() == "Darwin"
    try:
        fired = fire(
            config,
            job_name,
            source="scheduler" if launch_agent or scheduled or from_systemd else "manual",
            handle_sigterm=handle_sigterm,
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
    notify(fired, handle_sigterm=handle_sigterm)
    if fired.exit_code:
        raise typer.Exit(code=fired.exit_code)


@app.command("list")
def list_jobs(
    config: Path = typer.Argument(..., help="時刻トリガーの設定YAMLのパス"),
) -> None:
    """設定ファイルのジョブ一覧と、Windows・macOS・Linux での登録状況、最後の結果を表示する。"""
    try:
        backend = scheduler_backend()
        settings = load_config(config)
        jobs = settings.jobs
        existing = {
            name: _STATUSES[registered.status]
            for name, registered in backend.registrations().items()
        }
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc

    summaries = None
    try:
        summaries = History(settings.history_dir, settings.keep_runs).summaries()
    except HISTORY_ERRORS as exc:
        typer.secho(
            f"警告: 実行履歴を読めません ({settings.history_dir}): {exc}",
            fg=typer.colors.YELLOW,
            err=True,
        )

    if not jobs:
        typer.echo("設定ファイルにジョブがありません")
    for job in jobs:
        state = "有効" if job.enabled else "無効"
        registered = existing.get(job.name, "未登録")
        line = f"{job.name}: {state} / {registered} / schedule={job.schedule.type}"
        if summaries is not None:
            line += f" / {_summary(summaries.get(job.name))}"
        typer.echo(line)

    orphans = sorted(existing.keys() - {job.name for job in jobs})
    for name in orphans:
        typer.echo(f"{name}: 設定なし / {existing[name]} (sync実行で削除されます)")


@app.command("history")
def show_history(
    config: Path = typer.Argument(..., help="時刻トリガーの設定YAMLのパス"),
    job_name: str | None = typer.Argument(None, help="表示するジョブ名（省略時は全ジョブ）"),
    limit: int = typer.Option(20, "--limit", min=1, help="表示する件数"),
) -> None:
    """実行の記録を新しい順に、この端末のローカル時刻で表示する。"""
    try:
        settings = load_config(config)
        history = History(settings.history_dir, settings.keep_runs)
        runs = history.runs(job_name, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise _fail(exc) from exc

    if not runs:
        typer.echo("履歴なし")
    for run in runs:
        fields = [f"{_local(run.started_at)} {run.job_name}: {_outcome(run)}"]
        if run.finished_at is not None:
            fields.append(f"{(run.finished_at - run.started_at).total_seconds():.1f} 秒")
        fields.append(_SOURCES[run.source])
        if run.finished_at is not None and run.log_file is not None:
            fields.append(f"ログ: {history.log_path(run)}")
        typer.echo(" / ".join(fields))
