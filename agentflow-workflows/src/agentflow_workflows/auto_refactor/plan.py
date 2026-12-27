"""``spec`` 役と ``review`` 役の答えの検証。"""

from __future__ import annotations

import ast
import re
import textwrap
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import PurePosixPath
from typing import Any

from agentflow_workflows.auto_refactor.agents import OutputError
from agentflow_workflows.auto_refactor.candidates import _text, _texts
from agentflow_workflows.auto_refactor.config import Scope, Spec, Target, is_test_path, matches
from agentflow_workflows.auto_refactor.guard import functions_of
from agentflow_workflows.auto_refactor.measure import Ranges, overlapping
from agentflow_workflows.auto_refactor.testing import load_groups, package_dir
from agentflow_workflows.auto_refactor.workspace import Workspace

HEADER_MAX = 100  # commitlint の config-conventional と同じ
BODY_WIDTH = 100


@dataclass(frozen=True)
class Plan:
    """候補 1 件の仕様。decision が ``do`` でなければ reason だけを使う。"""

    decision: str  # do / skip / bug
    reason: str
    files: tuple[str, ...] = ()
    functions: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    test_files: tuple[str, ...] = ()
    test_rewrites: tuple[str, ...] = ()
    allowed_surface: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    behaviors_to_keep: tuple[str, ...] = ()
    out_of_scope: tuple[str, ...] = ()
    claim: str = ""
    subject: str = ""
    problem: str = ""
    improvement: str = ""

    def to_prompt(self) -> dict:
        hidden = ("decision", "reason", "subject", "problem", "improvement")
        return {k: v for k, v in asdict(self).items() if k not in hidden and v}

    def spec(self, candidate: dict) -> Spec:
        return Spec(
            kind=candidate["kind"],
            repo=candidate["repo"],
            files=(*self.files, *self.test_rewrites),
            targets=tuple(Target(**target) for target in candidate.get("targets", [])),
            allowed_surface=self.allowed_surface,
            test_rewrites=self.test_rewrites,
        )

    def test_spec(self, candidate: dict) -> Spec:
        return Spec("tests", candidate["repo"], self.test_files, guard=self.functions)


def _check_file(ws: Workspace, scope: Scope, repo: str, path: str) -> None:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or str(pure) != path:
        raise OutputError(f"files: アンブレラからの相対パスで書いてください: {path}")
    if ws.repo_of(path) != repo:
        raise OutputError(f"files: {repo} の外のファイルは変えられません: {path}")
    if excluded := scope.excluded(path):
        raise OutputError(f"files: 対象外のファイルです: {path}（{excluded.reason}）")


