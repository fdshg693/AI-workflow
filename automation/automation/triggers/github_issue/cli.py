"""``automation issue`` の poll（下見を含む） / attempts list・show・reset。引数の処理と表示だけを持つ。"""

from __future__ import annotations

import logging
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import typer
import yaml

from .attempts import AttemptStore, read_attempts
from .config import GithubIssueConfig, load_config
from .github import GitHubError
from .poll import Preview, preview
from .poll import poll as poll_once

app = typer.Typer(
    help="GitHub ISSUE のラベルを検知し、認可された ISSUE に設定したコマンドを 1 回だけ起動する",
    no_args_is_help=True,
)
attempts_app = typer.Typer(help="ISSUE の試行記録を一覧・表示・リセットする", no_args_is_help=True)
app.add_typer(attempts_app, name="attempts")


def _fail(exc: Exception) -> typer.Exit:
    typer.secho(f"エラー: {exc}", fg=typer.colors.RED, err=True)
    return typer.Exit(code=1)


def _open_store(config: Path) -> AttemptStore:
    return AttemptStore(load_config(config).state_db_path)


def _local(time: str) -> str:
    return f"{datetime.fromisoformat(time).astimezone():%Y-%m-%d %H:%M:%S}"


def _outcome(attempt: dict) -> str:
    if attempt["finished_at"] is None:
        return "終了の記録なし（実行中か中断）"
    return f"{'成功' if attempt['success'] else '失敗'} / {attempt['detail']}"


def _preview_line(loaded: GithubIssueConfig, item: Preview) -> str:
    target = f"#{item.issue_number} (label={item.label})"
    if item.outcome == "launch":
        return f"[dry-run] 起動する: {target}"
    reasons = {
        "unauthorized": f"未認可（ラベルを付けた人: {item.actor or '不明'}）",
        "attempted": "試行済み",
        "limit": f"1 周期の上限（{loaded.max_issues_per_cycle} 件）に達したため次回以降",
    }
    return f"[dry-run] 飛ばす: {target} {reasons[item.outcome]}"


def _dry_run(config: Path) -> None:
    launches = skips = 0
    try:
        loaded = load_config(config)
        for item in preview(loaded):
            if item.outcome == "invalid":
                typer.echo(
                    f"警告: 不正な ISSUE 番号を含む検索結果をスキップします (label={item.label})",
                    err=True,
                )
                continue
            if item.outcome == "launch":
                launches += 1
            else:
                skips += 1
            typer.echo(_preview_line(loaded, item))
    except (OSError, ValueError, yaml.YAMLError, GitHubError, sqlite3.Error) as exc:
        raise _fail(exc) from exc
    typer.echo(f"[dry-run] 起動する {launches} 件 / 飛ばす {skips} 件（ラベルごと）")


@app.command()
def poll(
    config: Path = typer.Option(..., "--config", help="ISSUE トリガーの設定YAMLのパス"),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="起動する ISSUE と飛ばす ISSUE を理由つきで表示するだけ（起動も記録もしない）",
    ),
) -> None:
    """1 周期分だけ ISSUE を検知し、認可された未試行の ISSUE のコマンドを起動して終了する。"""
    if dry_run:
        _dry_run(config)
        return
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
    )
    try:
        loaded = load_config(config)
        store = AttemptStore(loaded.state_db_path)
        poll_once(loaded, store, base_dir=config.resolve().parent)
    except (OSError, ValueError, yaml.YAMLError, GitHubError) as exc:
        raise _fail(exc) from exc


@attempts_app.command("list")
def list_attempts(
    config: Path = typer.Option(..., "--config", help="ISSUE トリガーの設定YAMLのパス"),
) -> None:
    """試行の記録を新しい順に、この端末のローカル時刻で表示する（フォルダや DB は作らない）。"""
    try:
        attempts = read_attempts(load_config(config).state_db_path)
    except (OSError, ValueError, yaml.YAMLError, sqlite3.Error) as exc:
        raise _fail(exc) from exc
    if not attempts:
        typer.echo("試行記録はありません")
    for attempt in attempts:
        typer.echo(
            f"{_local(attempt['started_at'])} #{attempt['issue_number']}: {_outcome(attempt)}"
        )


@attempts_app.command("show")
def show_attempt(
    config: Path = typer.Option(..., "--config", help="ISSUE トリガーの設定YAMLのパス"),
    issue_number: int = typer.Argument(..., help="表示する ISSUE 番号"),
) -> None:
    """指定 ISSUE の試行記録を表示する（ログファイルのパスを含む。読み取り専用）。"""
    try:
        attempt = _open_store(config).get_attempt(issue_number)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise _fail(exc) from exc
    if attempt is None:
        typer.echo(f"issue #{issue_number}: 試行記録は見つかりませんでした")
        return
    for key, value in attempt.items():
        typer.echo(f"{key}: {value}")


@attempts_app.command("reset")
def reset_attempt(
    config: Path = typer.Option(..., "--config", help="ISSUE トリガーの設定YAMLのパス"),
    issue_number: int = typer.Argument(..., help="試行記録を削除する ISSUE 番号"),
) -> None:
    """指定 ISSUE の試行記録を削除し、次回の周期で再試行できるようにする。"""
    try:
        removed = _open_store(config).reset(issue_number)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise _fail(exc) from exc
    if removed:
        typer.echo(f"issue #{issue_number}: 試行記録を削除しました（次回の周期で再試行されます）")
    else:
        typer.echo(f"issue #{issue_number}: 試行記録は見つかりませんでした")
