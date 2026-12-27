"""ループの部品: 台帳・仕様とレビューの検証・コミットメッセージ・設定・状態。"""

from __future__ import annotations

import dataclasses
import json
import os

import pytest
from agentflow.common.fake_core import FakeCore
from agentflow.common.registry import Registry

from agentflow_workflows.auto_refactor import candidates, cli, ledger
from agentflow_workflows.auto_refactor.agents import (
    CONNECTORS,
    OutputError,
    last_json,
    without_connectors,
)
from agentflow_workflows.auto_refactor.config import (
    PROJECT_DIR,
    ConfigError,
    Exclusion,
    Generator,
    Spec,
)
from agentflow_workflows.auto_refactor.measure import Measurement
from agentflow_workflows.auto_refactor.plan import (
    commit_message,
    direct_uses,
    follow_up,
    parse_plan,
    parse_review,
)
from agentflow_workflows.auto_refactor.settings import load_settings
from agentflow_workflows.auto_refactor.state import Focus, State, Store
from agentflow_workflows.auto_refactor.workspace import WorkspaceError, open_workspace, unlock

from .conftest import CORE, PACKAGE, write
from .test_campaign import CORE_PATH, LABEL_TWICE, REPORT_PATH, TESTS_PATH, plan, review

METRIC = {
    "kind": "metric",
    "repo": "libs",
    "package": PACKAGE,
    "anchors": [{"path": CORE_PATH, "start": 4, "end": 28, "digest": "x"}],
}


# --- 台帳 ---


def test_anchor_follows_moved_code():
    text = "a\nb\nc\nd\n"
    anchor = ledger.make_anchor("f.py", text, 2, 3)
    assert ledger.locate(anchor, "x\ny\n" + text).start == 4
    assert ledger.locate(anchor, "a\nb\nC\nd\n") is None
    assert ledger.locate(anchor, None) is None
    twice = ledger.locate(anchor, "b\nc\n\n\n\nb\nc\n")
    assert (twice.start, twice.end) == (1, 2)  # 同じものが 2 つあれば、近いほう


def test_overlap_is_a_share_of_the_evidence():
    a, b, c = (ledger.Anchor("f.py", n, n + 2, "") for n in (1, 3, 10))
    assert ledger.overlap([a, c], [b]) == 0.5
    assert ledger.overlap([a], [ledger.Anchor("g.py", 1, 9, "")]) == 0
    assert ledger.overlap([], [a]) == 0


def test_excluded_decisions_are_remembered_but_not_applied(tmp_path, monkeypatch, capsys):
    text = "a\nb\nc\n"
    source, target = tmp_path / "c1" / "decisions.jsonl", tmp_path / "shared.jsonl"
    found = [
        {
            "kind": "metric",
            "title": str(n),
            "anchors": [vars(ledger.make_anchor("f.py", text, n, n))],
        }
        for n in (1, 2, 3)
    ]
    ledger.append(
        source,
        [
            ledger.decide(c, "discarded", "x", campaign="c1", cycle=n)
            for n, c in enumerate(found, 1)
        ],
    )

    def live() -> list[int]:
        return [
            d.cycle
            for d in ledger.load(target)
            if d.covers("metric", list(d.anchors), lambda path: text)
        ]

    assert ledger.share(source, target, [2]) == (2, 1) and live() == [1, 3]
    assert ledger.share(source, target) == (0, 0) and live() == [1, 3]  # 流し直しても足さない
    assert ledger.share(source, target, [3]) == (0, 1) and live() == [1]  # 写したあとでも外せる
    assert len(ledger.load(target)) == 3
    with pytest.raises(ValueError, match="9"):
        ledger.share(source, target, [9])
    monkeypatch.setattr(ledger, "SHARED", tmp_path / "other.jsonl")
    base = ["--evidence", str(tmp_path), "share-decisions"]
    assert cli.main([*base, "c1", "--exclude", "1", "2"]) == 0
    assert "1 件を足し、2 件を外しました" in capsys.readouterr().out
    assert cli.main([*base, "typo"]) == 2


