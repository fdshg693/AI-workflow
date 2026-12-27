"""``FakeCore`` で、候補選びから採否・再開・レポートまでを通す。ゲートとテストは本物を使う。"""

from __future__ import annotations

import dataclasses
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentResult, CoreCapabilities
from agentflow.common.registry import Registry

from agentflow_workflows.auto_refactor import config, ledger, measure, testing
from agentflow_workflows.auto_refactor.agents import CONNECTORS
from agentflow_workflows.auto_refactor.campaign import Campaign
from agentflow_workflows.auto_refactor.proc import git
from agentflow_workflows.auto_refactor.settings import load_settings
from agentflow_workflows.auto_refactor.state import (
    ADOPTED,
    ANYWHERE,
    DISCARDED,
    REVERTED,
    SKIPPED,
    Focus,
    Store,
)
from agentflow_workflows.auto_refactor.workspace import open_workspace

from .conftest import CORE, OTHER, PACKAGE, make_gate_config, make_scope
from .test_samples import CLASSIFY, GOOD_CLASSIFY

CORE_PATH = f"{PACKAGE}/shapes/core.py"
REPORT_PATH = f"{PACKAGE}/shapes/report.py"
TESTS_PATH = f"{PACKAGE}/tests/test_more.py"
ROLE_TITLES = {
    "設計の問題を探す": "scout",
    "仕様を書く": "spec",
    "リファクタの前にテストを足す": "test",
    "仕様どおりにリファクタする": "refactor",
    "独立したレビュー": "review",
}


def answer(data, cost=0.1) -> FakeStep:
    text = f"確かめました。\n\n```json\n{json.dumps(data, ensure_ascii=False)}\n```\n"
    return FakeStep(result=AgentResult(status="success", text=text, cost_usd=cost, model="fake-1"))


def edits(path: str, old: str, new: str) -> FakeStep:
    def action(request) -> None:
        assert (request.workdir / path).resolve() in request.writable_paths
        file = request.workdir / path
        text = file.read_text(encoding="utf-8") if file.exists() else ""
        assert old in text
        file.write_text(text.replace(old, new, 1) if old else text + new, encoding="utf-8")

    return FakeStep(action=action, result=AgentResult("success", text="直した", cost_usd=0.1))


def failure(**kw) -> FakeStep:
    return FakeStep(result=AgentResult(**{"status": "failed", "cost_usd": 0.0, **kw}))


class Script(FakeCore):
    """役割ごとの台本。どの役割かは、システムプロンプトの見出しで見分ける。"""

    def __init__(self, **steps: list[FakeStep]):
        capabilities = CoreCapabilities(
            can_disable_shell=True,
            protection="post-check",
            system_prompt="native",
            write_scope=True,
        )
        super().__init__(capabilities=capabilities, limit_keys={"max_budget_usd": "float"})
        self.script = {role: list(items) for role, items in steps.items()}
        self.prompts: list[tuple[str, str]] = []

    async def run(self, request):
        role = next(r for title, r in ROLE_TITLES.items() if title in request.system_prompt)
        assert (request.access == "workspace-write") == (role in ("test", "refactor"))
        assert os.environ[CONNECTORS] == "false"  # アカウントのコネクタを見せない
        self.prompts.append((role, request.prompt))
        assert self.script.get(role), f"台本に無い呼び出し: {role}"
        self.steps = [self.script[role].pop(0)]
        return await super().run(request)

    def asked(self, role: str) -> list[str]:
        return [prompt for name, prompt in self.prompts if name == role]


def plan(path: str = CORE_PATH, function: str = "classify", **extra) -> dict:
    return {
        "decision": "do",
        "reason": "分岐が深い",
        "files": [path],
        "functions": [f"{path}::{function}"],
        "test_files": [TESTS_PATH],
        "steps": ["分ける"],
        "behaviors_to_keep": ["順序"],
        "claim": "大小の決め方がそれぞれ 1 つの関数になる",
        "commit": {
            "subject": f"untangle {function}",
            "problem": "Rules were nested.",
            "improvement": "Each rule has a name.",
        },
        **extra,
    }


SKIP = {"decision": "skip", "reason": "平らな分岐が並ぶだけ"}
NO_DESIGN = {"candidates": []}
REPORT_OLD = (
    '    count = len(items)\n    if count == 1:\n        text = "1 item"\n    else:\n'
    '        text = f"{count} items"\n    return "total: " + text\n'
)
REPORT_NEW = '    return "total: " + label(len(items))\n'


def review(accept: bool = True, checks: int = 0, **extra) -> dict:
    return {
        "verdict": "accept" if accept else "reject",
        "claim_holds": accept,
        "checks": [{"item": i + 1, "ok": True, "why": f"読んだ {i + 1}"} for i in range(checks)],
        "issues": []
        if accept
        else [{"severity": "blocker", "path": "a", "line": 1, "what": "順序が違う", "why": "x"}],
        "evidence": {
            "equivalence": ["呼び出し元は整数だけを渡す"],
            "tests": [f"{PACKAGE}/tests/test_shapes.py::test_classify"],
            "left_similar": [],
            "docs": ["shapes の説明は無い"],
        },
        "summary": "確かめた" if accept else "順序が変わる",
        **extra,
    }


def design(title: str, path: str, quote: str, line: int, **extra) -> dict:
    return {
        "title": title,
        "problem": "同じ規則が 2 か所にある",
        "harm": "単数形の規則を変えるとき",
        "after": "label だけが知る",
        "evidence": [{"path": path, "start": line, "end": line + 4, "quote": quote}],
        "claim": {"change": "文言", "places_before": ["a", "b"], "places_after": ["a"]},
        "changes_behavior": False,
        **extra,
    }


