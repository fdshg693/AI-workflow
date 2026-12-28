"""``automation issue`` の poll / attempts list・show・reset。引数の処理と表示だけを持つ。"""

from __future__ import annotations

import logging
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import typer
import yaml

from .attempts import AttemptStore, read_attempts
from .config import load_config
from .github import GitHubError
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


@app.command()
def poll(
    config: Path = typer.Option(..., "--config", help="ISSUE トリガーの設定YAMLのパス"),
) -> None:
    """1 周期分だけ ISSUE を検知し、認可された未試行の ISSUE のコマンドを起動して終了する。"""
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