# --- 指標の候補 ---


def finding(tool, rule, line, category="complexity", value=20.0, path=CORE_PATH, symbol="classify"):
    return {
        "tool": tool,
        "rule": rule,
        "path": path,
        "line": line,
        "category": category,
        "message": "m",
        "symbol": symbol,
        "value": value,
    }


def test_metric_candidates_group_by_function(ws, scope, gate_config):
    line = CORE[: CORE.index("def classify")].count("\n") + 1
    measured = Measurement(
        findings=[
            finding("lizard", "cognitive-complexity", line),
            finding("ruff", "PLR0912", line),
            finding("ruff", "PLR0913", 1, symbol=None),  # 引数の数だけなら候補にしない
            finding("ruff", "C901", 1, path=TESTS_PATH),
            finding("ruff", "C901", 1, path=f"{PACKAGE}/shapes/frozen.py"),
            finding("knip", "unused-file", None, "unused"),
            finding("size", "large-file", 1, "size"),
        ],
        functions=[{"path": CORE_PATH, "start": line, "end": line + 24}],
    )
    args = (ws, scope, gate_config, measured, {CORE_PATH: 3})
    (found,) = candidates.metric_candidates(*args, {CORE_PATH: (list(range(100)), [])})
    assert [t["rule"] for t in found["targets"]] == ["cognitive-complexity"]
    assert len(found["findings"]) == 2 and found["function"] == "classify"
    assert found["score"] == 60 and found["repo"] == "libs"
    (weak,) = candidates.metric_candidates(*args, {})
    assert weak["score"] == 18  # テストが足りないものは後に回す


def test_metric_candidates_skip_intentional_copies(ws, scope, gate_config):
    """片方だけ変えるとゲートが必ず止めるので、費用をかける前に外す。"""
    line = CORE[: CORE.index("def classify")].count("\n") + 1
    copy = finding("jscpd", "intentional-copy", line + 24, "intentional-copy", 5.0, symbol=None)
    functions = [{"path": CORE_PATH, "start": line, "end": line + 24}]
    for start, count in ((line + 24, 0), (line + 25, 1)):
        findings = [finding("ruff", "C901", line), {**copy, "line": start}]
        measured = Measurement(findings=findings, functions=functions)
        found = candidates.metric_candidates(ws, scope, gate_config, measured, {}, {})
        assert len(found) == count, start


def test_scout_candidates_skip_intentional_copies(ws, scope):
    raw = {"candidates": [LABEL_TWICE]}
    for copied, kept in (((11, 20), 0), ((12, 20), 1)):
        found = candidates.parse_scout(ws, scope, PACKAGE, raw, {REPORT_PATH: [copied]})
        assert len(found["candidates"]) == kept
    assert not found["rejected"]


def test_package_focus_keeps_evidence_inside(ws, scope):
    raw = {"candidates": [LABEL_TWICE]}
    for focus, kept in (
        (Focus((PACKAGE,)), 1),
        (Focus(("libs/other",)), 0),
        (Focus(("libs/other",), problem="x"), 1),  # 説明文の問題は、使う側にも及んでよい
    ):
        found = candidates.limit_to(candidates.parse_scout(ws, scope, PACKAGE, raw), raw, focus)
        assert len(found["candidates"]) == kept
        assert ["外にある" in item["reason"] for item in found["rejected"]] == [True] * (1 - kept)


def test_candidates_are_spread_over_packages():
    found = [{"package": p, "score": s} for p, s in (("a", 90), ("a", 80), ("b", 50))]
    assert [c["score"] for c in candidates.spread(found, {})] == [90, 80, 50]
    assert [c["score"] for c in candidates.spread(found, {"a": 1})] == [50, 90, 80]


# --- 対象の指定 ---