LABEL_TWICE = design("件数の文言が 2 か所", REPORT_PATH, "count = len(items)", 7)


@pytest.fixture(scope="module")
def shared_cache(tmp_path_factory):
    return tmp_path_factory.mktemp("cache")


def make_campaign(
    home: Path,
    tmp_path: Path,
    core: Script,
    scope: config.Scope,
    gate_config: config.GateConfig,
    focus: Focus = ANYWHERE,
    **limits,
) -> Campaign:
    values = {
        "max_cycles": 9,
        "max_cost_usd": 50,
        "max_minutes": 600,
        "max_consecutive_discards": 5,
        "checkpoint_every": 5,
    } | limits
    roles = "".join(
        f"[workflows.auto_refactor.components.{role}]\nlimits.timeout_seconds = 60\n"
        "limits.fake = { max_budget_usd = 1.0 }\n"
        for role in ("scout", "spec", "test", "refactor", "review")
    )
    path = tmp_path / "config.toml"
    path.write_text(
        '[models]\ndefault = "m"\n[models.m]\ncore = "fake"\nid = "fake-1"\nnote = "x"\n'
        "[workflows.auto_refactor]\n"
        + "".join(f"{key} = {value}\n" for key, value in values.items())
        + roles
    )
    waits: list[float] = []
    campaign = Campaign(
        open_workspace(home),
        Store(tmp_path / "evidence"),
        scope,
        gate_config,
        load_settings(path, registry=Registry(cores={"fake": core})),
        focus=focus,
        shared=tmp_path / "shared.jsonl",
        sleep=waits.append,
    )
    campaign.waits = waits
    return campaign


@pytest.fixture
def start(ws, scope, gate_config, shared_cache, tmp_path):
    """キャンペーンを作る関数。同じテストの中で 2 回呼ぶと再開になる。"""
    (ws.home / "cache").symlink_to(shared_cache)

    def make(core: Script, checkpoints: tuple = (), focus: Focus = ANYWHERE, **limits) -> Campaign:
        checked = dataclasses.replace(scope, checkpoints=checkpoints)
        return make_campaign(ws.home, tmp_path, core, checked, gate_config, focus, **limits)

    return make


def outcomes(state) -> list[tuple[str, str]]:
    return [(cycle.candidate["kind"], cycle.outcome) for cycle in state.cycles]


def test_both_kinds_are_adopted_and_reported(ws, start, tmp_path):
    core = Script(
        scout=[answer({"candidates": [LABEL_TWICE]})],
        spec=[answer(plan()), answer(plan(REPORT_PATH, "summary"))],
        refactor=[
            edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY),
            edits(REPORT_PATH, REPORT_OLD, REPORT_NEW),
        ],
        review=[answer(review(checks=n)) for n in (0, 0)],
    )
    # 見逃された不具合があると、レビューは番号ごとの答えを求められる。1 回目の答えが違えば聞き直す。
    core.script["review"] = _Reviews(core)
    state = start(core, max_cycles=2).run()
    assert outcomes(state) == [("metric", ADOPTED), ("design", ADOPTED)]
    assert state.stop_reason == "max_cycles" and state.unchecked() == state.cycles
    log = git(ws.repo_dir("libs"), "log", "-2", "--format=%B%x00").split("\0")
    assert log[1].strip().startswith("refactor(shapes): untangle classify\n\nRules were nested.")
    for line in ("Campaign: t1", "Cycle: 1", "Model: fake-1", "Gate: passed", "Review: accepted"):
        assert f"Auto-Refactor-{line}" in log[1]
    assert ws.dirty("libs") == [] and state.heads["libs"] == ws.rev("libs")
    home = tmp_path / "evidence"
    for name in ("candidate", "spec", "protection", "gate-1", "review-1", "result"):
        assert (home / f"cycles/01/{name}.json").is_file(), name
    assert "_large_value" in (home / "cycles/01/diff.patch").read_text()
    result = json.loads((home / "cycles/01/result.json").read_text())
    assert result["metrics"]["after"]["excess"] == 0 < result["metrics"]["before"]["excess"]
    call = result["calls"][0]
    assert (home / f"agents/runs/{call['run_id']}/iterations/01/prompt.md").is_file()
    text = (home / "report.md").read_text()
    assert "## 採用した変更の根拠" in text and "呼び出し元は整数だけを渡す" in text
    assert "test_shapes.py::test_classify" in text and "- 残した似た箇所\n  - なし" in text
    assert "- レビューが挙げたテスト（変えた部分を全部守っているとは限らない）\n  - " in text
    # 機械で決められなかった点は、答えと組にして根拠に載せ、見てほしい変更には混ぜない。
    reasons, attention = text.split("## 採用した変更の根拠")[1].split("## とくに見てほしい変更")
    attention = attention.split("\n## ")[0]
    assert "- 機械で決められなかった点と、レビューの答え\n  - " in reasons
    assert "_large_value" in reasons and " — 答え: 読んだ 1\n" in reasons
    assert "_large_value" not in attention and "読んだ" not in attention
    assert (
        f"1 個（行番号は変更前のコードのもの）: {CORE_PATH} の " in attention
        and "見逃" not in reasons
    )
    assert "採用 2" in text and "untangle classify" in text and "サイクル数の上限" in text
    assert state.totals["after"]["excess"] < state.totals["before"]["excess"]
    # 終わりには全テストを流さないので、取り込む前に要ることをはっきり書く。
    assert "サイクル 1, 2 の採用はまだ通していない" in text and "未確認の採用なし" not in text
    assert "just auto-refactor combine <新しい ID> t1" in text
    assert not (tmp_path / "shared.jsonl").exists()
    # レビューには、実装者の説明を渡さない。
    assert all("直した" not in prompt for prompt in core.asked("review"))