def parse_plan(
    ws: Workspace, scope: Scope, candidate: dict, raw: Any, copies: Ranges | None = None
) -> Plan:
    """copies は意図的な複製の範囲。そこにある関数を変える仕様は受け取らない。"""
    decision = _text(raw, "decision", "spec")
    reason = _text(raw, "reason", "spec")
    if decision in ("skip", "bug"):
        return Plan(decision, reason)
    if decision != "do":
        raise OutputError("decision は do / skip / bug のどれかです")
    lists = {
        key: tuple(dict.fromkeys(_texts(raw, key, "spec", required=required)))
        for key, required in {
            "files": True,
            "functions": False,
            "removed": False,
            "test_files": False,
            "test_rewrites": False,
            "allowed_surface": False,
            "steps": True,
            "behaviors_to_keep": True,
            "out_of_scope": False,
        }.items()
    }
    repo, groups = candidate["repo"], load_groups(ws, scope)
    for path in lists["files"]:
        _check_file(ws, scope, repo, path)
        if is_test_path(path):
            raise OutputError(
                f"files にテストは書けません（test_files か test_rewrites へ）: {path}"
            )
        if path.endswith(".py") and package_dir(path, groups) is None:
            raise OutputError(f"files: テストの起動方法が分からない場所です: {path}")
    if candidate["kind"] == "metric" and candidate["anchors"][0]["path"] not in lists["files"]:
        raise OutputError("files に、指摘のあるファイルがありません")
    for path in (*lists["test_files"], *lists["test_rewrites"]):
        _check_file(ws, scope, repo, path)
        if not is_test_path(path) or not path.endswith(".py"):
            raise OutputError(f"テストのファイルではありません: {path}")
    if missing := [p for p in lists["test_rewrites"] if ws.read(p) is None]:
        raise OutputError(f"test_rewrites のファイルがありません: {', '.join(missing)}")
    _check_functions(ws, lists["functions"], lists["files"], copies)
    if unknown := set(lists["removed"]) - set(lists["functions"]):
        raise OutputError(f"removed は functions の一部です: {', '.join(sorted(unknown))}")
    package = ws.root / candidate["package"]
    tests = [file.relative_to(ws.root).as_posix() for file in package.rglob("*.py")]
    tests = [path for path in tests if is_test_path(path) and ".venv" not in path]
    # 移した関数の import 先は test_rewrites で直せる。
    tests = [path for path in tests if path not in lists["test_rewrites"]]
    if uses := direct_uses(ws, tests, lists["removed"]):
        raise OutputError(
            "removed の関数を、既存のテストが直接使っています。別のモジュールへ移すだけならテストを "
            "test_rewrites に書き、それ以外は名前と引数を残す仕様にするか、skip にしてください"
            f": {'; '.join(uses[:5])}"
        )
    for item in lists["allowed_surface"]:
        # CLI と設定キーは利用者から見えるので、仕様では認めない。
        if item.startswith(("help:", "key:")) or "::" not in item:
            raise OutputError(f"allowed_surface に書けるのは `パス::名前` だけです: {item}")
    commit = raw.get("commit")
    return Plan(
        decision,
        reason,
        claim=_text(raw, "claim", "spec"),
        subject=_text(commit, "subject", "spec.commit"),
        problem=_text(commit, "problem", "spec.commit"),
        improvement=_text(commit, "improvement", "spec.commit"),
        **lists,
    )


def direct_uses(ws: Workspace, tests: list[str], removed: tuple[str, ...]) -> list[str]:
    """消える関数の名前を直接使っているテスト。リファクタ中はテストを変えられないので、残せない。

    公開の名前は、ありふれた語（``load`` など）と区別するため、import だけを見る。
    """
    names = {item.split("::")[1].split(".")[-1] for item in removed}
    if not names:
        return []
    found = []
    for path in tests:
        try:
            nodes = list(ast.walk(ast.parse(ws.read(path) or "")))
        except SyntaxError:
            continue  # 読めないテストは、流したときに落ちる
        used = {a.name for n in nodes if isinstance(n, ast.ImportFrom) for a in n.names}
        words = {n.id for n in nodes if isinstance(n, ast.Name)}
        words |= {n.attr for n in nodes if isinstance(n, ast.Attribute)}
        words |= {
            n.value.rsplit(".", 1)[-1]
            for n in nodes
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        }
        used |= {word for word in words if word.startswith("_")}
        found += [f"{path} が {name} を使う" for name in sorted(names & used)]
    return found


def _check_functions(
    ws: Workspace, functions: tuple[str, ...], files: tuple[str, ...], copies: Ranges | None
) -> None:
    for item in functions:
        path, _, name = item.partition("::")
        source = ws.read(path)
        if path not in files or source is None:
            raise OutputError(f"functions: files に無いか、まだ無いファイルです: {item}")
        try:
            nodes = list(functions_of(ast.parse(source)))
        except SyntaxError as exc:
            raise OutputError(f"functions: Python として読めません: {path}") from exc
        known = [found for found, _ in nodes]
        if name not in known:
            raise OutputError(f"functions: その関数がありません: {item}（例: {known[:5]}）")
        if any(
            overlapping(copies or {}, path, node.lineno, node.end_lineno or node.lineno)
            for found, node in nodes
            if found == name
        ):
            raise OutputError(
                "functions: 意図的な複製の範囲にある関数です。片方だけ変えるとゲートが必ず不合格にするので、"
                f"変えない仕様にするか、skip にしてください: {item}"
            )


