"""候補を作る。指標の候補は解析の結果から、設計の候補は ``scout`` の答えから。

候補は JSON にできる辞書で持つ（状態と証跡にそのまま書く）。共通のキーは
``kind``・``title``・``repo``・``package``・``anchors``。
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from agentflow_workflows.auto_refactor.agents import OutputError
from agentflow_workflows.auto_refactor.config import ConfigError, GateConfig, Scope, is_test_path
from agentflow_workflows.auto_refactor.guard import functions_of
from agentflow_workflows.auto_refactor.ledger import (
    Anchor,
    Decision,
    locate_all,
    make_anchor,
    overlap,
)
from agentflow_workflows.auto_refactor.measure import (
    Measurement,
    Ranges,
    copy_ranges,
    measure,
    overlapping,
)
from agentflow_workflows.auto_refactor.proc import git
from agentflow_workflows.auto_refactor.state import Focus
from agentflow_workflows.auto_refactor.testing import load_groups, package_dir
from agentflow_workflows.auto_refactor.workspace import Workspace, WorkspaceError

# 1 件の重み。複雑度は「変更回数 × 認知的複雑度」で、ほかは変更回数にこれを掛ける。
# 1 行の書き換えで済む simplification・performance は、1 件ずつ仕様とレビューを通す価値が無いので扱わない。
_WEIGHTS = {
    "dependency": 30,
    "duplication": 20,
    "unused": 5,
    "bug-risk": 5,
}
# 引数の数は公開の形を変えないと減らせないので、狙わない。
_NOT_TARGETED = frozenset({"PLR0913"})
_UNGUARDED = 0.3  # テストが足りない関数は、先にテストを足す分だけ後に回す


def revisions(ws: Workspace) -> Counter[str]:
    """ファイルごとの、変わったコミットの数。"""
    counts: Counter[str] = Counter()
    for repo in ws.repos():
        out = git(ws.repo_dir(repo), "log", "--no-merges", "--format=", "--name-only")
        counts.update(ws.outer(repo, line) for line in out.splitlines() if line)
    return counts


def packages(ws: Workspace, scope: Scope) -> list[str]:
    """候補を探してよいパッケージ（テストの起動方法が分かり、対象外でないもの）。"""
    groups = [group for group in load_groups(ws, scope) if group.is_pytest]
    return [d for d in dict.fromkeys(g.dir for g in groups) if not scope.excluded(f"{d}/_")]


def _package(path: str, allowed: list[str], ws: Workspace, scope: Scope) -> str | None:
    if not path.endswith(".py") or is_test_path(path) or scope.excluded(path):
        return None
    found = package_dir(path, load_groups(ws, scope))
    return found if found in allowed else None


def _qualified(source: str, line: int) -> str | None:
    """line を含む関数の名前（``クラス.メソッド``）。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    inside = [
        (node.end_lineno - node.lineno, name)
        for name, node in functions_of(tree)
        if node.lineno <= line <= (node.end_lineno or node.lineno)
    ]
    return min(inside)[1] if inside else None


def _function_at(functions: list[dict], line: int) -> dict | None:
    inside = [f for f in functions if f["start"] <= line <= f["end"]]
    return min(inside, key=lambda f: f["end"] - f["start"], default=None)


def _targets(findings: list[dict]) -> list[dict]:
    lizard = [f for f in findings if f["tool"] == "lizard"]
    return lizard or [f for f in findings if f["rule"] not in _NOT_TARGETED]


def metric_candidates(
    ws: Workspace,
    scope: Scope,
    gate: GateConfig,
    measured: Measurement,
    changes: Mapping[str, int],
    lines: Mapping[str, tuple[list[int], list[int]]],
) -> list[dict]:
    """同じ関数への指摘を 1 件にまとめ、直す価値の順に並べる。

    lines は開始時のテストが実行した行。その後の採用で少しずれるが、順番を決めるだけに使う。
    意図的な複製の範囲にあるものは、どう直しても不合格になるので外す。
    """
    copies = copy_ranges(measured)
    allowed = packages(ws, scope)
    tables: dict[str, list[dict]] = {}
    for function in measured.functions:
        tables.setdefault(function["path"], []).append(function)
    grouped: dict[tuple[str, int, int], list[dict]] = {}
    for finding in measured.findings:
        category = finding["category"]
        if not finding["line"] or category != "complexity" and category not in _WEIGHTS:
            continue
        function = _function_at(tables.get(finding["path"], []), finding["line"])
        if function is not None:
            key = (finding["path"], function["start"], function["end"])
        else:
            size = int(finding["value"] or 1) if category == "duplication" else 1
            key = (finding["path"], finding["line"], finding["line"] + size - 1)
        grouped.setdefault(key, []).append(finding)
    found = []
    owners: dict[str, str | None] = {}
    for (path, start, end), findings in grouped.items():
        if path not in owners:
            owners[path] = _package(path, allowed, ws, scope)
        package, targets = owners[path], _targets(findings)
        if package is None or not targets or overlapping(copies, path, start, end):
            continue
        source = ws.read(path) or ""
        name = _qualified(source, start) or f"{start} 行目"
        score = max(_score(f, max(1, changes.get(path, 0))) for f in targets)
        executed, missing = (
            len(set(part).intersection(range(start + 1, end + 1)))
            for part in lines.get(path, ([], []))
        )
        if executed < gate.min_line_coverage * max(1, executed + missing):
            score *= _UNGUARDED
        found.append(
            {
                "kind": "metric",
                "title": f"{path}::{name}: {', '.join(sorted({f['rule'] for f in targets}))}",
                "repo": ws.repo_of(path),
                "package": package,
                "anchors": [asdict(make_anchor(path, source, start, end))],
                "function": name,
                "targets": [
                    {k: f[k] or "" for k in ("tool", "rule", "path", "symbol")}
                    | {"line": f["line"]}
                    for f in targets
                ],
                "findings": [
                    f"{f['path']}:{f['line']} {f['tool']}:{f['rule']} {f['message']}"
                    for f in findings
                ],
                "score": round(score, 1),
            }
        )
    return sorted(found, key=lambda c: (-c["score"], c["title"]))


