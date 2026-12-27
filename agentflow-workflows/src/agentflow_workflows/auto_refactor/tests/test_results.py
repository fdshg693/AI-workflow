"""クローンの外に置く結果。場所の違うクローンで使い、条件が 1 つでも違えば使わない。"""

from __future__ import annotations

import os
import time
from dataclasses import replace

import pytest

from agentflow_workflows.auto_refactor import cli, config, measure, results, testing, workspace
from agentflow_workflows.auto_refactor.checkpoint import Checkpoint, Snapshot
from agentflow_workflows.auto_refactor.results import Results

from .conftest import OTHER, PACKAGE, fake_venv

GROUP = config.Group(OTHER, OTHER)
PASSES = "def test_ok():\n    pass\n"
# テスト名に、クローンの場所が入る。
NAMED = (
    "import pytest\n\n@pytest.mark.parametrize('p', [os.getcwd()])\ndef test_place(p):\n    pass\n"
)


@pytest.fixture
def ran(monkeypatch):
    seen: list[str] = []
    real = testing.run_group

    def run_group(ws, group, **kw):
        seen.append(group.name)
        return real(ws, group, **kw)

    monkeypatch.setattr(testing, "run_group", run_group)
    return seen


@pytest.fixture
def twin(ws, origin):
    """同じコミットから作った、別の場所のクローン。"""
    made = workspace.create(origin, "twin", base=ws.home.parent, install=False)
    fake_venv(made.root)
    return made


def baseline(ws, group=GROUP, **changes) -> testing.Baseline:
    limits = {"runs": 2, "timeout": 60, "jobs": 1, **changes}
    return testing.baselines(ws, [group], **limits)[group.name]


def shared(ws) -> list:
    return sorted((ws.home.parent / results.SHARED).glob("*"))


def test_another_clone_uses_the_result(ws, twin, ran, other_tests, capsys):
    other_tests(NAMED)
    first = baseline(ws)
    assert any(str(ws.root) in test for test in first.passed)
    ran.clear()
    second = baseline(twin)
    assert ran == [] and second.lines == first.lines
    assert second.passed == {t.replace(str(ws.root), str(twin.root)) for t in first.passed}
    # クローンの一覧と削除には出てこない。
    assert cli.main(["--home", str(ws.home.parent), "list"]) == 0
    assert results.SHARED not in capsys.readouterr().out
    assert cli.main(["--home", str(ws.home.parent), "remove", results.SHARED]) == 2 and shared(ws)


def test_any_difference_is_a_miss(ws, twin, ran, other_tests, monkeypatch):
    other_tests(PASSES)
    baseline(ws)
    ran.clear()
    baseline(twin, timeout=61)
    baseline(twin, runs=1)
    baseline(twin, replace(GROUP, python="3.14"))
    assert len(ran) == 2 + 1 + 2
    ran.clear()
    with monkeypatch.context() as patch:
        patch.setattr(results, "environment", lambda ws: ["別の版"])
        baseline(twin)
    with monkeypatch.context() as patch:
        patch.setattr(results, "_code", lambda: "別のコード")
        baseline(twin)
    (twin.root / "README.md").write_text("changed\n")
    baseline(twin)
    assert len(ran) == 6


def test_failures_and_later_trees_stay_in_the_clone(ws, twin, ran, other_tests, tmp_path):
    """失敗したものは、揺れただけでも外に出さない。同じクローンでは、流し直さない。"""
    count = tmp_path / "count"
    flaky = f"def test_flaky():\n    p = Path({str(count)!r}); seen = p.exists(); p.touch()\n    assert seen\n"
    for body in ("def test_bad():\n    assert False\n", flaky):
        other_tests(body)
        found = baseline(ws)
        assert found.unstable() and not shared(ws)
        ran.clear()
        assert baseline(ws).unstable() == found.unstable() and ran == []
        (ws.root / "README.md").write_text(body)  # 次は別の内容として測る
        ws.commit(".", "x")
    other_tests(PASSES)
    (ws.root / "README.md").write_text("later\n")
    assert baseline(ws).passed and not shared(ws)
    baseline(twin)
    assert len(shared(ws)) == 1


@pytest.mark.parametrize("damage", ["broken", "expired"])
def test_broken_and_expired_results_are_measured_again(ws, twin, ran, other_tests, damage):
    other_tests(PASSES)
    baseline(ws)
    [path] = shared(ws)
    old = time.time() - results.MAX_AGE_DAYS * 86400 - 60
    if damage == "broken":
        path.write_text(path.read_text()[:-5])
    else:
        os.utime(path, (old, old))
        other = path.with_name("tests-other.json")
        other.write_text("{}")
        os.utime(other, (old, old))
    ran.clear()
    assert baseline(twin).passed and len(ran) == 2
    assert shared(ws) == [path] and time.time() - path.stat().st_mtime < 3600
    ran.clear()
    baseline(twin)
    assert ran == []


def test_analysis_is_shared_unless_it_failed(ws, twin, gate_config, monkeypatch):
    broken = measure.Measurement(errors=["x"])
    monkeypatch.setattr(measure, "_run_analysis", lambda *args: broken)
    assert measure.measure(ws, gate_config).errors and not shared(ws)
    good = measure.Measurement([{"tool": "t"}], [])
    monkeypatch.setattr(measure, "_run_analysis", lambda *args: good)
    assert measure.measure(ws, gate_config) == good
    monkeypatch.setattr(measure, "_run_analysis", lambda *args: broken)
    assert measure.measure(twin, gate_config) == good
    fewer = replace(gate_config, collectors=("ruff",))
    assert measure.measure(twin, fewer).errors


def test_a_checkpoint_uses_them_but_adds_nothing(
    ws, twin, ran, scope, gate_config, other_tests, edit
):
    """節目の変更前は 2 回の結果で足りる。1 回だけ測った結果は、途中の環境で測るので外に出さない。"""
    other_tests(PASSES)
    before = Snapshot({}, {}, [])
    grouped = replace(scope, groups=(GROUP,))
    edit("shapes/core.py", "value > 3", "3 < value")
    ws.commit("libs", "refactor: x")
    assert not Checkpoint(ws, grouped, gate_config).check(before, {OTHER})
    assert ran == [OTHER] * 2 and not shared(ws)
    timeout = gate_config.test_timeout_seconds
    baseline(twin, runs=gate_config.baseline_runs, timeout=timeout)
    ran.clear()
    before = Snapshot({}, {}, [])
    assert not Checkpoint(ws, grouped, gate_config).check(before, {OTHER})
    assert ran == [OTHER] and before.tests[OTHER].first is None


def test_environment_asks_the_clone(ws, monkeypatch):
    found = results.environment(ws)
    assert "Python 3" in found[3] and len(found) == 7
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert results.environment(ws) != found


def test_start_key_matches_the_untouched_tree(ws, edit):
    assert Results(ws).tree == ws.start_key()
    edit("shapes/core.py", "value > 3", "3 < value")
    assert ws.tree_key() != ws.start_key()
    ws.commit("libs", "x")
    assert ws.tree_key() != ws.start_key()
