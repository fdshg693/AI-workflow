"""守りの強さ: 変える関数を変更前のテストが通っているか、わざと入れた不具合に気づくか。

不具合は、クローンの写しの中で関数 1 つだけを変えて入れる。写しはパッケージだけでなくクローン全体に
する。自分の位置からリポジトリのルートを探すテストがあるため。
"""

from __future__ import annotations

import ast
import copy
import json
import queue
import shutil
import sys
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from agentflow_workflows.auto_refactor.config import GateConfig, Group
from agentflow_workflows.auto_refactor.proc import run
from agentflow_workflows.auto_refactor.testing import Baseline, run_group
from agentflow_workflows.auto_refactor.workspace import Workspace

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
_SWAP: dict[type, type] = {
    ast.Lt: ast.GtE,
    ast.GtE: ast.Lt,
    ast.Gt: ast.LtE,
    ast.LtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}


# --- 関数の一覧と、変わった関数 ---


def functions_of(tree: ast.AST, prefix: str = "") -> Iterator[tuple[str, FunctionNode]]:
    """トップレベルの関数とメソッド。関数の中の関数は、外側の一部として扱う。"""
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, FunctionNode):
            yield prefix + node.name, node
        elif isinstance(node, ast.ClassDef):
            yield from functions_of(node, f"{prefix}{node.name}.")
        elif isinstance(node, (ast.If, ast.Try, ast.With)):
            yield from functions_of(node, prefix)