def _score(finding: dict, changes: int) -> float:
    if finding["category"] == "complexity":
        return changes * float(finding["value"] or 1)
    return changes * _WEIGHTS[finding["category"]]


# --- 対象の指定 ---


def is_function(candidate: dict, function: str) -> bool:
    return f"{candidate['anchors'][0]['path']}::{candidate.get('function')}" == function


def check_focus(ws: Workspace, scope: Scope, gate: GateConfig, focus: Focus) -> None:
    """候補にできない指定を、理由をつけて断る。課金の前、状態を保存する前に呼ぶ。"""
    allowed = packages(ws, scope)
    for package in focus.packages:
        if excluded := scope.excluded(f"{package}/_"):
            raise ConfigError(f"{package}: 対象外です（{excluded.reason}）")
        if package not in allowed:
            raise ConfigError(
                f"{package}: パッケージではないか、テストの起動方法が分かりません。"
                f"指定できるもの: {', '.join(sorted(allowed))}"
            )
    if focus.function:
        _check_function(ws, scope, gate, focus.function)


def _check_function(ws: Workspace, scope: Scope, gate: GateConfig, function: str) -> None:
    path, _, name = function.partition("::")
    if excluded := scope.excluded(path):
        raise ConfigError(f"{path}: 対象外です（{excluded.reason}）")
    source = ws.read(path)
    if source is None:
        raise ConfigError(f"{path}: ファイルがありません")
    if _package(path, packages(ws, scope), ws, scope) is None:
        raise ConfigError(
            f"{path}: Python のコードではないか、テストか、テストの起動方法が分からないファイルです"
        )
    try:
        spans = [
            (node.lineno, node.end_lineno or node.lineno)
            for found, node in functions_of(ast.parse(source))
            if found == name
        ]
    except SyntaxError as exc:
        raise ConfigError(f"{path}: 構文の誤りで読めません: {exc}") from exc
    if not spans:
        raise ConfigError(f"{function}: その関数がありません（メソッドは クラス.メソッド と書く）")
    measured = measure(ws, gate)
    if measured.errors:
        raise WorkspaceError(f"解析が失敗しました: {'; '.join(measured.errors)}")
    found = metric_candidates(ws, scope, gate, measured, {}, {})
    if any(is_function(candidate, function) for candidate in found):
        return
    copies = copy_ranges(measured)
    if any(overlapping(copies, path, *span) for span in spans):
        raise ConfigError(f"{function}: 意図的な複製の範囲にあり、片方だけは変えられません")
    others = [
        f"{f['tool']}:{f['rule']}"
        for f in measured.findings
        if f["path"] == path and any(a <= (f["line"] or 0) <= b for a, b in spans)
    ]
    detail = f"（扱わない指摘だけがある: {', '.join(sorted(set(others)))}）" if others else ""
    raise ConfigError(f"{function}: 直す対象になる指摘がありません{detail}")


# --- 設計の候補 ---