class _Reviews(list):
    """確認事項の数だけ答える、いつも採用のレビュー。"""

    def __init__(self, core: Script):
        super().__init__([None])
        self.core = core

    def pop(self, index=0):
        prompt = self.core.prompts[-1][1]
        body = prompt.split("## 確認事項")[1].split("## 差分")[0]
        count = sum(line[:1].isdigit() for line in body.splitlines())
        return answer(review(checks=count))


def accepting(**steps) -> Script:
    core = Script(**steps)
    core.script["review"] = _Reviews(core)
    return core


def test_named_function_is_handled_once(start, tmp_path):
    """名指しした関数は、過去に見送っていても 1 回だけ扱う。設計の候補は探さない。"""
    focus = Focus(function=f"{CORE_PATH}::_forgotten")
    past = start(Script(spec=[answer(SKIP)]), focus=focus)
    state = past.run()
    assert outcomes(state) == [("metric", SKIPPED)] and state.stop_reason == "no_candidates"
    assert state.cycles[0].candidate["function"] == "_forgotten"
    assert ledger.share(past.store.decisions, tmp_path / "shared.jsonl") == (1, 0)
    # 再開しても、もう扱わない。指定は保存したものを使う。
    state = start(Script()).run()
    assert len(state.cycles) == 1 and state.focus == focus
    report = (tmp_path / "evidence/report.md").read_text()
    assert f"- 対象: 関数 `{CORE_PATH}::_forgotten`" in report
    (tmp_path / "evidence").rename(tmp_path / "first")
    state = start(Script(spec=[answer(SKIP)]), focus=focus).run()
    assert outcomes(state) == [("metric", SKIPPED)]


def test_package_focus_limits_both_kinds(ws, start, monkeypatch):
    """指定の外からは選ばず、候補が残っている間は scout を足さない。"""
    first = design("表示", REPORT_PATH, "count = len(items)", 7)
    second = design("分類", CORE_PATH, "def classify", 4)
    core = Script(scout=[answer({"candidates": [first, second]})], spec=[answer(SKIP)] * 5)
    state = start(core, focus=Focus((PACKAGE,))).run()
    kinds = [kind for kind, _ in outcomes(state)]
    assert kinds == ["metric", "design", "metric", "design", "metric"]
    assert state.stop_reason == "no_candidates" and len(core.asked("scout")) == 1


def test_package_focus_ignores_other_packages(start):
    state = start(Script(), focus=Focus(("libs/other",))).run()
    assert state.cycles == [] and state.stop_reason == "no_candidates"


def test_problem_is_scouted_once_and_kept_in_order(ws, start, tmp_path):
    """説明文は scout に 1 回だけ渡し、返った順に扱う。採用で内容が変わっても読み直さない。"""
    second = design("分類", CORE_PATH, "def classify", 4)
    same = {**LABEL_TWICE, "title": "同じ根拠"}
    core = accepting(
        scout=[answer({"candidates": [LABEL_TWICE, second, same]})],
        spec=[answer(plan(REPORT_PATH, "summary")), answer(SKIP)],
        refactor=[edits(REPORT_PATH, REPORT_OLD, REPORT_NEW)],
    )
    state = start(core, focus=Focus((PACKAGE,), problem="単数形の規則が散っている")).run()
    assert outcomes(state) == [("design", ADOPTED), ("design", SKIPPED)]
    assert "件数の文言" in state.cycles[0].candidate["title"]
    assert state.stop_reason == "no_candidates"
    (prompt,) = core.asked("scout")
    assert "## 探す問題\n\n単数形の規則が散っている" in prompt
    assert [item["reason"] for item in state.dropped] == ["ほかの候補と根拠が重なる"]
    report = (tmp_path / "evidence/report.md").read_text()
    assert f"- 対象: パッケージ `{PACKAGE}` の問題「単数形の規則が散っている」" in report
    # scout 0.1 + 採用した 1 件（0.3）+ 見送り 0.1
    assert "- 採用 1 件あたり: $0.50（" in report
    assert "同じ根拠: ほかの候補と根拠が重なる" in report


def test_problem_without_candidates_needs_a_reason(start, tmp_path):
    core = Script(
        scout=[answer(NO_DESIGN), answer({**NO_DESIGN, "reason": "規則は label だけにある"})]
    )
    state = start(core, focus=Focus((PACKAGE,), problem="x")).run()
    assert state.cycles == [] and state.stop_reason == "no_candidates"
    assert "reason" in core.asked("scout")[1].split("前回の答えの誤り")[1]
    assert [item["reason"] for item in state.dropped] == ["規則は label だけにある"]
    report = (tmp_path / "evidence/report.md").read_text()
    assert f"## 候補にしなかったもの\n\n- {PACKAGE}: 規則は label だけにある" in report
    assert "- 採用 1 件あたり: 採用なし" in report


def test_problem_already_decided_is_explained(start, tmp_path):
    focus = Focus((PACKAGE,), problem="x")
    core = Script(scout=[answer({"candidates": [LABEL_TWICE]})], spec=[answer(SKIP)])
    first = start(core, focus=focus)
    first.run()
    ledger.share(first.store.decisions, tmp_path / "shared.jsonl")
    (tmp_path / "evidence").rename(tmp_path / "first")
    state = start(Script(scout=[answer({"candidates": [LABEL_TWICE]})]), focus=focus).run()
    assert state.cycles == []
    assert "過去に扱った（t1 の 1）: 平らな分岐" in state.dropped[0]["reason"]