@pytest.mark.parametrize(
    ("focus", "message"),
    [
        (Focus(("libs/nope",)), "指定できるもの: libs/shapes"),
        (Focus(function="libs/shapes/shapes/nope.py::f"), "ファイルがありません"),
        (Focus(function=f"{PACKAGE}/shapes/frozen.py::fixed"), "対象外です（テスト用の対象外）"),
        (Focus(function=f"{PACKAGE}/tests/test_shapes.py::test_label"), "テスト"),
        (Focus(function="README.md::x"), "Python のコードではない"),
        (Focus(function=f"{CORE_PATH}::nope"), "その関数がありません"),
        (Focus(function=f"{CORE_PATH}::label"), "指摘がありません"),
    ],
)
def test_impossible_focus_is_refused(ws, scope, gate_config, focus, message):
    with pytest.raises(ConfigError, match=message):
        candidates.check_focus(ws, scope, gate_config, focus)


def test_focus_explains_copies_and_findings_not_targeted(ws, scope, gate_config, monkeypatch):
    line = CORE[: CORE.index("def classify")].count("\n") + 1
    copy = finding("jscpd", "intentional-copy", line, "intentional-copy", 5.0, symbol=None)
    functions = [{"path": CORE_PATH, "start": line, "end": line + 24}]
    focus = Focus(function=f"{CORE_PATH}::classify")

    def check(*findings):
        measured = Measurement(findings=list(findings), functions=functions)
        monkeypatch.setattr(candidates, "measure", lambda ws, gate: measured)
        candidates.check_focus(ws, scope, gate_config, focus)

    check(finding("ruff", "C901", line))
    with pytest.raises(ConfigError, match="意図的な複製"):
        check(finding("ruff", "C901", line), copy)
    with pytest.raises(ConfigError, match="扱わない指摘だけがある: ruff:PLR0913"):
        check(finding("ruff", "PLR0913", line))
    monkeypatch.setattr(candidates, "measure", lambda ws, gate: Measurement(errors=["壊れた"]))
    with pytest.raises(WorkspaceError, match="壊れた"):
        candidates.check_focus(ws, scope, gate_config, focus)


def test_focus_is_kept_in_the_state(tmp_path):
    store = Store(tmp_path)
    state = State("c", {}, {}, {}, focus=Focus(("a", "b"), problem="x"))
    store.save(state)
    assert store.load() == state
    old = json.loads((tmp_path / "state.json").read_text())
    del old["focus"]  # 指定ができる前の状態
    (tmp_path / "state.json").write_text(json.dumps(old))
    assert store.load().focus == Focus() and not store.load().focus


# --- 仕様とレビュー ---


def test_plan_is_accepted_and_turned_into_a_spec(ws, scope):
    parsed = parse_plan(ws, scope, METRIC, plan())
    spec = parsed.spec({**METRIC, "targets": []})
    assert spec.files == (CORE_PATH,) and parsed.test_spec(METRIC).guard == parsed.functions
    assert "commit" not in parsed.to_prompt() and "reason" not in parsed.to_prompt()
    assert parse_plan(ws, scope, METRIC, {"decision": "bug", "reason": "x"}).decision == "bug"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"decision": "maybe"}, "decision"),
        ({"files": []}, "files"),
        ({"files": [REPORT_PATH], "functions": []}, "指摘のあるファイル"),
        ({"files": [CORE_PATH, "README.md"]}, "の外のファイル"),
        ({"files": [CORE_PATH, "libs/../README.md"]}, "相対パス"),
        ({"files": [CORE_PATH, f"{PACKAGE}/shapes/frozen.py"]}, "対象外"),
        ({"files": [CORE_PATH, TESTS_PATH]}, "テストは書けません"),
        ({"files": [CORE_PATH, "libs/other/x.py"]}, "起動方法"),
        ({"functions": [f"{CORE_PATH}::nope"]}, "その関数がありません"),
        ({"functions": [f"{REPORT_PATH}::summary"]}, "files に無い"),
        ({"test_files": [f"{PACKAGE}/shapes/more.py"]}, "テストのファイルではありません"),
        ({"test_rewrites": [TESTS_PATH]}, "ファイルがありません"),
        ({"allowed_surface": ["help:shapes"]}, "allowed_surface"),
        ({"commit": {"subject": "x"}}, "commit.problem"),
        ({"steps": "one"}, "steps"),
        ({"removed": [f"{CORE_PATH}::label"]}, "functions の一部"),
        ({"removed": [f"{CORE_PATH}::classify"]}, "直接使っています"),
    ],
)
def test_bad_plans(ws, scope, change, message):
    with pytest.raises(OutputError, match=message):
        parse_plan(ws, scope, METRIC, {**plan(), **change})


