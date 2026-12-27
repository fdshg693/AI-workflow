"""変更前の結果を後から測る節目の検査。本物の pytest で、揺れ・環境の故障・本当の失敗を見分ける。"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agentflow_workflows.auto_refactor import config, testing
from agentflow_workflows.auto_refactor.checkpoint import Checkpoint, EnvironmentBroken, Snapshot
from agentflow_workflows.auto_refactor.workspace import Workspace, WorkspaceError

from .conftest import OTHER, PACKAGE

CORE = f"{PACKAGE}/shapes/core.py"
READS_CORE = f"def test_value():\n    assert 'value > 3' in Path({CORE!r}).read_text()\n"
NEEDS_VENV = "def test_env():\n    assert not Path('.venv/broken').exists()\n"
TARGET = [f"{PACKAGE}/_"]


@pytest.fixture
def point(ws, scope, gate_config, other_tests):
    return Checkpoint(ws, replace(scope, groups=(config.Group(OTHER, OTHER),)), gate_config)


@pytest.fixture
def runs(monkeypatch):
    """OTHER を流した場所（「新しい」クローンか、使ってきたクローンか）の順番。"""
    seen: list[str] = []
    real = testing.run_group

    def run_group(ws, group, **kw):
        if group.name == OTHER:
            seen.append("fresh" if ws.home.parent.name == "fresh" else "used")
        return real(ws, group, **kw)

    monkeypatch.setattr(testing, "run_group", run_group)
    return seen


@pytest.fixture
def before(point, tmp_path) -> Snapshot:
    found = point.snapshot(TARGET, tmp_path / "baseline.json")
    assert set(found.tests) == {PACKAGE} and found.tests[PACKAGE].first is None
    return found


def change(ws: Workspace, edit) -> None:
    edit("shapes/core.py", "value > 3", "3 < value")
    ws.commit("libs", "refactor: x")


def test_the_rest_is_measured_once_at_the_start_commit(ws, point, before, runs, edit, other_tests):
    """登録漏れの利用者が壊れたら、後から測った変更前と比べて分かる。測った結果は残る。"""
    other_tests(READS_CORE)
    change(ws, edit)
    head = ws.rev("libs")
    failures = point.check(before, {OTHER})
    assert "test_value" in failures.problems[0] and ws.rev("libs") == head
    # 変更前、変更後 2 回、揺れを見分ける変更前。変更前は通るので、新しいクローンは要らない。
    assert runs == ["used"] * 4
    loaded = Snapshot.load(before.path, point.commands())
    assert loaded.tests[OTHER].passed == {f"{OTHER}/test_other.py::test_value"}
    assert loaded.tests[OTHER].first is None
    runs.clear()
    assert point.check(loaded, {OTHER}) and runs == ["used"] * 2


def test_passing_groups_need_no_second_run(point, before, runs, other_tests):
    other_tests(READS_CORE)
    assert not point.check(before, {OTHER})
    assert runs == ["used"] * 2 and before.tests[OTHER].first is not None


def test_a_declared_group_runs_only_when_its_inputs_change(
    ws, scope, gate_config, before, runs, edit, other_tests
):
    """読むものが開始時のままなら、変更前も変更後も流さない。変われば流し、壊したものは落ちる。"""
    other_tests(READS_CORE)
    group = config.Group(OTHER, OTHER, reads=(CORE,))
    point = Checkpoint(ws, replace(scope, groups=(group,)), gate_config)
    edit("shapes/report.py", '"total: "', '"total:" + " "')
    ws.commit("libs", "refactor: unrelated")
    assert not point.check(before, {OTHER}) and runs == [] and point.skipped == [OTHER]
    change(ws, edit)
    assert "test_value" in point.check(before, {OTHER}).problems[0]
    assert runs == ["used"] * 4 and point.skipped == []


def test_a_registered_user_runs_even_if_undeclared(
    ws, scope, gate_config, before, runs, edit, other_tests
):
    """宣言から漏れていても、登録された依存で影響が分かるなら省かない。"""
    other_tests(READS_CORE)
    groups = (
        config.Group(PACKAGE, PACKAGE, used_by=(OTHER,)),
        config.Group(OTHER, OTHER, reads=("README.md",)),
    )
    point = Checkpoint(ws, replace(scope, groups=groups), gate_config)
    change(ws, edit)
    assert point.check(before, {OTHER}) and point.skipped == []


def test_changing_names_and_flaky_tests_are_not_blamed(
    ws, point, before, edit, other_tests, tmp_path
):
    """流すたびに名前が変わるテストと、変更前でも落ちることがあるテスト。"""
    count = tmp_path / "count"
    other_tests(
        f"count = Path({str(count)!r})\n"
        "n = len(count.read_text()) if count.exists() else 0\n"
        "count.write_text('x' * (n + 1))\n"
        "globals()[f'test_name_{n}'] = lambda: None\n"
    )
    change(ws, edit)
    assert not point.check(before, {OTHER})
    assert before.tests[OTHER].flaky and not before.tests[OTHER].passed
    assert any("揺れるテスト" in item for item in before.uncompared())


def test_tests_that_fail_from_the_start_are_reported(point, before, runs, other_tests):
    other_tests("def test_old():\n    assert False\n")
    assert not point.check(before, {OTHER})
    assert "fresh" in runs and before.tests[OTHER].failed == {f"{OTHER}/test_other.py::test_old"}
    assert before.uncompared() == [f"{OTHER}: 落ちるテスト 1 件（{OTHER}/test_other.py::test_old）"]
    assert not (point.ws.home / "fresh").exists()


def test_damage_before_the_first_measurement_stops(ws, point, before, other_tests):
    """途中で壊れた環境では変更前も落ちるが、「元から落ちる」とは扱わず、結果も残さない。"""
    other_tests(NEEDS_VENV)
    (ws.root / ".venv/broken").touch()
    with pytest.raises(EnvironmentBroken, match="test_env"):
        point.check(before, {OTHER})
    assert OTHER not in before.tests
    (ws.root / ".venv/broken").unlink()  # 直してから続けられる
    assert not point.check(before, {OTHER})


@pytest.mark.parametrize("skipped", [False, True], ids=["fails", "skips"])
def test_damage_after_the_first_measurement_is_not_flakiness(
    ws, point, before, other_tests, skipped
):
    """1 回目の後に壊れると、2 回目の変更前だけが通らない。「揺れる」として比較から外さない。"""
    skip = "import pytest\n\n@pytest.mark.skipif(Path('.venv/broken').exists(), reason='x')\n"
    other_tests(skip + NEEDS_VENV if skipped else NEEDS_VENV)
    assert not point.check(before, {OTHER})
    (ws.root / ".venv/broken").touch()
    with pytest.raises(EnvironmentBroken, match="test_env"):
        point.check(before, {OTHER})
    assert not before.tests[OTHER].flaky


def test_commands_are_confirmed_too(ws, scope, gate_config, before):
    script = "import pathlib, sys; sys.exit(pathlib.Path('.venv/broken').exists())"
    commands = (
        config.Command("env", ("{python}", "-c", script)),
        config.Command("always", ("{python}", "-c", "raise SystemExit(1)")),
    )
    point = Checkpoint(ws, replace(scope, checkpoints=commands), gate_config)
    (ws.root / ".venv/broken").touch()
    with pytest.raises(EnvironmentBroken, match="コマンド env"):
        point.check(before, {"env", "always"})
    assert before.commands == []
    (ws.root / ".venv/broken").unlink()
    assert not point.check(before, {"env", "always"})
    assert before.broken == ["always"] and before.uncompared() == ["コマンド always"]


def test_unmeasured_is_not_a_pass(before):
    result = testing.GroupResult("libs/unknown", 0, {}, 0.0)
    with pytest.raises(WorkspaceError, match="変更前の結果がありません"):
        Checkpoint._broken(before, result)


def test_without_a_target_everything_is_measured_first(point, runs):
    found = point.snapshot([])
    assert set(found.tests) == {PACKAGE, OTHER} and runs == ["used"] * 2
    group = config.Group(OTHER, OTHER, reads=("README.md",))
    point.scope = replace(point.scope, groups=(group,))
    assert set(point.snapshot([]).tests) == {PACKAGE} and runs == ["used"] * 2


def test_older_snapshots_count_as_complete(before):
    data = json.loads(before.path.read_text())
    del data["commands"]
    for baseline in data["tests"].values():
        del baseline["first"]
    before.path.write_text(json.dumps(data))
    loaded = Snapshot.load(before.path, ["precommit"])
    assert loaded.commands == ["precommit"] and loaded.tests[PACKAGE].first is None


def test_an_unfinished_second_run_keeps_the_first():
    """2 回目が打ち切られたからといって、「比べられない」にはしない。"""
    first = testing.summarize("a", [testing.GroupResult("a", 0, {"t": "passed"}, 0.0)])
    added = first.add(testing.GroupResult("a", testing.TIMEOUT, {}, 0.0))
    assert added.passed == {"t"} and not added.error and added.first is None