def test_gate_failure_is_fixed_once(ws, start, tmp_path):
    broken = GOOD_CLASSIFY.replace("item > limit * 10", "item > limit * 11")
    core = accepting(
        spec=[answer(plan())],
        refactor=[
            edits(CORE_PATH, CLASSIFY, broken),
            edits(CORE_PATH, "limit * 11", "limit * 10"),
        ],
    )
    state = start(core, max_cycles=1).run()
    assert outcomes(state) == [("metric", ADOPTED)]
    second = core.asked("refactor")[1]
    assert "test_classify" in second and "limit * 11" in second  # 落ちたテストと、いまの差分
    # 採用したサイクルでも、途中の不合格は残る。変更があるので、直す役の答えは載せない。
    (failed,) = state.cycles[0].failures
    assert (failed["step"], failed["attempt"], failed["answer"]) == ("変更", 1, "")
    text = (tmp_path / "evidence/report.md").read_text()
    part = text.split("## 途中の不合格")[1].split("\n## ")[0]
    assert "- 1（採用）untangle classify\n  - 変更 1 回目\n    - behavior: " in part
    assert "test_classify" in part


REFUSAL = "指摘は誤りなので元に戻した"


def test_every_failure_of_a_discarded_cycle_is_reported(start, tmp_path):
    """レビューの指摘のあと、直す役が何も変えずに終えても、両方の経緯が report.md で分かる。"""
    undo = edits(CORE_PATH, GOOD_CLASSIFY, CLASSIFY)
    undo = FakeStep(action=undo.action, result=AgentResult("success", text=REFUSAL, cost_usd=0.1))
    core = Script(
        spec=[answer(plan())],
        refactor=[edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY), undo, answer("やはり変えない")],
    )
    core.script["review"] = _Rejecting(_Reviews(core), fail_first_check=True)
    state = start(core, max_cycles=1).run()
    (cycle,) = state.cycles
    assert cycle.outcome == DISCARDED and "変更がありません" in cycle.reason
    steps = [(f["step"], f["attempt"]) for f in cycle.failures]
    assert steps == [("レビュー", 1), ("変更", 2), ("変更", 3)]
    text = (tmp_path / "evidence/report.md").read_text()
    part = text.split("## 途中の不合格")[1].split("\n## ")[0]
    assert "[blocker] a:1 順序が違う" in part
    # 番号だけでは何のことか分からないので、確認事項の文も載せる。
    assert "確認事項 1 が満たされない: 要らない（確認事項: " in part and "_large_value" in part
    assert "scope: 変更がありません" in part
    assert f"何も変えなかった役の答え: {REFUSAL}" in part
    assert "やはり変えない" in part
    result = json.loads((tmp_path / "evidence/cycles/01/result.json").read_text())
    assert result["failures"] == cycle.failures


def test_a_restarted_cycle_forgets_the_interrupted_attempt(start, tmp_path):
    """中断した回の注意と不合格は、止まっている間だけ見せ、やり直しには持ち越さない。"""
    broken = GOOD_CLASSIFY.replace("item > limit * 10", "item > limit * 11")
    core = Script(
        spec=[answer(plan())],
        refactor=[edits(CORE_PATH, CLASSIFY, broken), failure(error_kind="auth")],
    )
    state = start(core).run()
    report = tmp_path / "evidence/report.md"
    assert state.stop_reason == "auth" and len(state.current.failures) == 1
    assert "途中で止めた（auth）" in report.read_text() and "## 途中の不合格" in report.read_text()
    spent = state.current.cost
    state = start(Script(spec=[answer(SKIP)]), max_cycles=1).run()
    (cycle,) = state.cycles
    assert cycle.outcome == SKIPPED and cycle.notes == cycle.failures == []
    assert "途中で止めた" not in report.read_text() and "## 途中の不合格" not in report.read_text()
    assert cycle.cost == pytest.approx(spent + 0.1)


def test_state_without_failures_can_be_loaded(start):
    """途中の不合格を残す前の版の状態も、再開で読める。"""
    campaign = start(Script(spec=[answer(SKIP)]), max_cycles=1)
    campaign.run()
    path = campaign.store.home / "state.json"
    data = json.loads(path.read_text())
    for cycle in data["cycles"]:
        del cycle["failures"]
    path.write_text(json.dumps(data))
    assert campaign.store.load().cycles[0].failures == []


def test_rejections_are_discarded_and_not_retried(ws, start, tmp_path):
    base = ws.rev("libs")
    change = edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY)
    core = Script(
        scout=[answer(NO_DESIGN)],
        spec=[answer(plan()), answer(SKIP), answer(SKIP)],
        refactor=[change, edits(CORE_PATH, "偶数はそのまま", "偶数はそのままで")],
    )
    reviews = _Reviews(core)
    core.script["review"] = _Rejecting(reviews)
    campaign = start(core)
    state = campaign.run()
    # 残りは未使用の関数 2 つ。それも済むと候補が尽きる。
    assert outcomes(state) == [("metric", DISCARDED), ("metric", SKIPPED), ("metric", SKIPPED)]
    assert state.stop_reason == "no_candidates"
    assert "順序が違う" in state.cycles[0].reason and "順序が違う" in core.asked("refactor")[1]
    assert ws.rev("libs") == base and ws.dirty("libs") == []
    # 台帳にあるので、次のキャンペーンでも選ばない。コードが変われば、また選べる。
    source = tmp_path / "evidence/decisions.jsonl"
    assert ledger.share(source, tmp_path / "shared.jsonl") == (3, 0)
    assert ledger.share(source, tmp_path / "shared.jsonl") == (0, 0)
    decision, *_ = ledger.load(tmp_path / "shared.jsonl")
    anchors = [ledger.Anchor(**a) for a in state.cycles[0].candidate["anchors"]]
    assert decision.covers("metric", anchors, ws.read)
    assert not decision.covers("design", anchors, ws.read)
    assert not decision.covers("metric", anchors, lambda p: ws.read(p).replace("large", "big"))