def test_plan_must_not_change_an_intentional_copy(ws, scope):
    """仕様の関数が複製の範囲にかかれば、直させる。同じファイルのほかの関数は変えてよい。"""
    start = CORE[: CORE.index("def label")].count("\n") + 1
    copies = {CORE_PATH: [(start, start + 3)]}
    assert parse_plan(ws, scope, METRIC, plan(), copies).decision == "do"
    with pytest.raises(OutputError, match="意図的な複製"):
        parse_plan(ws, scope, METRIC, plan(CORE_PATH, "label"), copies)


def test_direct_uses_of_removed_functions(ws):
    path = f"{PACKAGE}/tests/test_new.py"
    write(
        ws.root,
        {
            path: "from shapes import cli\nfrom shapes.core import label\n\n\n"
            "def test_a(monkeypatch):\n    monkeypatch.setattr('shapes.core._hidden', 1)\n"
            "    cli.load()\n    label(1)\n"
        },
    )

    def uses(*names):
        return direct_uses(ws, [path], tuple(f"{CORE_PATH}::{name}" for name in names))

    assert uses("label", "_hidden", "_other") == [
        f"{path} が _hidden を使う",
        f"{path} が label を使う",
    ]
    assert uses("load") == []  # ありふれた公開の名前は、import していなければ数えない
    assert uses() == []


def test_moved_function_needs_its_tests_in_rewrites(ws, scope):
    """移すだけの関数も removed に書く。既存のテストの import 先は、test_rewrites なら直せる。"""
    moved = {**plan(), "removed": [f"{CORE_PATH}::classify"]}
    with pytest.raises(OutputError, match="test_rewrites に書き"):
        parse_plan(ws, scope, METRIC, moved)
    users = [
        f.relative_to(ws.root).as_posix()
        for f in (ws.root / PACKAGE / "tests").glob("*.py")
        if "classify" in f.read_text(encoding="utf-8")
    ]
    assert parse_plan(ws, scope, METRIC, {**moved, "test_rewrites": users}).removed


def test_review_must_answer_every_note(ws):
    assert parse_review(ws, review(checks=2), 2).accepted
    for notes in (1, 3):
        with pytest.raises(OutputError, match="checks"):
            parse_review(ws, review(checks=2), notes)


def test_contradicting_reviews_are_rejections(ws):
    blocker = {"severity": "blocker", "path": "a", "line": 1, "what": "w", "why": "y"}
    failed = {"item": 1, "ok": False, "why": "意味が無い"}
    assert not parse_review(ws, review(issues=[blocker]), 0).accepted
    assert not parse_review(ws, review(claim_holds=False), 0).accepted
    result = parse_review(ws, {**review(), "checks": [failed]}, 1)
    assert not result.accepted and "意味が無い" in result.feedback()


def _issue(path: str, severity: str = "blocker", what: str = "一覧に\n無い") -> dict:
    return {"severity": severity, "path": path, "line": 3, "what": what, "why": "古い"}


def _follow(ws, scope, notes=(), files=(CORE_PATH,), **raw):
    data = {**review(False), "claim_holds": True, "issues": [], **raw}
    spec = Spec("design", "libs", tuple(files))
    found = follow_up(ws, scope, spec, parse_review(ws, data, len(notes)), notes)
    return found, found.widen(spec)


