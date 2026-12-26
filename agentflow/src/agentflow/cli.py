"""単一コマンド `agentflow` のエントリ（`[project.scripts] agentflow = "agentflow.cli:main"`）。

    agentflow <workflow> [args...]   ワークフローを起動する（引数はワークフローの main にそのまま渡す）
    agentflow list                   登録済みワークフローと説明
    agentflow runs list|show ...     実行記録を引く（agentflow.runs）
    agentflow help [<workflow>]      この説明、またはワークフローの --help
    agentflow --version              `agentflow <pyproject.toml の version>` を 1 行出す

サブコマンドは argparse のサブパーサにせず、第 1 引数でインストール済みのワークフロー（common/workflow_registry.py）を引いて残りを渡す。
各ワークフローの引数定義と --help をワークフローの中に閉じておくため。
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Sequence

from agentflow.common.cli import PROG, stale_install_hint
from agentflow.common.paths import AGENTFLOW_ROOT
from agentflow.common.workflow_registry import (
    WorkflowLoadError,
    discover,
    load_entry,
    load_main,
)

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


def _print_list() -> int:
    """一覧を出す。宣言を読めないものも行を出し、終了コードを 1 にする。"""
    points = discover()
    width = max(map(len, points), default=0)
    broken = not points
    for name, point in points.items():
        try:
            description = load_entry(point).description
        except WorkflowLoadError as exc:
            broken = True
            description = f"（使えません）{exc}"
        print(f"{name.ljust(width)}  {description}")
    if broken:
        if not points:
            print(f"{PROG}: 登録されたワークフローがありません", file=sys.stderr)
        print(stale_install_hint(), file=sys.stderr)
    return int(broken)


def _run_workflow(name: str, argv: list[str]) -> int:
    points = discover()
    if name not in points:
        known = ", ".join(points) or "なし"
        print(
            f"{PROG}: 不明なワークフローです: {name!r}（登録済み: {known}）\n{stale_install_hint()}",
            file=sys.stderr,
        )
        return 2
    try:
        entry = load_entry(points[name])
    except WorkflowLoadError as exc:
        print(f"{PROG}: {exc}\n{stale_install_hint()}", file=sys.stderr)
        return 1
    return load_main(entry)(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(USAGE, file=sys.stderr)
        return 2
    if args == ["--version"]:
        print(f"{PROG} {tool_version()}")
        return 0
    name, rest = args[0], args[1:]
    if name in ("help", "-h", "--help") and not rest:
        print(USAGE)
        return 0
    if name == "runs":
        from agentflow import runs

        return runs.main(rest)
    if name == "list" and rest:
        print(f"{PROG} list: 引数は取りません: {' '.join(rest)}", file=sys.stderr)
        return 2
    try:
        if name == "list":
            return _print_list()
        if name in ("help", "-h", "--help"):
            return _run_workflow(rest[0], ["--help"])
        return _run_workflow(name, rest)
    except WorkflowLoadError as exc:  # 予約語・二重の登録（discover）
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