class _Rejecting(list):
    def __init__(self, inner: _Reviews, fail_first_check: bool = False):
        super().__init__([None])
        self.inner, self.fail_first_check = inner, fail_first_check

    def pop(self, index=0):
        step = self.inner.pop()
        data = json.loads(step.result.text.split("```json\n")[1].split("\n```")[0])
        if self.fail_first_check:
            data["checks"][0] |= {"ok": False, "why": "要らない"}
        return answer({**review(False), "checks": data["checks"]})


README_PATH = f"{PACKAGE}/README.md"
STALE = {
    "severity": "blocker",
    "path": README_PATH,
    "line": 1,
    "what": "説明が古い",
    "why": "_large_value が無い",
}


class _FollowUp(list):
    """1 回目は README の指摘で不採用、2 回目は前の回の指摘に ok と why で答える。"""

    def __init__(self, inner: _Reviews, ok: bool, why: str):
        super().__init__([None])
        self.inner, self.ok, self.why = inner, ok, why

    def pop(self, index=0):
        step = self.inner.pop()
        data = json.loads(step.result.text.split("```json\n")[1].split("\n```")[0])
        if len(self.inner.core.asked("review")) == 1:
            minor = {**STALE, "severity": "minor", "what": "名前が長い"}
            rejected = {**review(False), "claim_holds": True, "issues": [STALE, minor]}
            return answer({**rejected, "checks": data["checks"]})
        data["checks"][-1] |= {"ok": self.ok, "why": self.why}  # ゲートの確認事項の後ろに並ぶ
        return answer(data)


FIX_README = edits(README_PATH, "classify", "classify, _large_value")
TOUCH_CODE = edits(CORE_PATH, "項目を大きさで分ける。", "項目を、大きさで分ける。")


@pytest.mark.parametrize(
    ("fix", "ok", "why"),
    [
        (FIX_README, True, "README に足してある"),
        (TOUCH_CODE, False, "README は古いまま"),
        (TOUCH_CODE, True, "指摘が誤り: README は関数を挙げない"),
    ],
    ids=["fixed", "ignored", "mistaken"],
)
def test_the_next_review_answers_the_previous_findings(start, tmp_path, fix, ok, why):
    core = Script(spec=[answer(plan())], refactor=[edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY), fix])
    core.script["review"] = _FollowUp(_Reviews(core), ok, why)
    state = start(core, max_cycles=1).run()
    (cycle,) = state.cycles
    assert cycle.outcome == (ADOPTED if ok else DISCARDED)
    first, second = core.asked("review")
    asked = second.split("## 確認事項")[1].split("\n## ")[0]
    assert "前の回" not in first and "前の回の指摘（blocker）" in asked and "説明が古い" in asked
    assert "名前が長い" not in asked and "名前が長い" in second  # 軽微な指摘は見せるだけ
    assert f"足した文書\n\n- {README_PATH}" in second
    assert "直した" not in second  # 直す役の答えは、やり直しでも見せない
    assert README_PATH in core.asked("refactor")[1].split("## 書いてよいファイル")[1]
    text = (tmp_path / "evidence/report.md").read_text()
    if ok:
        reasons = text.split("## 採用した変更の根拠")[1].split("\n## ")[0]
        assert "前の回の指摘（blocker）" in reasons and f"— 答え: {why}" in reasons
    else:
        part = text.split("## 途中の不合格")[1].split("\n## ")[0]
        assert f"満たされない: {why}（確認事項: 前の回の指摘" in part


def test_previous_findings_survive_a_gate_failure(start):
    """レビューの後の手直しがゲートで落ちても、指摘と足した範囲を持ち越す。"""
    core = Script(
        spec=[answer(plan())],
        refactor=[
            edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY),
            edits(CORE_PATH, "item > limit * 10", "item > limit * 11"),
            FakeStep(
                action=lambda request: (
                    edits(CORE_PATH, "limit * 11", "limit * 10").action(request),
                    FIX_README.action(request),
                ),
                result=AgentResult("success", text="直した", cost_usd=0.1),
            ),
        ],
    )
    core.script["review"] = _FollowUp(_Reviews(core), True, "足してある")
    state = start(core, max_cycles=1).run()
    assert outcomes(state) == [("metric", ADOPTED)]
    third = core.asked("refactor")[2]
    assert "説明が古い" in third and "機械判定の不合格の理由" in third
    assert "説明が古い" in core.asked("review")[1]


UNGUARDED_TESTS = """\
from shapes.core import unguarded


def test_unguarded():
    assert [unguarded(n) for n in (3, 4, 5)] == [3, 8, 10]
"""


def test_tests_are_added_before_the_change(ws, start, tmp_path):
    line = CORE[: CORE.index("def unguarded")].count("\n") + 1
    candidate = design("倍にする規則", CORE_PATH, "def unguarded(value):", line)
    candidate["evidence"][0]["end"] = line + 3
    core = accepting(
        scout=[answer({"candidates": [candidate]})],
        spec=[answer(SKIP), answer(plan(CORE_PATH, "unguarded"))],
        test=[
            edits(TESTS_PATH, "", "from shapes.core import unguarded\n\nunguarded(4)\n"),
            edits(
                TESTS_PATH, "from shapes.core import unguarded\n\nunguarded(4)\n", UNGUARDED_TESTS
            ),
        ],
        refactor=[
            edits(
                CORE_PATH,
                "    if value > 3:\n        return value * 2\n    return value\n",
                "    return value * 2 if value > 3 else value\n",
            )
        ],
    )
    state = start(core, max_cycles=2).run()
    assert outcomes(state) == [("metric", SKIPPED), ("design", ADOPTED)], state.cycles[-1].reason
    subjects = git(ws.repo_dir("libs"), "log", "-2", "--format=%s").splitlines()
    assert subjects[1] == "test(shapes): cover unguarded before refactoring"
    assert len(state.cycles[1].commits) == 2
    assert "unguarded" in core.asked("test")[0].split("いま足りないこと")[1]
    # 変えたあとのゲートは、テストを足したときに測った結果を使う。
    gates = [
        json.loads((tmp_path / f"evidence/cycles/02/{n}.json").read_text())
        for n in ("gate-tests-2", "gate-1")
    ]
    first, last = (next(c["details"] for c in g["checks"] if c["name"] == "guard") for g in gates)
    assert last == {"before_change": first} and first[PACKAGE]["killed"]
    assert "tests/test_more.py" in core.asked("review")[0]


