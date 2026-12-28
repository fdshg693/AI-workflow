"""``automation`` のエントリポイント。トリガーごとのサブコマンドを束ね、設定を作る ``init`` を足す。"""

from __future__ import annotations

from pathlib import Path

import typer

from .setup import init as create_config
from .triggers.github_issue.cli import app as issue_app
from .triggers.timer.cli import app as timer_app

app = typer.Typer(
    name="automation",
    help="トリガーを契機に、設定したコマンドを共通ランナーで実行する",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(timer_app, name="timer")
app.add_typer(issue_app, name="issue")


@app.command()
def init(
    directory: Path | None = typer.Argument(
        None, help="設定を置くフォルダ（省略時は ~/.config/automation）", show_default=False
    ),
) -> None:
    """時刻トリガーの設定 timer.yaml を見本から作る。登録（timer sync）はしない。"""
    try:
        path, others = create_config(directory)
    except OSError as exc:
        typer.secho(f"エラー: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"設定を作りました: {path}")
    for other in others:
        typer.echo(
            f"注意: ほかにも timer.yaml があります: {other}\n"
            "timer sync は、渡した YAML に無いジョブの登録を消します。同期に使う YAML は端末に 1 つだけにしてください"
        )


@app.command()
def help(ctx: typer.Context) -> None:
    """コマンド一覧とヘルプを表示する。"""
    typer.echo(ctx.parent.get_help())


def main() -> None:
    app()


if __name__ == "__main__":
    main()