def _text(raw: Any, key: str, where: str) -> str:
    value = raw.get(key) if isinstance(raw, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise OutputError(f"{where}.{key}: 空でない文字列が必要です")
    return value.strip()


def _texts(raw: Any, key: str, where: str, *, required: bool = False) -> list[str]:
    value = raw.get(key, []) if isinstance(raw, dict) else None
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise OutputError(f"{where}.{key}: 文字列の配列が必要です")
    if required and not value:
        raise OutputError(f"{where}.{key}: 1 つ以上必要です")
    return value


def _evidence(ws: Workspace, scope: Scope, repo: str, items: Any) -> list[Anchor] | str:
    """根拠の行が実在するかを確かめる。だめなら理由を返す。"""
    if not isinstance(items, list) or not items:
        return "根拠がない"
    anchors = []
    for item in items:
        try:
            path, quote = str(item["path"]), str(item["quote"]).strip()
            start, end = int(item["start"]), int(item["end"])
        except (KeyError, TypeError, ValueError):
            return f"根拠の形が違う: {item}"
        text = ws.read(path)
        if text is None or ws.repo_of(path) != repo:
            return f"根拠のファイルが無いか、別のリポジトリにある: {path}"
        if scope.excluded(path):
            return f"根拠が対象外のファイルにある: {path}"
        lines = text.splitlines()
        if not quote or not 1 <= start <= end <= len(lines):
            return f"根拠の行が範囲の外: {path}:{start}-{end}"
        if not any(quote in line for line in lines[max(0, start - 4) : end + 3]):
            return f"根拠の引用がその行に無い: {path}:{start} {quote[:80]}"
        anchors.append(make_anchor(path, text, start, end))
    return anchors


def parse_scout(
    ws: Workspace, scope: Scope, package: str, raw: Any, copies: Ranges | None = None
) -> dict:
    """``scout`` の答えを、使える候補・不具合らしいもの・捨てたものに分ける。

    copies は意図的な複製の範囲。根拠が重なる候補は、直しても不合格になるので捨てる。
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("candidates"), list):
        raise OutputError("candidates の配列が必要です")
    repo = ws.repo_of(f"{package}/_")
    result: dict[str, list] = {"candidates": [], "bugs": [], "rejected": []}
    for index, item in enumerate(raw["candidates"]):
        where = f"candidates[{index}]"
        title = _text(item, "title", where)
        candidate = {
            "kind": "design",
            "title": f"{package}: {title}",
            "repo": repo,
            "package": package,
            **{key: _text(item, key, where) for key in ("problem", "harm", "after")},
        }
        anchors = _evidence(ws, scope, repo, item.get("evidence"))
        if isinstance(anchors, str):
            result["rejected"].append({"title": title, "reason": anchors})
            continue
        candidate["anchors"] = [asdict(anchor) for anchor in anchors]
        if item.get("changes_behavior") is not False:
            result["bugs"].append(candidate)
            continue
        if any(overlapping(copies or {}, a.path, a.start, a.end) for a in anchors):
            result["rejected"].append({"title": title, "reason": "意図的な複製の範囲にある"})
            continue
        claim = item.get("claim")
        places = {k: _texts(claim, k, f"{where}.claim") for k in ("places_before", "places_after")}
        if len(places["places_after"]) >= len(places["places_before"]):
            result["rejected"].append({"title": title, "reason": "変える場所が減る主張ではない"})
            continue
        candidate["claim"] = {"change": _text(claim, "change", f"{where}.claim"), **places}
        result["candidates"].append(candidate)
    return result


def limit_to(found: dict, raw: dict, focus: Focus) -> dict:
    """``parse_scout`` の結果を、指定に合わせて絞る。"""
    if focus.problem:
        # 説明文の問題は、使う側のパッケージに及んでよい。候補にしないなら、その理由が答えになる。
        if not raw["candidates"]:
            found["rejected"].append({"title": "", "reason": _text(raw, "reason", "答え")})
        return found
    if not focus.packages:
        return found
    folders = tuple(f"{package}/" for package in focus.packages)
    kept = []
    for candidate in found["candidates"]:
        outside = [a["path"] for a in candidate["anchors"] if not a["path"].startswith(folders)]
        if outside:
            reason = f"根拠が指定したパッケージの外にある: {', '.join(outside)}"
            found["rejected"].append({"title": candidate["title"], "reason": reason})
        else:
            kept.append(candidate)
    return {**found, "candidates": kept}


# --- 選ぶ ---


def spread(candidates: list[dict], used: Mapping[str, int]) -> list[dict]:
    """すでに扱った回数で点数を割って並べ直し、同じパッケージに偏らないようにする。"""
    return sorted(candidates, key=lambda c: -c["score"] / (1 + used.get(c["package"], 0)))


def anchors_of(candidate: dict) -> list[Anchor]:
    return [Anchor(**anchor) for anchor in candidate["anchors"]]


def is_decided(candidate: dict, decisions: list[Decision], ws: Workspace) -> bool:
    return any(d.covers(candidate["kind"], anchors_of(candidate), ws.read) for d in decisions)


def refresh(candidate: dict, ws: Workspace) -> dict | None:
    """設計の候補の根拠を、いまの行番号に直す。コードが変わっていれば None。"""
    found = locate_all(anchors_of(candidate), ws.read)
    return None if found is None else {**candidate, "anchors": [asdict(a) for a in found]}


def add_new(pool: list[dict], candidates: list[dict]) -> list[dict]:
    """すでにある候補と根拠が重なるものを除いて足す。足したものを返す。"""
    added = []
    for candidate in candidates:
        anchors = anchors_of(candidate)
        if not any(overlap(anchors, anchors_of(other)) >= 0.5 for other in pool):
            pool.append(candidate)
            added.append(candidate)
    return added
