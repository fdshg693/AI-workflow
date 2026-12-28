"""単一コマンド `agentflow-workflows` のエントリ（`[project.scripts]`）。

    agentflow-workflows <workflow> [args...]   ワークフローを起動する（引数はワークフローの main にそのまま渡す）
    agentflow-workflows list                   ワークフローと説明
    agentflow-workflows runs list|show ...     実行記録を引く（runs.py）
    agentflow-workflows asks wait|answer|list|reply ...
                                               実行中のエージェントの質問を待つ・答える（asks.py）
    agentflow-workflows help [<workflow>]      この説明、またはワークフローの --help
    agentflow-workflows --version              `agentflow-workflows <pyproject.toml の version>` を 1 行出す

サブコマンドは argparse のサブパーサにせず、第 1 引数で entries.py の一覧を引いて残りを渡す。
各ワークフローの引数定義と --help をワークフローの中に閉じておくため。
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Sequence

from agentflow_workflows.command import PACKAGE_ROOT, PROG
from agentflow_workflows.entries import WORKFLOWS

# サブコマンドとして先に使っている名前。ワークフロー名に使えない。
RESERVED_NAMES = frozenset({"list", "runs", "asks", "help"})

USAGE = f"""usage: {PROG} <workflow> [args...]
       {PROG} list
       {PROG} runs list|show ...
       {PROG} asks wait|answer|list|reply ...
       {PROG} help [<workflow>]
       {PROG} --version

ワークフロー一覧は `{PROG} list`、各ワークフローの引数は `{PROG} <workflow> --help`。"""


def tool_version() -> str:
    """pyproject.toml の version。editable インストールのメタデータは版上げ後に古いままなので使わない。"""
    data = tomllib.loads((PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"]).strip()


def _print_list() -> int:
    width = max(map(len, WORKFLOWS))
    for name, entry in WORKFLOWS.items():
        print(f"{name.ljust(width)}  {entry.description}")
    return 0


def _run_workflow(name: str, argv: list[str]) -> int:
    if name not in WORKFLOWS:
        print(
            f"{PROG}: 不明なワークフローです: {name!r}（使えるもの: {', '.join(WORKFLOWS)}）",
            file=sys.stderr,
        )
        return 2
    try:
        return WORKFLOWS[name].load_main()(argv)
    except KeyboardInterrupt:
        print("\nCtrl+C で止めました。", file=sys.stderr)
        return 130


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(USAGE, file=sys.stderr)
        return 2
    if args == ["--version"]:
        print(f"{PROG} {tool_version()}")
        return 0
    name, rest = args[0], args[1:]
    if name in ("help", "-h", "--help"):
        if rest:
            return _run_workflow(rest[0], ["--help"])
        print(USAGE)
        return 0
    if name == "runs":
        from agentflow_workflows import runs

        return runs.main(rest)
    if name == "asks":
        from agentflow_workflows import asks

        return asks.main(rest)
    if name == "list":
        if rest:
            print(f"{PROG} list: 引数は取りません: {' '.join(rest)}", file=sys.stderr)
            return 2
        return _print_list()
    return _run_workflow(name, rest)


if __name__ == "__main__":
    raise SystemExit(main())
