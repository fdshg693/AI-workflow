"""クローンの静的解析を流し、変更前後の指摘と複雑度を比べる。

解析はクローンの venv とクローンのスクリプトで動かす。既存の解析は自分の位置からルートを決めるので、
起動側のものを使うと元のチェックアウトを測ってしまう。
"""

from __future__ import annotations

import ast
import json
import re
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from agentflow_workflows.auto_refactor.config import GateConfig, Target, is_test_path
from agentflow_workflows.auto_refactor.proc import run
from agentflow_workflows.auto_refactor.results import Results
from agentflow_workflows.auto_refactor.workspace import Workspace

# 黙って飛ばされると「指摘なし」に見えるので、先に import できることを確かめる。
_REQUIRED_MODULES = {"imports": "grimp", "lizard": "lizard", "vulture": "vulture", "ruff": "ruff"}
_SKIPPED_RE = re.compile(r"not importable, skipped|not checked out \(skipped\)")
_NUMBER_RE = re.compile(r"\d+")
COPY = "intentional-copy"
_CLONE_OTHER_RE = re.compile(r"duplicated with (.+):(\d+)-(\d+)$")

Ranges = dict[str, list[tuple[int, int]]]  # パス → 行の範囲（両端を含む）


@dataclass
class Measurement:
    findings: list[dict] = field(default_factory=list)
    functions: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # 変更で足した行（変更後の行番号）。None なら、重複の指摘はすべて新しいものとみなす。
    added: Ranges | None = None