def test_rejections_become_questions_for_the_next_review(ws, scope):
    checks = [{"item": 2, "ok": False, "why": "要らない"}, {"item": 1, "ok": True, "why": "y"}]
    issues = [_issue(CORE_PATH), _issue(CORE_PATH, "minor", "名前")]
    found, _ = _follow(ws, scope, ("関数 a", "関数 b"), checks=checks, issues=issues)
    # 番号は回ごとに変わるので文で渡す。番号付きの一覧に並べるので 1 行にする。
    assert found.notes == (
        f"前の回の指摘（blocker）: {CORE_PATH}:3 一覧に 無い（古い）",
        "前の回で満たされなかった確認事項: 関数 b（理由: 要らない）",
    )
    assert found.hints == (f"前の回の指摘（minor）: {CORE_PATH}:3 名前（古い）",)
    found, _ = _follow(ws, scope, claim_holds=False, summary="害が残る")
    assert len(found.notes) == 1 and "主張した改善が起きていない" in found.notes[0]
    assert "害が残る" in found.notes[0]


def test_a_rejection_with_only_a_reason_still_has_to_be_answered(ws, scope):
    found, _ = _follow(ws, scope, issues=[_issue("a", "minor", "名前")], summary="層が増えた")
    assert found.notes[0] == "前の回の不採用の理由: 層が増えた"
    assert "名前" in found.notes[1] and found.hints == ()


def test_only_existing_documents_are_added_to_the_scope(ws, scope):
    readme = f"{PACKAGE}/README.md"
    extra = {name: "x\n" for name in ("tests/AGENTS.md", "frozen.md", "made.md", "docs/a.md")}
    write(ws.root / PACKAGE, extra)
    (ws.root / PACKAGE / "link.md").symlink_to("README.md")
    ws.stage("libs")
    ws.commit("libs", "docs: add\n")
    write(ws.root / PACKAGE, {"untracked.md": "x\n"})
    scope = dataclasses.replace(
        scope,
        exclusions=(Exclusion(("*/frozen.md",), "対象外"),),
        generators=(Generator(("*.py",), ("*/made.md",), ("true",)),),
    )
    refused = [
        "README.md",  # 別のリポジトリ
        REPORT_PATH,  # コード
        "",
        "../x.md",
        str(ws.root / readme),
        *(
            f"{PACKAGE}/{name}"
            for name in (
                "tests/AGENTS.md",
                "frozen.md",
                "made.md",
                "link.md",
                "untracked.md",
                "none.md",
            )
        ),
    ]
    added = [readme, readme, f"{PACKAGE}/docs/a.md"]
    issues = [_issue(path) for path in (*refused, *added)]
    found, spec = _follow(ws, scope, issues=issues)
    assert found.docs == (readme, f"{PACKAGE}/docs/a.md")
    assert spec.files == (CORE_PATH, *found.docs)
    assert len(found.notes) == len(issues)  # 足せない文書への指摘にも答えさせる
    assert _follow(ws, scope, issues=[_issue(readme, "minor")])[0].docs == ()
    assert _follow(ws, scope, files=(readme,), issues=[_issue(readme)])[0].docs == ()


def test_accepting_reviews_need_checkable_evidence(ws):
    good = review()["evidence"]
    assert parse_review(ws, review(), 0).evidence == good
    tests = f"{PACKAGE}/tests/test_shapes.py"
    for bad in (
        None,
        {**good, "equivalence": []},
        {**good, "docs": []},
        {**good, "tests": [tests]},
        {**good, "tests": [f"{tests}::test_nope"]},
        {**good, "tests": ["../tests/test_x.py::test_x"]},
        {**good, "tests": [f"{CORE_PATH}::classify"]},
    ):
        with pytest.raises(OutputError, match="evidence"):
            parse_review(ws, review(evidence=bad), 0)
    assert parse_review(ws, review(False, evidence=None), 0).evidence == {}