def _without_docstring(node: ast.AST) -> str:
    node = copy.deepcopy(node)
    for inner in ast.walk(node):
        body = getattr(inner, "body", None)
        if (
            isinstance(inner, (*FunctionNode.__args__, ast.ClassDef))
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            del body[0]
    return ast.dump(node)


def changed_functions(before: str, after: str | None) -> list[str]:
    """変更前にあって、中身が変わったか無くなった関数。コメントと docstring だけの差は数えない。"""
    old: dict[str, list[str]] = {}
    new: dict[str, list[str]] = {}
    for source, table in ((before, old), (after or "", new)):
        for name, node in functions_of(ast.parse(source)):
            table.setdefault(name, []).append(_without_docstring(node))
    return [name for name, dumps in old.items() if new.get(name) != dumps]


# --- 不具合の作り方 ---


@dataclass(frozen=True)
class Mutant:
    path: str
    function: str
    line: int
    kind: str
    source: str

    @property
    def label(self) -> str:
        return f"{self.path}:{self.line} {self.function} {self.kind}"


def _body_nodes(function: FunctionNode) -> list[ast.AST]:
    return [node for statement in function.body for node in ast.walk(statement)]


def _kind(node: ast.AST) -> str | None:
    """この場所に入れる不具合の種類。意味が変わらないと分かるものは作らない。"""
    if isinstance(node, ast.Compare):
        return "compare" if type(node.ops[0]) in _SWAP else None
    if isinstance(node, ast.BoolOp):
        return "and-or"
    if isinstance(node, (ast.If, ast.IfExp)):
        # 比較や and / or の条件は、上の 2 つが変える。
        return None if isinstance(node.test, (ast.Compare, ast.BoolOp)) else "negate"
    if isinstance(node, ast.Constant):
        return "constant" if isinstance(node.value, (int, float)) else None
    if isinstance(node, (ast.AugAssign, ast.Raise, ast.Continue)):
        return "delete"
    if isinstance(node, ast.Expr):
        return None if isinstance(node.value, (ast.Constant, ast.Yield)) else "delete"
    if isinstance(node, ast.Return):
        value = node.value
        empty = value is None or (isinstance(value, ast.Constant) and value.value is None)
        return None if empty else "return-none"
    return None


def _apply(function: FunctionNode, node: ast.AST, kind: str) -> None:
    if kind == "compare":
        node.ops[0] = _SWAP[type(node.ops[0])]()
    elif kind == "and-or":
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    elif kind == "negate":
        node.test = ast.UnaryOp(ast.Not(), node.test)
    elif kind == "constant":
        node.value = not node.value if isinstance(node.value, bool) else node.value + 1
    elif kind == "return-none":
        node.value = ast.Constant(None)
    elif kind == "delete":
        for parent in ast.walk(function):
            for name in ("body", "orelse", "finalbody"):
                block = getattr(parent, name, None)
                if isinstance(block, list) and node in block:
                    block[block.index(node)] = ast.Pass()


def _spread(items: list, limit: int) -> list:
    """全体から均等に limit 個。"""
    if len(items) <= limit:
        return items
    return [items[i * len(items) // limit] for i in range(limit)]


def make_mutants(path: str, source: str, names: list[str], limit: int) -> list[Mutant]:
    tree = ast.parse(source)
    points = []
    for order, (name, function) in enumerate(functions_of(tree)):
        if name in names:
            for index, node in enumerate(_body_nodes(function)):
                if kind := _kind(node):
                    points.append((order, name, index, kind, getattr(node, "lineno", 0)))
    mutants = []
    for order, name, index, kind, line in _spread(points, limit):
        mutated = copy.deepcopy(tree)
        function = list(functions_of(mutated))[order][1]
        _apply(function, _body_nodes(function)[index], kind)
        text = ast.unparse(ast.fix_missing_locations(mutated))
        mutants.append(Mutant(path, name, line, kind, text))
    return mutants


# --- 検査 ---


@dataclass
class GuardReport:
    problems: list[str] = field(default_factory=list)
    survivors: list[str] = field(default_factory=list)
    coverage: dict[str, float] = field(default_factory=dict)
    mutants: int = 0
    killed: int = 0


def line_coverage(function: FunctionNode, lines: tuple[list[int], list[int]]) -> float | None:
    """本体の行のうち、テストが実行した割合。測る行が無ければ None。"""
    body = range(function.body[0].lineno, (function.end_lineno or function.lineno) + 1)
    executed, missing = (len(set(body).intersection(part)) for part in lines)
    return executed / (executed + missing) if executed + missing else None


def check_guard(
    ws: Workspace,
    functions: dict[str, list[str]],
    group: Group,
    baseline: Baseline,
    gate: GateConfig,
) -> GuardReport:
    """いまのツリーの functions（パス → 関数名）を、group のテストが守っているかを調べる。"""
    report = GuardReport()
    sources = {path: ws.read(path) or "" for path in functions}
    for path, names in functions.items():
        lines = baseline.lines.get(path)
        table: dict[str, list[FunctionNode]] = {}
        for name, node in functions_of(ast.parse(sources[path])):
            table.setdefault(name, []).append(node)
        for name in names:
            if name not in table:
                report.problems.append(f"関数がありません: {path}::{name}")
            for node in table.get(name, []):
                ratio = line_coverage(node, lines) if lines else 0.0
                if ratio is None:
                    continue
                report.coverage[f"{path}::{name}"] = round(ratio, 3)
                if ratio < gate.min_line_coverage:
                    report.problems.append(
                        f"テストが通る行が足りない: {path}::{name} {ratio:.0%}"
                        f"（{gate.min_line_coverage:.0%} 以上必要）"
                    )
    if report.problems:
        return report
    total = sum(len(names) for names in functions.values())
    mutants: list[Mutant] = []
    for path, names in functions.items():
        share = max(1, round(gate.max_mutants * len(names) / total))
        mutants += make_mutants(path, sources[path], names, share)
    mutants = _spread(mutants, gate.max_mutants)
    if mutants:
        _run_mutants(ws, mutants, sources, group, baseline, gate, report)
    return report


def import_roots(ws: Workspace, package: str) -> list[str]:
    """パッケージのソースを import するフォルダ（``ws.root`` からの相対）。

    ``server/src`` のような置き場所は、クローンの Python の検索パスから分かる。写しで同じ場所を先に
    読ませないと、インストール済みの元のソースが読まれ、入れた不具合が効かない。
    """
    shown = run([ws.python, "-c", "import json, sys; print(json.dumps(sys.path))"], ws.root).stdout
    installed = [Path(entry) for entry in json.loads(shown) if entry]
    base = ws.root / package
    inside = [entry for entry in installed if entry.is_relative_to(base) and entry.is_dir()]
    roots = [base, base / "src", *inside]
    return list(dict.fromkeys(root.relative_to(ws.root).as_posix() for root in roots))


def copy_venv(source: Path, target: Path) -> None:
    """写しに venv のコピーを持たせる。

    リンクで共有すると、写しの中の ``uv run`` が同期したときに、クローンのパッケージが、あとで消える
    写しを指すように入れ替わる。``UV_NO_SYNC`` は ``uv version --frozen`` などと併用できない。
    """
    # ファイルの中身を共有できるファイルシステムなら、数秒で済み、容量もほとんど使わない。
    fast = {"darwin": ["cp", "-cR"], "linux": ["cp", "-a", "--reflink=auto"]}.get(sys.platform)
    if (
        fast
        and run([*fast, source / ".venv", target / ".venv"], source, check=False).returncode == 0
    ):
        return
    shutil.rmtree(target / ".venv", ignore_errors=True)
    shutil.copytree(source / ".venv", target / ".venv", symlinks=True)


def _run_mutants(
    ws: Workspace,
    mutants: list[Mutant],
    sources: dict[str, str],
    group: Group,
    baseline: Baseline,
    gate: GateConfig,
    report: GuardReport,
) -> None:
    workers = min(gate.jobs, len(mutants))
    python_path = import_roots(ws, group.dir)
    holder = Path(tempfile.mkdtemp(prefix="auto-refactor-mut-")).resolve()
    try:
        copies: queue.Queue[Path] = queue.Queue()
        for index in range(workers):
            target = holder / str(index)
            shutil.copytree(
                ws.root,
                target,
                symlinks=True,
                ignore=shutil.ignore_patterns(".venv", "node_modules", "__pycache__", "temp"),
            )
            copies.put(target)
        # ``uv run --no-project`` は、上のフォルダの .venv にあるものも使う。
        if (ws.root / ".venv").is_dir():
            with ThreadPoolExecutor(workers) as pool:
                list(pool.map(lambda root: copy_venv(ws.root, root), list(copies.queue)))

        def run_with(mutated: dict[str, str], *, deselect: set[str], timeout: float, fast: bool):
            root = copies.get()
            try:
                for path, text in mutated.items():
                    (root / path).write_text(text, encoding="utf-8")
                return run_group(
                    ws,
                    group,
                    root=root,
                    timeout=timeout,
                    deselect=deselect,
                    fail_fast=fast,
                    python_path=[root / path for path in python_path],
                )
            finally:
                for path in mutated:
                    (root / path).write_text(sources[path], encoding="utf-8")
                copies.put(root)

        # 不具合なしでも写しでは落ちるテストを外す。書き直した（unparse した）ソースで流し、
        # コメントやソースの文字列を見るテストが、いつも「気づいた」になるのを防ぐ。
        plain = {path: ast.unparse(ast.parse(sources[path])) for path in {m.path for m in mutants}}
        first = run_with(
            plain, deselect=baseline.unstable(), timeout=gate.test_timeout_seconds, fast=False
        )
        usable = first.passed() & baseline.passed
        if not first.completed or not usable:
            report.problems.append(
                f"写しの中でテストが動かず、守りの強さを測れない: {first.log[-600:]}"
            )
            return
        skip = (baseline.collected | set(first.outcomes)) - usable
        limit = first.seconds * 3 + 15

        def killed(mutant: Mutant) -> bool:
            result = run_with({mutant.path: mutant.source}, deselect=skip, timeout=limit, fast=True)
            # 失敗・時間切れ・収集の失敗のどれも、不具合に気づいたことになる。
            return result.exit != 0

        with ThreadPoolExecutor(workers) as pool:
            verdicts = list(pool.map(killed, mutants))
    finally:
        shutil.rmtree(holder, ignore_errors=True)
    report.mutants, report.killed = len(mutants), sum(verdicts)
    report.survivors = [m.label for m, dead in zip(mutants, verdicts, strict=True) if not dead]
    ratio = report.killed / report.mutants
    if ratio < gate.min_kill_ratio:
        report.problems.append(
            f"わざと入れた不具合をテストが見逃す: {report.mutants} 個中 {report.killed} 個だけ検出"
            f"（{gate.min_kill_ratio:.0%} 以上必要）"
        )
