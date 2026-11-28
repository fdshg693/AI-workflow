"""``automation`` のエントリポイント。トリガーごとのサブコマンドを束ねるだけ。"""

from __future__ import annotations

import typer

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
def help(ctx: typer.Context) -> None:
    """コマンド一覧とヘルプを表示する。"""
    typer.echo(ctx.parent.get_help())


def main() -> None:
    app()


if __name__ == "__main__":
    main()
