"""``agentflow-workflows auto_refactor``（アンブレラでは ``just auto-refactor``）。

``run``・``resume``・``trial`` だけが AI を呼ぶ。ほかはクローンの管理と機械判定。
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import posixpath
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from agentflow_workflows.auto_refactor import candidates, ledger, measure, testing, trial
from agentflow_workflows.auto_refactor.campaign import Campaign
from agentflow_workflows.auto_refactor.config import (
    PROJECT_DIR,
    ConfigError,
    Spec,
    load_gate,
    load_scope,
    plan_warnings,
)
from agentflow_workflows.auto_refactor.gate import Gate, GateResult
from agentflow_workflows.auto_refactor.proc import ProcError
from agentflow_workflows.auto_refactor.settings import Settings, load_settings
from agentflow_workflows.auto_refactor.state import Focus, Store
from agentflow_workflows.auto_refactor.workspace import (
    DEFAULT_HOME,
    UMBRELLA,
    Workspace,
    WorkspaceError,
    create,
    not_included,
    open_workspace,
    remove,
    resolve_home,
    submodules,
    unlock,
)
from agentflow_workflows.command import PROG

# workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/ から 5 つ上
UMBRELLA_ROOT = PROJECT_DIR.parents[4]
DEFAULT_EVIDENCE = UMBRELLA_ROOT / "temp" / "auto-refactor"

_NORMAL_ENDS = ("max_cycles", "max_cost", "max_minutes", "no_candidates")
_NEEDS_COVERAGE = ("run", "resume", "trial", "gate")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{PROG} auto_refactor", description=__doc__)
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME, help="作業用クローンの置き場")
    parser.add_argument(
        "--evidence", type=Path, default=DEFAULT_EVIDENCE, help="キャンペーンの証跡の置き場"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    for name, text in (
        ("run", "クローンを作り、候補選びから採否・レポートまでを無人で進める（課金を伴う）"),
        ("resume", "止まったキャンペーンを、最後に採用した状態から続ける（課金を伴う）"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("id")
        command.add_argument("--config", type=Path, help="設定（既定は config.toml）")
        command.add_argument("--max-cycles", type=int, help="サイクル数の上限（合計）")
        command.add_argument("--max-cost", type=float, help="費用の上限（合計、USD）")
        command.add_argument("--max-minutes", type=float, help="経過時間の上限（合計、分）")
        if name == "run":
            command.add_argument("--origin", type=Path, default=UMBRELLA_ROOT, help="クローン元")
            command.add_argument(
                "--package",
                action="append",
                default=[],
                metavar="PATH",
                help="候補を選ぶパッケージ（繰り返せる。省くと全体から選ぶ）",
            )
            command.add_argument(
                "--function",
                default="",
                metavar="PATH::NAME",
                help="この関数への指摘だけを 1 回扱う（メソッドは PATH::クラス.メソッド）",
            )
            command.add_argument(
                "--problem",
                type=Path,
                metavar="FILE",
                help="直したい問題の説明文のファイル（--package を 1 つ添える）",
            )
    share = commands.add_parser(
        "share-decisions", help="見送り・破棄の判断を decisions.jsonl に写し、次からも効かせる"
    )
    share.add_argument("id")
    share.add_argument(
        "--exclude",
        type=int,
        nargs="+",
        default=[],
        metavar="N",
        help="引き継がないサイクルの番号（候補ではなく、仕組みや実装のせいで破棄したもの）",
    )

    tried = commands.add_parser(
        "trial", help="欠陥入りと正しい差分の見本を、ゲートとレビューに通す（課金を伴う）"
    )
    tried.add_argument("id")
    tried.add_argument("cases", nargs="*", help="見本の名前（省くと全部）")
    tried.add_argument("--config", type=Path, help="設定（既定は config.toml）")
    tried.add_argument("--max-cost", type=float, default=8.0, help="費用の上限（合計、USD）")
    tried.add_argument("--gate-only", action="store_true", help="レビューを呼ばない（課金なし）")
    tried.add_argument("--origin", type=Path, default=UMBRELLA_ROOT, help="クローン元")

    new = commands.add_parser("create", help="作業用クローンを作り、依存を入れる")
    new.add_argument("id")
    new.add_argument("--origin", type=Path, default=UMBRELLA_ROOT, help="クローン元")
    new.add_argument("--at", default="", help="クローン元の HEAD の代わりに使うコミット")
    commands.add_parser("list", help="作業用クローンの一覧")
    for name, text in (
        ("reset", "各リポジトリの HEAD へ戻し、未追跡のファイルを消す"),
        ("remove", "作業用クローンを消す"),
    ):
        commands.add_parser(name, help=text).add_argument("id")

    test = commands.add_parser("test", help="クローンの中でテストを流す")
    test.add_argument("id")
    test.add_argument("groups", nargs="*", help="グループ名（省くと全部）")
    test.add_argument(
        "--undeclared",
        action="store_true",
        help="自分のフォルダと scope.toml の reads の外で開いたファイルを挙げる（あれば終了コード 1）",
    )

    measured = commands.add_parser("measure", help="クローンの静的解析を流す")
    measured.add_argument("id")

    gate = commands.add_parser("gate", help="差分を判定する（不合格なら終了コード 1）")
    gate.add_argument("id")
    gate.add_argument("--spec", type=Path, required=True, help="仕様の JSON")
    gate.add_argument("--base", default="HEAD", help="変更前のコミット（既定 HEAD）")
    gate.add_argument("--commit", help="作業ツリーの代わりに、このコミットを親と比べる（監査）")
    gate.add_argument("--keep-going", action="store_true", help="不合格でも残りの検査を続ける")
    gate.add_argument("--out", type=Path, help="全結果の JSON の出力先")
    return parser


def _check_dependencies(command: str) -> None:
    """テストの記録を読むのに要る coverage は extra なので、クローンを作る前・課金の前に確かめる。"""
    if command in _NEEDS_COVERAGE and importlib.util.find_spec("coverage") is None:
        raise ConfigError(
            "extra auto-refactor が入っていません。アンブレラのルートで"
            " `just auto-refactor` から起動してください"
        )


def _settings(args: argparse.Namespace) -> Settings:
    settings = load_settings(args.config)
    for name, value in (
        ("max_cycles", args.max_cycles),
        ("max_cost_usd", args.max_cost),
        ("max_minutes", args.max_minutes),
    ):
        if value is not None:
            if value <= 0:
                raise ConfigError(f"{name}: 0 より大きい値が必要です")
            setattr(settings, name, value)
    return settings


def _focus(args: argparse.Namespace) -> Focus:
    """直す場所の指定。クローンを作らなくても分かる誤りは、ここで止める。"""
    packages = tuple(dict.fromkeys(posixpath.normpath(p) for p in args.package))
    path, mark, name = args.function.partition("::")
    if args.function and not (path and mark and name):
        raise ConfigError(f"--function: パス::関数 の形で書いてください: {args.function}")
    if args.function and (packages or args.problem):
        raise ConfigError("--function は --package・--problem と一緒に使えません")
    problem = ""
    if args.problem:
        if len(packages) != 1:
            raise ConfigError("--problem には --package を 1 つだけ添えてください")
        problem = args.problem.read_text(encoding="utf-8").strip()
        if not problem:
            raise ConfigError(f"--problem: 中身がありません: {args.problem}")
    return Focus(packages, f"{posixpath.normpath(path)}::{name}" if name else "", problem)


def _create_for(args: argparse.Namespace, home: Path, focus: Focus) -> None:
    """クローンを作って指定を確かめる。断るときはクローンを消し、同じ ID でやり直せるようにする。"""
    _create(args)
    try:
        candidates.check_focus(open_workspace(home), load_scope(), load_gate(), focus)
    except BaseException:
        remove(home)  # いま作ったもの。まだ何も動かしていない
        raise


def _keep_awake() -> None:
    """Mac が放置でスリープすると、無人の実行が止まる。このプロセスが終わるまで防ぐ（蓋を閉じた場合は防げない）。"""
    if command := shutil.which("caffeinate"):
        subprocess.Popen([command, "-i", "-w", str(os.getpid())])


def _campaign(args: argparse.Namespace) -> int:
    home = resolve_home(args.id, args.home)
    store = Store(args.evidence.expanduser().resolve() / args.id)
    settings = _settings(args)  # クローンを作る前に、設定の誤りで止める
    focus = _focus(args) if args.command == "run" else Focus()  # 再開では、保存したものを使う
    with store.lock():
        if args.command == "run":
            if store.exists():
                raise WorkspaceError(f"すでにあります: {store.home}。続けるなら resume を使います")
            _create_for(args, home, focus)
        elif not store.exists():
            raise WorkspaceError(f"キャンペーンがありません: {store.home}")
        else:
            unlock(home)
        _keep_awake()
        campaign = Campaign(
            open_workspace(home), store, load_scope(), load_gate(), settings, focus=focus
        )
        print(
            f"上限: {settings.max_cycles} サイクル・${settings.max_cost_usd}・"
            f"{settings.max_minutes} 分。証跡: {store.home}",
            flush=True,
        )
        state = campaign.run()
    print(store.home / "report.md")
    return 0 if state.stop_reason in _NORMAL_ENDS else 1


def _trial(args: argparse.Namespace) -> int:
    settings = load_settings(args.config)
    settings.max_cost_usd = args.max_cost
    home = resolve_home(args.id, args.home)
    store = Store(args.evidence.expanduser().resolve() / args.id)
    with store.lock():
        if not home.exists():
            create(args.origin, args.id, base=args.home, at=trial.base_commit())
        else:
            unlock(home)
        _keep_awake()
        ws = open_workspace(home)
        results = trial.Trial(ws, store, load_scope(), load_gate(), settings).run(
            trial.load_cases(args.cases), review=not args.gate_only
        )
    print(trial.summary(results))
    return 0


def _create(args: argparse.Namespace) -> int:
    for note in not_included(args.origin.resolve()):
        print(f"入らないもの: {note}", file=sys.stderr)
    plans = [args.origin / repo / "plans" for repo in [UMBRELLA, *submodules(args.origin)]]
    for warning in plan_warnings(load_scope(), plans):
        print(f"警告: {warning}", file=sys.stderr)
    ws = create(args.origin, args.id, base=args.home, at=getattr(args, "at", ""))
    print(ws.root)
    return 0


def _list(home: Path) -> int:
    for path in sorted(home.expanduser().glob("*/workspace.json")):
        try:
            ws = open_workspace(path.parent)
        except (WorkspaceError, ProcError) as exc:
            print(f"{path.parent.name}: {exc}", file=sys.stderr)
            continue
        dirty = sum(len(ws.dirty(repo)) for repo in ws.repos())
        counts = f"未コミット {dirty} 件・コミット {ws.added_commits()} 件"
        print(f"{ws.id}\t{ws.commits['.'][:9]}\t{counts}\t{ws.root}")
    return 0


def _test(ws: Workspace, names: list[str], *, trace: bool = False) -> int:
    config = load_gate()
    groups = testing.load_groups(ws, load_scope())
    if unknown := set(names) - {group.name for group in groups}:
        raise ConfigError(f"知らないグループ: {', '.join(sorted(unknown))}")
    chosen = [group for group in groups if not names or group.name in names]
    if trace and (other := [group.name for group in chosen if not group.is_pytest]):
        raise ConfigError(
            f"開いたファイルを記録できるのは pytest のグループだけ: {', '.join(other)}"
        )
    results = testing.run_groups(
        ws, chosen, timeout=config.test_timeout_seconds, jobs=config.jobs, trace=trace
    )
    failed = False
    for result in sorted(results.values(), key=lambda r: -r.seconds):
        ok = result.exit in testing.OK_EXITS
        failed |= not ok
        status = "ok" if ok else f"失敗（終了 {result.exit}）"
        print(f"{result.seconds:6.1f}s {status} {result.group}: {len(result.outcomes)} 件")
        if not ok:
            print("\n".join(f"    {test}" for test in sorted(result.failed())) or result.log)
    for group in chosen if trace else []:
        if outside := testing.undeclared(ws, group, results[group.name].opened):
            failed = True
            print(f"{group.name}: 宣言の外で開いたファイル {len(outside)} 件")
            print("\n".join(f"    {path}" for path in outside))
    return int(failed)


def _measure(ws: Workspace) -> int:
    result = measure.measure(ws, load_gate())
    for error in result.errors:
        print(error, file=sys.stderr)
    print(f"指摘 {len(result.findings)} 件、関数 {len(result.functions)} 個")
    return int(bool(result.errors))


def _print(result: GateResult) -> None:
    for check in result.checks:
        print(f"{'合格' if check.passed else '不合格'} {check.name}（{check.seconds} 秒）")
        for problem in check.problems:
            print(f"  - {problem}")
        for note in check.review:
            print(f"  レビューで見る: {note}")
    if result.skipped:
        print(f"未実施: {', '.join(result.skipped)}")
    print("判定: " + ("合格" if result.passed else "不合格"))


def _gate(ws: Workspace, args: argparse.Namespace) -> int:
    spec = Spec.from_dict(json.loads(args.spec.read_text(encoding="utf-8")))
    base = args.base
    context: contextlib.AbstractContextManager = contextlib.nullcontext()
    if args.commit:
        if ws.dirty(spec.repo):
            raise WorkspaceError("コミットを監査する前に、作業ツリーをきれいにしてください")
        commit = ws.rev(spec.repo, args.commit)
        base, context = f"{commit}^", ws.at_tree(spec.repo, commit)
    with context:
        result = Gate(ws, spec, load_scope(), load_gate(), base=base).run(
            keep_going=args.keep_going
        )
    if args.out:
        text = json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n"
        args.out.write_text(text, encoding="utf-8")
    _print(result)
    return 0 if result.passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _check_dependencies(args.command)
        if args.command == "create":
            return _create(args)
        if args.command == "list":
            return _list(args.home)
        if args.command in ("run", "resume"):
            return _campaign(args)
        if args.command == "trial":
            return _trial(args)
        if args.command == "share-decisions":
            source = Store(args.evidence.expanduser() / args.id).decisions
            if not source.is_file():
                raise WorkspaceError(f"見送り・破棄の記録がありません: {source}")
            added, dropped = ledger.share(source, ledger.SHARED, args.exclude)
            print(f"{added} 件を足し、{dropped} 件を外しました: {ledger.SHARED}")
            return 0
        home = resolve_home(args.id, args.home)
        if args.command == "remove":
            remove(home)
            return 0
        ws = open_workspace(home)
        if args.command == "reset":
            ws.reset()
            return 0
        if args.command == "test":
            return _test(ws, args.groups, trace=args.undeclared)
        if args.command == "measure":
            return _measure(ws)
        return _gate(ws, args)
    except (WorkspaceError, ProcError, OSError, ValueError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