def _design_at(function: str) -> dict:
    line = CORE[: CORE.index(f"def {function}")].count("\n") + 1
    head = CORE.splitlines()[line - 1]
    return answer({"candidates": [design(f"{function} の置き場所", CORE_PATH, head, line)]})


def test_added_tests_must_not_call_a_moved_function(start, tmp_path):
    """移すだけの関数を元の場所で呼ぶテストを足すと、リファクタで消せなくなる。"""
    moved = plan(CORE_PATH, "unguarded", removed=[f"{CORE_PATH}::unguarded"])
    core = accepting(
        scout=[_design_at("unguarded")],
        spec=[answer(SKIP), answer(moved)],
        test=[edits(TESTS_PATH, "", UNGUARDED_TESTS), answer("変えない")],
    )
    state = start(core, max_cycles=2).run()
    assert outcomes(state)[1] == ("design", DISCARDED)
    assert "消える関数を直接使っている" in state.cycles[1].reason
    first, second = core.asked("test")
    assert f"- {CORE_PATH}::unguarded" in first.split("リファクタで消える関数")[1].split("##")[0]
    assert "消える関数を直接使っている" in second.split("いま足りないこと")[1]
    # 仕様を書く役には、新しい関数の上限を伝える。
    assert "引数: 5 個" in core.asked("spec")[0]


def test_tests_that_already_use_a_moved_function_may_stay(ws, start, tmp_path):
    """前からある使い方は、test_rewrites で import 先を直せるので止めない。"""
    path = f"{PACKAGE}/tests/test_shapes.py"
    moved = plan(
        CORE_PATH,
        "weakly_tested",
        removed=[f"{CORE_PATH}::weakly_tested"],
        test_files=[path],
        test_rewrites=[path],
    )
    added = (
        "def test_weak_values():\n"
        "    assert [weakly_tested(n, 0) for n in (4, 5, 6, 10, 11, 12)] == [4, 6, 6, 10, 10, 11]\n"
        "    assert weakly_tested(7, 2) == 9\n\n\ndef test_cli(capsys):"
    )
    core = accepting(
        scout=[_design_at("weakly_tested")],
        spec=[answer(SKIP), answer(moved)],
        test=[edits(path, "def test_cli(capsys):", added)],
        refactor=[edits(CORE_PATH, "total = total - 1", "total -= 1")],
    )
    state = start(core, max_cycles=2).run()
    assert outcomes(state)[1] == ("design", ADOPTED), state.cycles[1].reason


def test_scout_output_is_checked(start, tmp_path):
    good = design("a", REPORT_PATH, "count = len(items)", 7)
    core = Script(
        scout=[
            FakeStep(result=AgentResult("success", text="見つかりません", cost_usd=0.2)),
            answer(
                {
                    "candidates": [
                        good,
                        {**good, "title": "同じ根拠"},
                        design("引用が違う", REPORT_PATH, "no such line", 7),
                        design("行が無い", REPORT_PATH, "count", 900),
                        design("対象外", f"{PACKAGE}/shapes/frozen.py", "def fixed", 1),
                        {**good, "title": "不具合", "changes_behavior": True},
                        {**good, "claim": {**good["claim"], "places_after": ["a", "b"]}},
                    ]
                }
            ),
        ],
        spec=[answer(SKIP), answer(SKIP)],
    )
    state = start(core, max_cycles=2).run()
    assert outcomes(state) == [("metric", SKIPPED), ("design", SKIPPED)]
    assert [bug["title"] for bug in state.bugs] == ["libs/shapes: 不具合"]
    assert "前回の答えの誤り" in core.asked("scout")[1]
    (found,) = (tmp_path / "evidence/scouts").glob("*.json")
    assert len(json.loads(found.read_text())["rejected"]) == 4
    assert state.cost == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("limits", "reason", "calls"),
    [
        ({"max_cost_usd": 1}, "max_cost", 1),
        ({"max_cycles": 1}, "max_cycles", 1),
        ({"max_consecutive_discards": 1}, "consecutive_discards", 3),
    ],
)
def test_limits(start, limits, reason, calls):
    bad = {**plan(), "files": []}
    spec = [answer(SKIP)] if reason != "consecutive_discards" else [answer(bad), answer(bad)]
    core = Script(spec=spec, scout=[answer(NO_DESIGN)])
    state = start(core, **limits).run()
    assert state.stop_reason == reason
    assert len(core.prompts) <= calls


def test_waits_for_the_usage_limit_without_discarding(start):
    campaign = start(
        Script(
            spec=[
                failure(error_kind="usage_limit", retry_at=0),
                failure(error_kind="overloaded"),
                failure(error_kind="usage_limit"),
                answer(SKIP),
            ]
        ),
        max_cycles=1,
    )
    state = campaign.run()
    assert outcomes(state) == [("metric", SKIPPED)]
    assert campaign.waits == [60, 30, 900]


