"""単一コマンド `agentflow` のエントリ（`[project.scripts] agentflow = "agentflow.cli:main"`）。

    agentflow <workflow> [args...]   ワークフローを起動する（引数はワークフローの main にそのまま渡す）
    agentflow list                   登録済みワークフローと説明
    agentflow runs list|show ...     実行記録を引く（agentflow.runs）
    agentflow help [<workflow>]      この説明、またはワークフローの --help
    agentflow --version              `agentflow <pyproject.toml の version>` を 1 行出す

サブコマンドは argparse のサブパーサにせず、第 1 引数で登録表（workflows/registry.py）を引いて残りを渡す。
各ワークフローの引数定義と --help をワークフローの中に閉じておくため。
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Sequence

from agentflow.common.cli import PROG
from agentflow.common.paths import AGENTFLOW_ROOT
from agentflow.workflows.registry import WORKFLOWS, load_main

USAGE = f"""usage: {PROG} <workflow> [args...]
       {PROG} list
       {PROG} runs list|show ...
       {PROG} help [<workflow>]
       {PROG} --version

ワークフロー一覧は `{PROG} list`、各ワークフローの引数は `{PROG} <workflow> --help`。"""


def tool_version() -> str:
    """pyproject.toml の version。editable インストールのメタデータは版上げ後に古いままなので使わない。"""
    data = tomllib.loads((AGENTFLOW_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"]).strip()


def format_list() -> str:
    width = max(map(len, WORKFLOWS))
    return "\n".join(
        f"{name.ljust(width)}  {entry.description}" for name, entry in sorted(WORKFLOWS.items())
    )


def _unknown(name: str) -> int:
    known = ", ".join(sorted(WORKFLOWS))
    print(f"{PROG}: 不明なワークフローです: {name!r}（登録済み: {known}）", file=sys.stderr)
    return 2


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
        if not rest:
            print(USAGE)
            return 0
        if rest[0] not in WORKFLOWS:
            return _unknown(rest[0])
        return load_main(rest[0])(["--help"])
    if name == "list":
        if rest:
            print(f"{PROG} list: 引数は取りません: {' '.join(rest)}", file=sys.stderr)
            return 2
        print(format_list())
        return 0
    if name == "runs":
        from agentflow import runs

        return runs.main(rest)
    if name not in WORKFLOWS:
        return _unknown(name)
    return load_main(name)(rest)


if __name__ == "__main__":
    raise SystemExit(main())