def _symbols(source: str) -> list[tuple[int, int, str]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return [
        (n.lineno, n.end_lineno or n.lineno, n.name) for n in ast.walk(tree) if isinstance(n, kinds)
    ]


def _enclosing(symbols: list[tuple[int, int, str]], line: int) -> str | None:
    inside = [s for s in symbols if s[0] <= line <= s[1]]
    return min(inside, key=lambda s: s[1] - s[0])[2] if inside else None


def measure(ws: Workspace, gate: GateConfig) -> Measurement:
    """いまのツリーを測る。同じ内容なら前回の結果を使う。失敗した計測は残さない。"""
    results, parts = Results(ws), [list(gate.collectors)]
    if (saved := results.load("metrics", parts)) is not None:
        return Measurement(**saved)
    result = _run_analysis(ws, gate.collectors)
    if not result.errors:
        results.save("metrics", parts, asdict(result), share=True)
    return result


def environment_problems(ws: Workspace, gate: GateConfig) -> list[str]:
    """いまのツリーで解析が動かない理由。前回の結果を使わず、クローンの環境そのものを確かめる。"""
    return _run_analysis(ws, gate.collectors).errors


def _run_analysis(ws: Workspace, collectors: tuple[str, ...]) -> Measurement:
    scripts = ws.root / "maintenance" / "scripts"
    errors: list[str] = []
    for name in collectors:
        module = _REQUIRED_MODULES.get(name)
        if module and run([ws.python, "-c", f"import {module}"], ws.root, check=False).returncode:
            errors.append(f"{name}: クローンの venv に {module} がありません")
    if errors:
        return Measurement(errors=errors)
    with tempfile.TemporaryDirectory(prefix="auto-refactor-analysis-") as name:
        out = Path(name).resolve()
        only = [arg for collector in collectors for arg in ("--only", collector)]
        done = run(
            [ws.python, "-m", "analysis", "--out", out, *only],
            scripts,
            env=ws.env(PYTHONPATH=str(scripts)),
            check=False,
        )
        log = done.stdout + done.stderr
        findings: list[dict] = []
        for collector in collectors:
            path = out / "collectors" / f"{collector}.json"
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
            if data is None or data["error"]:
                errors.append(f"{collector}: {data['error'] if data else '結果がありません'}")
                continue
            findings += data["findings"]
        errors += [line.strip() for line in log.splitlines() if _SKIPPED_RE.search(line)]
        if done.returncode and not errors:
            errors.append(f"解析が失敗しました: {log.strip()[-800:]}")
        functions_file = out / "functions.json"
        functions = (
            json.loads(functions_file.read_text(encoding="utf-8"))
            if functions_file.is_file()
            else []
        )
    _add_symbols(ws.root, findings)
    return Measurement(findings, functions, errors)


def _add_symbols(root: Path, findings: list[dict]) -> None:
    """行番号は変更でずれるので、囲んでいる関数かクラスの名前を足す。"""
    cache: dict[str, list[tuple[int, int, str]]] = {}
    for finding in findings:
        path, line = finding["path"], finding["line"]
        if finding["symbol"] or not line or not path.endswith(".py"):
            continue
        if path not in cache:
            file = root / path
            text = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
            cache[path] = _symbols(text)
        finding["symbol"] = _enclosing(cache[path], line)


# --- 比較 ---


def finding_key(finding: dict) -> tuple[str, str, str, str]:
    """行のずれと数値の変化に左右されないキー。

    関数を別のファイルへ移しただけのときに「新しい指摘」としないため、名前があればパスを入れない。
    """
    name = (finding["symbol"] or "").split("::")[-1].split(".")[-1]
    message = _NUMBER_RE.sub("#", finding["message"])
    return finding["tool"], finding["rule"], name or finding["path"], message


def counted_findings(measured: Measurement, gate: GateConfig) -> list[dict]:
    """件数を数える指摘。意図的な複製と、テストでは気にしない規則を除く。"""
    return [
        f
        for f in measured.findings
        if f["category"] != COPY
        and not (f["rule"] in gate.ignored_in_tests and is_test_path(f["path"]))
    ]


def excess(functions: list[dict], paths: set[str], threshold: int) -> int:
    """しきい値を超えた分の認知的複雑度の合計。"""
    return sum(max(0, f["cognitive"] - threshold) for f in functions if f["path"] in paths)


def matching(findings: list[dict], target: Target) -> list[dict]:
    return [
        f
        for f in findings
        if (f["tool"], f["rule"], f["path"]) == (target.tool, target.rule, target.path)
        and (
            not target.symbol or (f["symbol"] or "").split(".")[-1] == target.symbol.split(".")[-1]
        )
        and (not target.line or f["line"] == target.line)
    ]


def overlapping(ranges: Ranges, path: str, start: int, end: int) -> list[tuple[int, int]]:
    """ranges のうち、path の start〜end 行と重なるもの。"""
    return [(first, last) for first, last in ranges.get(path, []) if first <= end and last >= start]


def _span(finding: dict) -> tuple[int, int]:
    """重複の指摘の、こちら側の行の範囲。"""
    return finding["line"], finding["line"] + int(finding["value"] or 1) - 1


def copy_ranges(measured: Measurement) -> Ranges:
    """意図的な複製の範囲。片方だけ変えるとゲートが止めるので、候補にも仕様にもしない。"""
    ranges: Ranges = {}
    for finding in measured.findings:
        if finding["category"] == COPY and finding["line"]:
            ranges.setdefault(finding["path"], []).append(_span(finding))
    return ranges


def _is_old_clone(finding: dict, added: Ranges) -> bool:
    """両側とも、変更で足した行を含まない重複か。

    間にあった行が消えて短い重複がつながると、変更前からある行だけで jscpd のしきい値を超える。
    """
    other = _CLONE_OTHER_RE.search(finding["message"])
    if finding["tool"] != "jscpd" or not finding["line"] or other is None:
        return False
    sides = [(finding["path"], *_span(finding)), (other[1], int(other[2]), int(other[3]))]
    return not any(overlapping(added, *side) for side in sides)


def _fresh(after: Measurement, gate: GateConfig) -> Counter:
    """変更前からある行だけの重複を除いた指摘。

    指摘は行番号では見分けられないので、足した行を含むものが 1 つでもあれば、その分は新しいとみなす。
    """
    findings = counted_findings(after, gate)
    if after.added is not None:
        findings = [f for f in findings if not _is_old_clone(f, after.added)]
    return Counter(finding_key(f) for f in findings)


def totals(functions: list[dict], paths: set[str], threshold: int) -> dict[str, int]:
    inside = [f for f in functions if f["path"] in paths]
    return {
        "excess": excess(functions, paths, threshold),
        "cognitive": sum(f["cognitive"] for f in inside),
        "functions": len(inside),
        "params": sum(f["params"] for f in inside),
        "nloc": sum(f["nloc"] for f in inside),
    }


@dataclass
class Comparison:
    problems: list[str]
    review: list[str]
    before: dict[str, int]
    after: dict[str, int]
    new: list[str]
    fixed: list[str]
    joined: list[str]  # 変えていない行だけの重複がつながって、指摘になったもの


def compare(
    before: Measurement,
    after: Measurement,
    paths: set[str],
    targets: tuple[Target, ...],
    gate: GateConfig,
) -> Comparison:
    """指標の基準（プランの「指標の基準」）に照らす。設計の候補は targets が空。"""
    old, now = (
        Counter(finding_key(f) for f in counted_findings(measured, gate))
        for measured in (before, after)
    )
    describe = " ".join
    appeared = now - old
    really_new = appeared & _fresh(after, gate)
    new = sorted(describe(k) for k in really_new.elements())
    joined = sorted(describe(k) for k in (appeared - really_new).elements())
    fixed = sorted(describe(k) for k in (old - now).elements())
    limit = gate.cognitive_threshold
    first, last = totals(before.functions, paths, limit), totals(after.functions, paths, limit)
    problems = [f"新しい指摘: {item}" for item in new]
    if last["excess"] > first["excess"]:
        problems.append(f"超過分の複雑度が増えた: {first['excess']} → {last['excess']}")
    functions: dict[tuple[str, int], int] = {}  # 同じ関数への複数の指摘は 1 回だけ数える
    for target in targets:
        label = f"{target.tool} {target.rule} {target.path} {target.symbol or target.line}"
        hits = matching(before.findings, target)
        if not hits:
            problems.append(f"狙った指摘が変更前に無い: {label}")
            continue
        for hit in hits:
            if now[finding_key(hit)] >= old[finding_key(hit)]:
                problems.append(f"狙った指摘が消えていない: {label}")
            if hit["category"] == "complexity" and hit["line"]:
                functions |= _excess_at(before.functions, hit, limit)
    required = min(sum(functions.values()), gate.min_excess_reduction)
    if required and first["excess"] - last["excess"] < required:
        problems.append(
            f"超過分の減りが足りない: {first['excess']} → {last['excess']}（{required} 以上必要）"
        )
    review = []
    if required and last["cognitive"] >= first["cognitive"]:
        review.append(
            f"複雑度の総和が減っていない（{first['cognitive']} → {last['cognitive']}、"
            f"関数 {first['functions']} → {last['functions']}、引数 {first['params']} → "
            f"{last['params']}）。分けた関数が単独で意味を持つかを判定すること"
        )
    review += [
        "変えていない行だけの重複がつながって、指摘になった（不合格にはしていない）。変更が増やした重複で"
        f"ないことを確かめる: {item}"
        for item in joined
    ]
    return Comparison(problems, review, first, last, new, fixed, joined)


def _excess_at(functions: list[dict], finding: dict, threshold: int) -> dict[tuple[str, int], int]:
    inside = [
        f
        for f in functions
        if f["path"] == finding["path"] and f["start"] <= finding["line"] <= f["end"]
    ]
    if not inside:
        return {}
    inner = min(inside, key=lambda f: f["end"] - f["start"])
    return {(inner["path"], inner["start"]): max(0, inner["cognitive"] - threshold)}


def copy_problems(before: Measurement, touched: Ranges) -> list[str]:
    """意図的な複製の範囲を変えたもの。touched はパス → 変更前の行の範囲。"""
    problems = []
    for finding in before.findings:
        if finding["category"] != COPY or not finding["line"]:
            continue
        start, end = _span(finding)
        if overlapping(touched, finding["path"], start, end):
            problems.append(
                f"意図的な複製の片方を変えている: {finding['path']}:{start}-{end}（{finding['message']}）"
            )
    return problems