@pytest.mark.parametrize(
    ("steps", "reason"),
    [
        ([failure(error_kind="auth")], "auth"),
        ([failure(error_kind="overloaded") for _ in range(6)], "overloaded"),
        ([failure(), failure()], "agent_failed"),
        ([failure(error_kind="usage_limit", retry_at=9_999_999_999)], "max_minutes"),
    ],
)
def test_failures_that_stop_the_campaign(start, steps, reason):
    campaign = start(Script(spec=steps))
    state = campaign.run()
    assert state.stop_reason == reason and state.current is not None
    # 直ったあとに再開すると、同じ候補を最初からやり直す。
    title = state.current.candidate["title"]
    state = start(Script(spec=[answer(SKIP)]), max_cycles=1).run()
    assert outcomes(state) == [("metric", SKIPPED)]
    assert state.cycles[0].candidate["title"] == title


def test_agent_limits_discard_the_candidate(start):
    core = Script(spec=[failure(status="limit_exceeded", terminal_reason="max_turns")])
    state = start(core, max_consecutive_discards=1).run()
    assert outcomes(state) == [("metric", DISCARDED)] and "max_turns" in state.cycles[0].reason


def test_broken_environment_stops_without_blaming_the_candidate(start, tmp_path, monkeypatch):
    """採用済みの状態でも解析が動かないなら、候補を破棄にせず止め、直したあとにやり直す。"""
    broken = ["imports: not importable, skipped: x"]
    monkeypatch.setattr(measure, "environment_problems", lambda ws, gate: broken)
    limit = failure(status="limit_exceeded", terminal_reason="max_turns")
    state = start(Script(spec=[limit])).run()
    assert state.stop_reason == "environment" and "not importable" in state.stop_detail
    assert state.current is not None and not list(tmp_path.rglob("decisions.jsonl"))
    title = state.current.candidate["title"]

    broken.clear()
    state = start(Script(spec=[answer(SKIP)]), max_cycles=1).run()
    assert outcomes(state) == [("metric", SKIPPED)] and state.cycles[0].candidate["title"] == title


def run_until_killed(home: Path, tmp_path: Path) -> None:
    """1 件目を採用し、2 件目の編集中に自分へ SIGKILL を送る。別の Python プロセスで呼ぶ。"""

    def die(request) -> None:
        (request.workdir / REPORT_PATH).write_text("broken(", encoding="utf-8")
        os.kill(os.getpid(), signal.SIGKILL)

    core = accepting(
        spec=[answer(plan()), answer(plan(REPORT_PATH, "summary"))],
        scout=[answer({"candidates": [LABEL_TWICE]})],
        refactor=[edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY), FakeStep(action=die)],
    )
    campaign = make_campaign(home, tmp_path, core, make_scope(), make_gate_config(), max_cycles=2)
    with campaign.store.lock():
        campaign.run()


def test_resume_after_a_kill(ws, start, tmp_path):
    """1 件目を採用し、2 件目の編集中に SIGKILL されても、採用した状態から続けられる。"""
    # xdist のワーカーはスレッドを持ち、os.fork だと子が止まりうるので、新しいプロセスで動かす。
    code = (
        "import sys; from pathlib import Path; "
        f"from {__name__} import run_until_killed; "
        "run_until_killed(*map(Path, sys.argv[1:]))"
    )
    child = subprocess.run(
        [sys.executable, "-c", code, str(ws.home), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr
    assert ws.dirty("libs") == [REPORT_PATH]
    killed = Store(tmp_path / "evidence").load()
    assert killed.inflight["role"] == "refactor"
    second = accepting(
        spec=[answer(plan(REPORT_PATH, "summary"))],
        refactor=[edits(REPORT_PATH, REPORT_OLD, REPORT_NEW)],
    )
    resumed = start(second, max_cycles=2)
    with resumed.store.lock():
        state = resumed.run()
    assert outcomes(state) == [("metric", ADOPTED), ("design", ADOPTED)]
    assert state.cycles[0].commits == killed.cycles[0].commits
    assert len(state.runs) == 2
    # 落ちた呼び出しの費用は分からないので、上限（$1.0）まで使ったものとして数える。
    assert state.cycles[1].cost == pytest.approx(0.1 + 1.0 + 0.3)
    assert "上限の額で数えた" in (tmp_path / "evidence/report.md").read_text()


def test_checkpoint_blames_no_cycle_for_a_broken_environment(ws, start, tmp_path):
    """前に通った状態でも落ちる検査を、採用のせいにしない。直してから再開すると、採用が残る。"""
    outage = tmp_path / "outage"
    command = config.Command(
        "outage",
        ("{python}", "-c", f"import os, sys; sys.exit(os.path.exists({str(outage)!r}))"),
    )

    step = edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY)

    def edit_and_break(request) -> None:
        step.action(request)
        outage.touch()

    refactor = FakeStep(action=edit_and_break, result=step.result)
    core = accepting(spec=[answer(plan())], refactor=[refactor])
    state = start(core, checkpoints=(command,), max_cycles=1, checkpoint_every=1).run()
    assert outcomes(state) == [("metric", ADOPTED)]
    assert state.stop_reason == "checkpoint_failed" and "採用は外していない" in state.stop_detail
    assert state.good != state.heads

    outage.unlink()
    state = start(accepting(), checkpoints=(command,), max_cycles=1, checkpoint_every=1).run()
    assert outcomes(state) == [("metric", ADOPTED)]
    assert state.stop_reason == "max_cycles" and state.good == state.heads


def test_checkpoint_removes_only_the_culprit(ws, start):
    """ゲートでは分からない失敗を節目で見つけ、原因だけを外して、後の採用は積み直す。"""
    no_marker = config.Command(
        "marker",
        ("{python}", "-c", f"import sys; sys.exit('_large_value' in open('{CORE_PATH}').read())"),
    )
    core = accepting(
        scout=[answer({"candidates": [LABEL_TWICE]})],
        spec=[answer(plan()), answer(plan(REPORT_PATH, "summary"))],
        refactor=[
            edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY),
            edits(REPORT_PATH, REPORT_OLD, REPORT_NEW),
        ],
    )
    state = start(core, checkpoints=(no_marker,), max_cycles=2, checkpoint_every=2).run()
    assert outcomes(state) == [("metric", REVERTED), ("design", ADOPTED)]
    assert "marker" in state.cycles[0].reason
    assert state.heads["libs"] == state.cycles[1].commits[-1] == ws.rev("libs")
    assert "_large_value" not in ws.read(CORE_PATH) and REPORT_NEW in ws.read(REPORT_PATH)
    assert state.good == state.heads and state.stop_reason == "max_cycles"