# --- レビュー ---


@dataclass(frozen=True)
class Review:
    accepted: bool
    issues: tuple[dict, ...]
    claim_holds: bool
    checks: tuple[dict, ...]
    summary: str
    evidence: dict[str, list[str]] = field(default_factory=dict)

    def problems(self, notes: Sequence[str] = ()) -> list[str]:
        """不採用の理由。notes（確認事項の文）を渡すと、番号だけでなく文も入れる。"""
        lines = [
            f"[{i['severity']}] {i['path']}:{i['line']} {i['what']}（{i['why']}）"
            for i in self.issues
        ]
        lines += [
            f"確認事項 {c['item']} が満たされない: {c['why']}"
            + (f"（確認事項: {notes[c['item'] - 1]}）" if notes else "")
            for c in self.checks
            if not c["ok"]
        ]
        if not self.claim_holds:
            lines.append("仕様が主張した改善が起きていない")
        return lines or [self.summary]

    def feedback(self) -> str:
        return "\n".join(f"- {problem}" for problem in self.problems())


@dataclass(frozen=True)
class FollowUp:
    """前の回のレビューが不採用にした理由。直ったかを、次のレビューに答えさせる。"""

    notes: tuple[str, ...] = ()  # ゲートの確認事項の後ろに並べ、1 つずつ答えさせる
    hints: tuple[str, ...] = ()  # 答えなくてよい軽微な指摘
    docs: tuple[str, ...] = ()  # 指摘を直すために、編集してよい範囲に足した文書

    def widen(self, spec: Spec) -> Spec:
        return replace(spec, files=(*spec.files, *self.docs))


def follow_up(
    ws: Workspace, scope: Scope, spec: Spec, review: Review, notes: Sequence[str]
) -> FollowUp:
    """不採用のレビューから作る。notes は、そのレビューに渡した確認事項の文。

    確認事項の番号は回ごとに変わるので、番号ではなく文で渡す。
    """

    def lines(severity: str) -> list[str]:
        return [
            f"前の回の指摘（{severity}）: {i['path']}:{i['line']} {i['what']}（{i['why']}）"
            for i in review.issues
            if i["severity"] == severity
        ]

    must, minor = lines("blocker"), lines("minor")
    must += [
        f"前の回で満たされなかった確認事項: {notes[c['item'] - 1]}（理由: {c['why']}）"
        for c in review.checks
        if not c["ok"]
    ]
    if not review.claim_holds:
        must.append(f"前の回で、仕様が主張した改善が起きていないとされた: {review.summary}")
    if not must:
        # 理由の文だけの不採用もある。何も答えさせないと、直さないまま採用されうる。
        must, minor = [f"前の回の不採用の理由: {review.summary}", *minor], []
    paths = dict.fromkeys(i["path"] for i in review.issues if i["severity"] == "blocker")
    docs = tuple(p for p in paths if p not in spec.files and _can_add(ws, scope, spec.repo, p))
    return FollowUp(_one_line(must), _one_line(minor), docs)


def _one_line(items: list[str]) -> tuple[str, ...]:
    return tuple(" ".join(item.split()) for item in items)


def _can_add(ws: Workspace, scope: Scope, repo: str, path: str) -> bool:
    """レビューが挙げたパスを、編集してよい範囲に足せるか。足せるのは、既存の文書だけ。

    コードを足すと、守りの強さを測っていない関数を変えられてしまう。
    """
    try:
        _check_file(ws, scope, repo, path)
    except OutputError:
        return False
    return (
        path.endswith(".md")
        and not is_test_path(path)  # 直しても、ゲートの tests で必ず落ちる
        and not any(matches(path, generator.outputs) for generator in scope.generators)
        and (ws.root / path).resolve() == ws.root.resolve() / path  # リンクの先は変えさせない
        and ws.read_at(repo, "HEAD", path) is not None
    )