@pytest.mark.parametrize("before", [None, "true"])
def test_connectors_are_hidden_only_during_a_call(monkeypatch, before):
    monkeypatch.delenv(CONNECTORS, raising=False)
    if before is not None:
        monkeypatch.setenv(CONNECTORS, before)
    with pytest.raises(KeyError), without_connectors():
        assert os.environ[CONNECTORS] == "false"
        raise KeyError
    assert os.environ.get(CONNECTORS) == before


def test_last_json():
    assert last_json('```json\n{"a": 1}\n```\nと\n```json\n{"b": "`x`"}\n```') == {"b": "`x`"}
    for text in ("none", "```json\n{\n```"):
        with pytest.raises(OutputError):
            last_json(text)


# --- コミットメッセージ ---


def test_commit_message_fits_commitlint():
    text = commit_message(
        "refactor",
        "tools/My_Tool",
        f"refactor(x): split {'word ' * 40}.",
        ["長い" * 80],
        {"A": "1"},
    )
    header, blank, *body = text.splitlines()
    assert header.startswith("refactor(my-tool): split word") and not header.endswith((".", " "))
    assert blank == "" and body[-1] == "A: 1" and body[-2] == ""
    assert all(len(line) <= 100 for line in (header, *body))


# --- 設定と状態 ---


def test_example_config_loads():
    settings = load_settings(PROJECT_DIR / "config.example.toml")
    assert settings.max_cycles == 6
    assert {settings.resolve(r).model.id for r in ("scout", "review")} == {"claude-sonnet-5-6"}


def test_cores_without_a_cost_cap_or_write_scope_are_refused(tmp_path):
    with pytest.raises(ConfigError, match="config.example.toml"):
        load_settings(tmp_path / "missing.toml")
    text = (PROJECT_DIR / "config.example.toml").read_text(encoding="utf-8")
    text = text.replace('core = "claude"', 'core = "fake"').replace("limits.claude", "limits.fake")
    path = tmp_path / "config.toml"
    path.write_text(text)
    keys = {"max_turns": "int", "max_budget_usd": "float"}
    with pytest.raises(ConfigError, match="書き込み先を制限"):
        load_settings(path, registry=Registry(cores={"fake": FakeCore(limit_keys=keys)}))
    path.write_text(text.replace("max_budget_usd", "max_tokens"))
    keys = {"max_turns": "int", "max_tokens": "float"}
    with pytest.raises(ConfigError, match="費用の上限"):
        load_settings(path, registry=Registry(cores={"fake": FakeCore(limit_keys=keys)}))


def test_lock_refuses_a_second_process(tmp_path):
    store = Store(tmp_path / "c")
    with store.lock(), pytest.raises(WorkspaceError, match="実行中"), store.lock():
        pass
    with store.lock():
        pass


def test_unlock_removes_stale_git_locks(ws):
    lock = ws.root / ".git/modules/libs/index.lock"
    lock.touch()
    unlock(ws.home)
    assert not lock.exists() and open_workspace(ws.home) == ws


def test_cli_checks_before_cloning(tmp_path, capsys):
    base = ["--home", str(tmp_path / "home"), "--evidence", str(tmp_path / "evidence")]
    config = ["--config", str(PROJECT_DIR / "config.example.toml")]
    assert cli.main([*base, "resume", "x", *config]) == 2
    assert "キャンペーンがありません" in capsys.readouterr().err
    assert cli.main([*base, "run", "x", *config, "--max-cost", "0"]) == 2
    assert cli.main([*base, "run", "x", "--config", str(tmp_path / "none.toml")]) == 2
    empty, text = tmp_path / "empty.md", tmp_path / "problem.md"
    empty.write_text(" \n")
    text.write_text("規則が散っている\n")
    for bad in (
        ["--function", "a.py"],
        ["--function", "a.py::f", "--package", "a"],
        ["--problem", str(text)],
        ["--problem", str(text), "--package", "a", "--package", "b"],
        ["--problem", str(empty), "--package", "a"],
        ["--problem", str(tmp_path / "none.md"), "--package", "a"],
    ):
        assert cli.main([*base, "run", "x", *config, *bad]) == 2
    assert not (tmp_path / "home").exists()