def test_the_end_runs_no_checkpoint(start, tmp_path):
    """件数に達していない採用は、終わりでも、再開しても流さない。前の版で止まった run も同じ。"""
    ran = tmp_path / "ran"
    code = f"open({str(ran)!r}, 'a').write('x')"
    command = config.Command("count", ("{python}", "-c", code))
    core = accepting(spec=[answer(plan())], refactor=[edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY)])
    campaign = start(core, checkpoints=(command,), max_cycles=1)
    state = campaign.run()
    assert outcomes(state) == [("metric", ADOPTED)] and state.stop_reason == "max_cycles"
    assert state.totals["after"] and len(state.unchecked()) == 1
    measured = ran.read_text()  # 変更前の 1 回だけ
    state.stop_reason = "checkpoint_failed"
    campaign.store.save(state)
    state = start(Script(), checkpoints=(command,), max_cycles=1).run()
    assert state.stop_reason == "max_cycles" and ran.read_text() == measured == "x"


def test_focused_campaign_measures_the_rest_only_at_a_checkpoint(
    start, scope, other_tests, monkeypatch, tmp_path
):
    """対象外のグループは、採用が無ければ流さない。採用が壊せば、節目で外す。再開では測り直さない。"""
    grouped = dataclasses.replace(scope, groups=(config.Group(OTHER, OTHER),))
    other_tests(
        f"def test_marker():\n    assert '_large_value' not in Path({CORE_PATH!r}).read_text()\n"
    )
    ran = []
    real = testing.run_group

    def run_group(ws, group, **kw):
        ran.append(group.name)
        return real(ws, group, **kw)

    monkeypatch.setattr(testing, "run_group", run_group)

    def begin(core, **limits):
        campaign = start(core, focus=Focus((PACKAGE,)), **limits)
        campaign.scope = campaign.checkpoint.scope = campaign.runner.scope = grouped
        return campaign

    first = begin(Script(spec=[answer(SKIP)]), max_cycles=1).run()
    assert outcomes(first) == [("metric", SKIPPED)] and OTHER not in ran
    (tmp_path / "evidence").rename(tmp_path / "first")

    core = accepting(spec=[answer(plan())], refactor=[edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY)])
    state = begin(core, max_cycles=1, checkpoint_every=1).run()
    assert outcomes(state) == [("metric", REVERTED)] and "test_marker" in state.cycles[0].reason
    assert OTHER in ran and state.good == state.heads
    ran.clear()
    state = begin(Script(scout=[answer(NO_DESIGN)], spec=[answer(SKIP)]), max_cycles=2).run()
    assert outcomes(state)[1:] == [("metric", SKIPPED)] and ran == []
    (tmp_path / "evidence").rename(tmp_path / "second")

    # 読むものが変わらないと宣言したグループは流さず、流していないことを報告に書く。
    declared = config.Group(OTHER, OTHER, reads=("README.md",))
    grouped = dataclasses.replace(scope, groups=(declared,))
    core = accepting(spec=[answer(plan())], refactor=[edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY)])
    state = begin(core, max_cycles=1, checkpoint_every=1).run()
    assert outcomes(state) == [("metric", ADOPTED)] and OTHER not in ran
    # 途中の節目を通っていても、取り込む前の combine は要る。
    assert not state.unchecked()
    assert "取り込む前に combine が要る" in (tmp_path / "evidence/report.md").read_text()
    assert f"{OTHER}: 流していない" in (tmp_path / "evidence/report.md").read_text()


def test_damaged_clone_stops_the_checkpoint(ws, start, other_tests, scope, tmp_path):
    """途中で壊れた環境では、採用を外さず、合格にもせずに止まる。直して再開すると通る。"""
    grouped = dataclasses.replace(scope, groups=(config.Group(OTHER, OTHER),))
    other_tests("def test_env():\n    assert not Path('.venv/broken').exists()\n")
    broken = ws.root / ".venv/broken"
    step = edits(CORE_PATH, CLASSIFY, GOOD_CLASSIFY)

    def damage(request) -> None:
        step.action(request)
        broken.touch()

    core = accepting(spec=[answer(plan())], refactor=[FakeStep(action=damage, result=step.result)])
    for script in (core, Script()):
        campaign = start(script, focus=Focus((PACKAGE,)), max_cycles=1, checkpoint_every=1)
        campaign.scope = campaign.checkpoint.scope = campaign.runner.scope = grouped
        state = campaign.run()
        assert outcomes(state) == [("metric", ADOPTED)]
        if script is core:
            assert state.stop_reason == "environment" and "test_env" in state.stop_detail
            assert "まだ通していない" in (tmp_path / "evidence/report.md").read_text()
            broken.unlink()
    assert state.stop_reason == "max_cycles" and state.good == state.heads
