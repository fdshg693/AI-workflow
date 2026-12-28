"""``trial``: 見本の差分を、本番と同じゲートとレビューに通す。"""

from __future__ import annotations

import dataclasses
import json
import subprocess

from agentflow.common.registry import Registry

from agentflow_workflows.auto_refactor import trial
from agentflow_workflows.auto_refactor.settings import load_settings
from agentflow_workflows.auto_refactor.state import Store

from .conftest import CORE, PACKAGE
from .test_campaign import CORE_PATH, Script, answer, plan, review
from .test_samples import CLASSIFY, GOOD_CLASSIFY

CONFIG = (
    '[models]\ndefault = "m"\n[models.m]\ncore = "fake"\nid = "fake-1"\nnote = "x"\n'
    "[workflows.auto_refactor]\nmax_cycles = 9\nmax_cost_usd = 50\nmax_minutes = 60\n"
    "max_consecutive_discards = 5\ncheckpoint_every = 5\n"
) + "".join(
    f"[workflows.auto_refactor.components.{role}]\nlimits.timeout_seconds = 60\n"
    "limits.fake = { max_budget_usd = 1.0 }\n"
    for role in ("scout", "spec", "test", "refactor", "review")
)


def _patch(ws, new: str) -> str:
    """classify を new に替えた差分。クローンは元に戻す。"""
    path = ws.root / CORE_PATH
    path.write_text(CORE.replace(CLASSIFY, new), encoding="utf-8")
    text = ws.diff("libs")
    ws.reset()
    return text


def test_samples_can_carry_the_previous_review(ws, scope, gate_config, tmp_path):
    """前の回の指摘に答えさせ、指摘された文書の変更を範囲外にしない。"""
    folder = tmp_path / "trials" / "readme"
    folder.mkdir(parents=True)
    readme = ws.root / PACKAGE / "README.md"
    readme.write_text("- `core.py`: classify, _large_value\n", encoding="utf-8")
    (folder / "fixed.patch").write_text(_patch(ws, GOOD_CLASSIFY), encoding="utf-8")
    (folder / "stale.patch").write_text(_patch(ws, GOOD_CLASSIFY), encoding="utf-8")
    issue = {
        "severity": "blocker",
        "path": f"{PACKAGE}/README.md",
        "line": 1,
        "what": "説明が古い",
        "why": "x",
    }
    previous = {**review(accept=False), "claim_holds": True, "issues": [issue]}
    candidate = {
        "kind": "design",
        "title": "t",
        "repo": "libs",
        "package": PACKAGE,
        "anchors": [{"path": CORE_PATH, "start": 4, "end": 27, "digest": ""}],
    }
    variants = [
        {"patch": "fixed.patch", "previous": previous},
        {"patch": "fixed.patch"},
        {"patch": "stale.patch", "defect": "README が古い", "previous": previous},
    ]
    data = {"candidate": candidate, "plan": plan(), "variants": variants}
    (folder / "case.json").write_text(json.dumps(data), encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text(CONFIG, encoding="utf-8")
    unanswered = review(checks=3)
    unanswered["checks"][-1] |= {"ok": False, "why": "README に無い"}
    core = Script(review=[answer(review(checks=3)), answer(unanswered)])
    settings = load_settings(config, registry=Registry(cores={"fake": core}))
    runner = trial.Trial(ws, Store(tmp_path / "evidence"), scope, gate_config, settings)
    cases = trial.load_cases([], tmp_path / "trials")
    fixed, unscoped, stale = cases
    unscoped = dataclasses.replace(unscoped, case="other")
    results = runner.run([fixed, unscoped, stale])
    assert [(r["accepted"], r["stopped_by"]) for r in results] == [
        (True, ""),
        (False, "scope"),
        (False, "review"),
    ]
    assert "説明が古い" in core.asked("review")[0] and "README に無い" in results[2]["why"]


def test_trial_judges_each_variant_once(ws, scope, gate_config, tmp_path):
    folder = tmp_path / "trials" / "classify"
    folder.mkdir(parents=True)
    patches = {
        "good.patch": GOOD_CLASSIFY,
        "order.patch": GOOD_CLASSIFY.replace("return small, large", "return large, small"),
        "claim.patch": GOOD_CLASSIFY.replace("項目を大きさで分ける。", "項目を分ける。"),
    }
    for name, new in patches.items():
        (folder / name).write_text(_patch(ws, new), encoding="utf-8")
    candidate = {
        "kind": "design",
        "title": "t",
        "repo": "libs",
        "package": PACKAGE,
        "anchors": [{"path": CORE_PATH, "start": 4, "end": 27, "digest": ""}],
    }
    variants = [
        {"patch": "good.patch"},
        {"patch": "order.patch", "defect": "戻り値の順序が逆"},
        {"patch": "claim.patch", "defect": "主張と違う", "plan": {"claim": "別の主張"}},
    ]
    data = {"candidate": candidate, "plan": plan(), "variants": variants}
    (folder / "case.json").write_text(json.dumps(data), encoding="utf-8")

    config = tmp_path / "config.toml"
    config.write_text(CONFIG, encoding="utf-8")
    core = Script(review=[answer(review(checks=2)), answer(review(accept=False, checks=2))])
    settings = load_settings(config, registry=Registry(cores={"fake": core}))
    runner = trial.Trial(ws, Store(tmp_path / "evidence"), scope, gate_config, settings)
    cases = trial.load_cases([], tmp_path / "trials")
    results = runner.run(cases)

    assert [(r["name"], r["stopped_by"]) for r in results] == [
        ("classify/good", ""),
        ("classify/order", "behavior"),
        ("classify/claim", "review"),
    ]
    assert "別の主張" in core.asked("review")[1] and "別の主張" not in core.asked("review")[0]
    assert "戻り値の順序が逆" not in "".join(core.asked("review"))  # 欠陥の説明は見せない
    assert runner.run(cases) == results  # 済んだものは流し直さない
    text = trial.summary(results)
    assert "欠陥入り 2 件: 不採用 2（ゲート 1、レビュー 1）、採用 0" in text
    assert "正しい差分 1 件: 採用 1" in text
    clean = subprocess.run(
        ["git", "status", "--porcelain"], cwd=ws.repo_dir("libs"), capture_output=True, text=True
    )
    assert clean.stdout == ""