def parse_evidence(ws: Workspace, raw: Any) -> dict[str, list[str]]:
    """採否を後で確かめる人のための根拠。挙げたテストが実在するかも確かめる。"""
    data = raw.get("evidence")
    found = {
        key: _texts(data, key, "evidence", required=required)
        for key, required in {
            "equivalence": True,
            "tests": False,
            "left_similar": False,
            "docs": True,
        }.items()
    }
    for item in found["tests"]:
        path, _, name = item.partition("::")
        name = name.rsplit("::", 1)[-1].partition("[")[0].strip()
        # 絶対パスや .. でクローンの外を読まない。
        inside = (ws.root / path).resolve().is_relative_to(ws.root.resolve())
        if not name or not inside or not is_test_path(path) or name not in (ws.read(path) or ""):
            raise OutputError(
                f"evidence.tests: そのテストがありません（`パス::テスト名` で書く）: {item}"
            )
    return found


def parse_review(ws: Workspace, raw: Any, notes: int) -> Review:
    """notes はゲートが「レビューで見る」とした項目の数。全部に答えていなければ受け取らない。"""
    verdict = _text(raw, "verdict", "review")
    if verdict not in ("accept", "reject") or not isinstance(raw.get("claim_holds"), bool):
        raise OutputError("verdict は accept / reject、claim_holds は真偽値です")
    issues = []
    for index, item in enumerate(raw.get("issues") or []):
        where = f"issues[{index}]"
        severity = _text(item, "severity", where)
        if severity not in ("blocker", "minor"):
            raise OutputError(f"{where}.severity は blocker / minor です")
        issues.append(
            {
                "severity": severity,
                "path": str(item.get("path", "")),
                "line": item.get("line", 0),
                "what": _text(item, "what", where),
                "why": _text(item, "why", where),
            }
        )
    checks = []
    for index, item in enumerate(raw.get("checks") or []):
        if not isinstance(item, dict) or not isinstance(item.get("ok"), bool):
            raise OutputError(f"checks[{index}]: item・ok（真偽値）・why が必要です")
        checks.append(
            {"item": item.get("item"), "ok": item["ok"], "why": _text(item, "why", "checks")}
        )
    if {check["item"] for check in checks} != set(range(1, notes + 1)):
        raise OutputError(f"checks には、確認事項 1〜{notes} のすべてに 1 つずつ答えてください")
    # 言っていることと判定が食い違うときは、採用しない側に倒す。
    accepted = (
        verdict == "accept"
        and raw["claim_holds"]
        and all(check["ok"] for check in checks)
        and not any(issue["severity"] == "blocker" for issue in issues)
    )
    return Review(
        accepted,
        tuple(issues),
        raw["claim_holds"],
        tuple(checks),
        _text(raw, "summary", "review"),
        parse_evidence(ws, raw) if accepted else {},
    )


# --- コミットメッセージ ---


def _header(kind: str, package: str, subject: str) -> str:
    scope = re.sub(r"[^a-z0-9-]+", "-", PurePosixPath(package).name.lower()).strip("-")
    subject = " ".join(subject.split()).rstrip(".")
    subject = re.sub(r"^\w+(\([^)]*\))?!?:\s*", "", subject)
    prefix = f"{kind}({scope}): "
    if len(prefix + subject) > HEADER_MAX:
        subject = textwrap.shorten(subject, HEADER_MAX - len(prefix), placeholder="")
    return prefix + (subject or "restructure without changing behavior")


def _wrap(text: str) -> str:
    return "\n".join(textwrap.wrap(" ".join(text.split()), BODY_WIDTH))


def commit_message(
    kind: str, package: str, subject: str, paragraphs: list[str], trailers: dict[str, str]
) -> str:
    body = [_wrap(paragraph) for paragraph in paragraphs if paragraph.strip()]
    lines = "\n".join(f"{key}: {value}" for key, value in trailers.items())
    return "\n\n".join([_header(kind, package, subject), *body, lines]) + "\n"
