"""取り込みの前の検査。採用済みの run を手で作り、本物の解析とテストで確かめる。"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace

import pytest

from agentflow_workflows.auto_refactor import cli, config, ledger, workspace
from agentflow_workflows.auto_refactor.checkpoint import Checkpoint, EnvironmentBroken
from agentflow_workflows.auto_refactor.proc import git
from agentflow_workflows.auto_refactor.state import (
    ADOPTED,
    COMBINED,
    REVERTED,
    SKIPPED,
    Cycle,
    State,
    Store,
)

from .conftest import PACKAGE, commit, fake_venv
from .test_campaign import CORE_PATH, REPORT_NEW, REPORT_OLD, REPORT_PATH
from .test_samples import CLASSIFY, GOOD_CLASSIFY

CLASSIFIED = (CORE_PATH, CLASSIFY, GOOD_CLASSIFY)
SUMMARIZED = (REPORT_PATH, REPORT_OLD, REPORT_NEW)
UNGUARDED = (CORE_PATH, "return value * 2", "return 2 * value")


@pytest.fixture
def lab(origin, tmp_path, scope, gate_config, monkeypatch):
    return Lab(origin, tmp_path, scope, gate_config, monkeypatch)


class Lab:
    def __init__(self, origin, tmp_path, scope, gate_config, monkeypatch):
        self.origin, self.home, self.evidence = origin, tmp_path / "home", tmp_path / "evidence"
        self.scope = scope
        monkeypatch.setattr(workspace, "_install", fake_venv)
        monkeypatch.setattr(cli, "load_scope", lambda: self.scope)
        monkeypatch.setattr(cli, "load_gate", lambda: gate_config)
        monkeypatch.setattr(cli, "_keep_awake", lambda: None)

    def adopted(self, name: str, *changes: tuple[str, str, str], first: int = 1) -> State:
        """changes を 1 件ずつ採用して終わった run。"""
        ws = workspace.create(self.origin, name, base=self.home)
        cycles = []
        for number, (path, old, new) in enumerate(changes, first):
            file = ws.root / path
            text = file.read_text(encoding="utf-8")
            assert text.count(old) == 1
            file.write_text(text.replace(old, new), encoding="utf-8")
            sha = ws.commit("libs", f"refactor: {name} {number}")
            anchors = [{"path": path, "start": 1, "end": 2, "digest": "x"}]
            candidate = {"repo": "libs", "kind": "metric", "title": path, "anchors": anchors}
            cycles.append(
                Cycle(number, candidate, ADOPTED, title=f"{name}-{number}", commits=[sha])
            )
        heads = {repo: ws.rev(repo) for repo in ws.repos()}
        state = State(name, dict(ws.commits), heads, dict(ws.commits), cycles=cycles)
        Store(self.evidence / name).save(state)
        return state

    def run(self, *args) -> int:
        places = ["--home", self.home, "--evidence", self.evidence]
        origin = [] if "--recheck" in args or args[0] != "combine" else ["--origin", self.origin]
        return cli.main([str(arg) for arg in [*places, *args, *origin]])

    def state(self, name: str) -> State:
        return Store(self.evidence / name).load()

    def report(self, name: str) -> str:
        return (self.evidence / name / "report.md").read_text(encoding="utf-8")

    def clone(self, name: str) -> workspace.Workspace:
        return workspace.open_workspace(self.home / name)

    def forbid(self, condition: str) -> None:
        """core と report の本文（c・r）についての条件が成り立つと落ちる、節目のコマンド。"""
        code = f"import sys; c = open({CORE_PATH!r}).read(); r = open({REPORT_PATH!r}).read(); "
        command = config.Command("marker", ("{python}", "-c", f"{code}sys.exit({condition})"))
        self.scope = replace(self.scope, checkpoints=(command,))


def outcomes(state: State) -> list[tuple[str, int, str]]:
    return [(c.source["campaign"], c.source["cycle"], c.outcome) for c in state.cycles]


def test_adoptions_of_two_runs_are_checked_together(lab):
    lab.adopted("a", CLASSIFIED, first=3)
    lab.adopted("b", SUMMARIZED)
    before = {name: lab.clone(name).rev("libs") for name in ("a", "b")}
    assert lab.run("combine", "both", "a", "b") == 0
    state, ws = lab.state("both"), lab.clone("both")
    assert outcomes(state) == [("a", 3, ADOPTED), ("b", 1, ADOPTED)]
    assert [cycle.number for cycle in state.cycles] == [1, 2]
    assert state.stop_reason == COMBINED and state.good == state.heads and not state.unchecked()
    assert state.heads["libs"] == ws.rev("libs") == state.cycles[1].commits[-1]
    assert "_large_value" in ws.read(CORE_PATH) and REPORT_NEW in ws.read(REPORT_PATH)
    assert state.totals["after"]["excess"] < state.totals["before"]["excess"]
    text = lab.report("both")
    assert "未確認の採用なし" in text and "| 1（a の 3） |" in text
    assert {name: lab.clone(name).rev("libs") for name in ("a", "b")} == before
    # 通った記録は上書きしない。run としても、集める元としても使えない。
    assert lab.run("combine", "both", "a") == 2
    assert lab.run("combine", "again", "both") == 2
    assert not (lab.home / "again").exists()


def test_a_combined_result_cannot_be_resumed(lab, tmp_path, capsys):
    """普通の run として続けると、対象の指定が無いまま課金を始めてしまう。"""
    lab.adopted("a", UNGUARDED)
    assert lab.run("combine", "c", "a") == 0
    settings = config.PROJECT_DIR / "config.example.toml"
    assert lab.run("resume", "c", "--config", settings) == 2
    assert "run ではない" in capsys.readouterr().err
    assert lab.state("c").stop_reason == COMBINED


def test_a_change_that_breaks_only_together_is_removed(lab):
    """単独では通る採用が、合わせると落ちる。後の 1 件だけを外し、元の run の台帳に書く。"""
    lab.forbid("'_large_value' in c and 'count = len(items)' not in r")
    lab.adopted("a", CLASSIFIED)
    lab.adopted("b", SUMMARIZED, UNGUARDED)
    assert lab.run("combine", "both", "a", "b") == 1  # 残りを取り込むかは、人が決め直す
    state = lab.state("both")
    assert outcomes(state) == [("a", 1, ADOPTED), ("b", 1, REVERTED), ("b", 2, ADOPTED)]
    assert state.passed and "return 2 * value" in lab.clone("both").read(CORE_PATH)
    (decision,) = ledger.load(lab.evidence / "b/decisions.jsonl")
    assert (decision.campaign, decision.cycle) == ("b", 1) and "combine both" in decision.reason
    assert not (lab.evidence / "a/decisions.jsonl").exists()
    assert "marker" in lab.report("both") and "採用後に外した" in lab.report("both")


def test_removals_are_recorded_even_if_the_check_then_stops(lab, monkeypatch):
    lab.adopted("a", UNGUARDED)

    def settle(self, state, before):
        state.cycles[0].outcome, state.cycles[0].reason = REVERTED, "落ちた"
        state.heads = dict(state.base)
        raise EnvironmentBroken("壊れた")

    monkeypatch.setattr(Checkpoint, "settle", settle)
    assert lab.run("combine", "c", "a") == 1
    state = lab.state("c")
    assert state.stop_reason == "environment" and "取り込まない" in lab.report("c")
    (decision,) = ledger.load(lab.evidence / "a/decisions.jsonl")
    assert decision.cycle == 1 and "落ちた" in decision.reason


def test_failures_from_the_start_remove_nothing(lab):
    lab.forbid("True")
    lab.adopted("a", CLASSIFIED)
    assert lab.run("combine", "c", "a") == 0
    assert outcomes(lab.state("c")) == [("a", 1, ADOPTED)]
    assert "コマンド marker" in lab.report("c")


def test_conflicts_stop_before_any_check(lab, capsys):
    """積めない採用は外さず、名前を挙げて止まる。直して同じ ID でやり直せる。"""
    lab.adopted("a", UNGUARDED)
    lab.adopted("b", SUMMARIZED, (CORE_PATH, "return value * 2", "return value + value"))
    assert lab.run("combine", "c", "a", "b") == 2
    assert "b のサイクル 2（b-2）を積めません" in capsys.readouterr().err
    assert not (lab.home / "c").exists() and not Store(lab.evidence / "c").exists()
    assert lab.run("combine", "c", "a", "b", "--exclude", "b:2") == 0
    assert outcomes(lab.state("c")) == [("a", 1, ADOPTED), ("b", 1, ADOPTED)]


def test_the_target_may_have_moved(lab, tmp_path):
    """run を始めた後に取り込み先が進んでいたら、進んだ後の内容を変更前にする。"""
    lab.adopted("a", CLASSIFIED)
    moved = tmp_path / "moved"
    shutil.copytree(lab.origin, moved, symlinks=True)
    path = moved / REPORT_PATH
    path.write_text(path.read_text().replace('"total: "', '"sum: "'))
    tests = moved / PACKAGE / "tests/test_shapes.py"
    tests.write_text(tests.read_text().replace('"total: ', '"sum: '))
    commit(moved / "libs", "move")
    commit(moved, "pointer")
    started, lab.origin = lab.state("a").base, moved
    assert lab.run("combine", "c", "a") == 0
    state, ws = lab.state("c"), lab.clone("c")
    assert state.base["libs"] == git(moved / "libs", "rev-parse", "HEAD").strip()
    assert state.base["libs"] != started["libs"]
    assert '"sum: "' in ws.read(REPORT_PATH) and "_large_value" in ws.read(CORE_PATH)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["c"], "run の ID"),
        (["c", "a", "a"], "2 回"),
        (["c", "nope"], "キャンペーンがありません"),
        (["c", "a", "--exclude", "2"], "RUN:番号"),
        (["c", "a", "--exclude", "a:9"], "a:9"),
        (["c", "a", "--exclude", "a:1"], "集める採用がありません"),
        (["c", "a", "--recheck"], "--recheck"),
        (["c", "--recheck"], "combine の結果がありません"),
        (["a", "--recheck"], "combine の結果ではありません"),
        (["a", "skipped"], "すでにあります"),
        (["c", "skipped"], "集める採用がありません"),
    ],
)
def test_wrong_arguments_leave_nothing(lab, capsys, args, message):
    lab.adopted("a", UNGUARDED)
    state = lab.adopted("skipped")
    state.cycles = [Cycle(1, {"repo": "libs"}, SKIPPED)]
    Store(lab.evidence / "skipped").save(state)
    assert lab.run("combine", *args) == 2
    assert message in capsys.readouterr().err
    assert not (lab.home / "c").exists()


def amend(ws, path: str, old: str, new: str) -> str:
    file = ws.root / path
    file.write_text(ws.read(path).replace(old, new), encoding="utf-8")
    return ws.commit("libs", "fix: by hand")


def test_hand_fixes_are_checked_without_blaming_adoptions(lab, capsys):
    lab.adopted("a", UNGUARDED)
    assert lab.run("combine", "c", "a") == 0
    ws, picked = lab.clone("c"), lab.state("c").heads["libs"]
    (ws.root / REPORT_PATH).write_text("x = 1\n")
    assert lab.run("combine", "c", "--recheck") == 2  # コミットしていない手直しは消さない
    assert "コミットしていない" in capsys.readouterr().err and ws.read(REPORT_PATH) == "x = 1\n"
    ws.reset()

    broken = amend(ws, REPORT_PATH, '"total: "', '"sum: "')
    assert lab.run("combine", "c", "--recheck") == 1
    state = lab.state("c")
    assert outcomes(state) == [("a", 1, ADOPTED)] and state.stop_reason == "checkpoint_failed"
    assert "採用は外していない" in state.stop_detail and "test_report" in state.stop_detail
    assert ws.rev("libs") == state.heads["libs"] == broken
    assert "取り込まない" in lab.report("c")

    fixed = amend(ws, REPORT_PATH, '"sum: "', '"total: "')
    assert lab.run("combine", "c", "--recheck") == 0
    state = lab.state("c")
    assert state.good["libs"] == fixed and not state.unchecked()
    assert "未確認の採用なし" in lab.report("c") and "足したコミット: あり" in lab.report("c")

    # 採用を落とした歴史は、確かめた記録と合わないので断る。
    ws.reset({**state.heads, "libs": f"{picked}^"})
    assert lab.run("combine", "c", "--recheck") == 2
    assert "作り直して" in capsys.readouterr().err


def test_a_killed_recheck_keeps_the_hand_fix(lab):
    """検査の途中で強制終了すると、クローンは前のコミットに戻ったまま残る。"""
    lab.adopted("a", UNGUARDED)
    assert lab.run("combine", "c", "a") == 0
    ws = lab.clone("c")
    fixed = amend(ws, REPORT_PATH, "件数の表示。", "件数を表示する。")
    state = lab.state("c")
    state.heads["libs"], state.stop_reason = fixed, ""
    Store(lab.evidence / "c").save(state)
    ws.reset(ws.commits)
    assert lab.run("combine", "c", "--recheck") == 0
    assert ws.rev("libs") == fixed == lab.state("c").good["libs"]


def test_an_unfinished_combine_can_be_made_again(lab):
    lab.adopted("a", UNGUARDED)
    assert lab.run("combine", "c", "a") == 0
    path = lab.evidence / "c/state.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "stop_reason": ""}))
    assert lab.run("combine", "c", "a") == 2  # クローンが残っている
    assert lab.run("remove", "c") == 0
    assert lab.run("combine", "c", "a") == 0


def test_unreadable_plan_leaves_no_clone(lab, monkeypatch):
    """警告はクローンを作ってから出すので、読めなければ消して、同じ ID でやり直せるようにする。"""

    def unreadable(*args):
        raise OSError("plan")

    with monkeypatch.context() as patch:
        patch.setattr(cli, "plan_warnings", unreadable)
        assert lab.run("create", "p", "--origin", lab.origin) == 2
    assert not (lab.home / "p").exists()
    assert lab.run("create", "p", "--origin", lab.origin) == 0
