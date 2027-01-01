"""次の段階の決め方と、プランごとの記録。"""

import json
from pathlib import Path
from typing import get_args

import pytest

from agentflow_workflows.plan_runner import record as records
from agentflow_workflows.plan_runner.plan_file import Plan
from agentflow_workflows.plan_runner.record import Record
from agentflow_workflows.plan_runner.stage import (
    AFTER_APPROVAL,
    COMPONENTS,
    Kind,
    Stage,
    next_stage,
)

WRITTEN = ["draft", "review", "revise"]
FINDING = {"severity": "critical", "text": "x"}


def make_record(**values):
    values = {"plan": "plans/p.md", "done": WRITTEN, "approved": "d1", **values}
    return Record(file=Path("r.json"), workdir="/w", request="依頼", start_commit="abc", **values)


def make_plan(*states, status="implementing-started", digest="d1"):
    names = [*(f"0{i}-s" for i in range(1, len(states))), "99-wrap-up"]
    return Plan(Path("plans/p.md"), status, dict(zip(names, states)), digest=digest)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({}, "draft"),
        ({"undecided": True}, "propose"),
        ({"undecided": True, "topic": "t"}, "draft"),
        ({"plan": "p.md"}, "missing"),
        ({"plan": "p.md", "delete_approved": True}, "done"),
    ],
)
def test_without_a_plan_file(values, expected):
    assert next_stage(None, make_record(**{"plan": None, **values})).kind == expected


@pytest.mark.parametrize(
    ("values", "status", "expected"),
    [
        ({"done": []}, "planning-breakdown", "draft"),
        ({"done": ["draft"]}, "planning-breakdown", "review_plan"),
        ({"done": ["draft", "review"]}, "ready", "revise"),
        ({}, "planning-breakdown", "revise"),
        ({"approved": None}, "ready", "approve_plan"),
        ({"approved": None, "revision": "狭める"}, "ready", "revise"),
        ({"approved": "old"}, "ready", "approve_plan"),  # 承認した後に変わった
        ({}, "ready", "unit"),
    ],
)
def test_before_starting(values, status, expected):
    plan = make_plan("todo", "todo", status=status)
    assert next_stage(plan, make_record(**values)).kind == expected


def test_plan_without_steps_is_not_treated_as_finished():
    assert next_stage(make_plan(status="ready"), make_record()).kind != "done"
    empty = Plan(Path("p.md"), "ready", {}, digest="d1")
    assert next_stage(empty, make_record()).kind == "revise"


def test_changes_after_starting_do_not_need_another_approval():
    plan = make_plan("in-progress", "todo", digest="d2")
    assert next_stage(plan, make_record()) == Stage("unit", "01-s")
    # 途中から引き取ったプランは、始まっていても承認を取る
    assert next_stage(plan, make_record(approved=None)).kind == "approve_plan"


@pytest.mark.parametrize(
    ("states", "blocked", "expected"),
    [
        (("done", "todo", "todo"), {}, Stage("unit", "02-s")),
        (("todo", "in-progress", "todo"), {}, Stage("unit", "02-s")),
        (("paused", "todo", "todo"), {}, Stage("unit", "01-s")),
        (("paused", "todo", "todo"), {"01-s": "外部待ち"}, Stage("unit", "02-s")),
        (("paused", "done", "todo"), {"01-s": "外部待ち"}, Stage("ask_blocked")),
    ],
)
def test_picks_the_next_step(states, blocked, expected):
    assert next_stage(make_plan(*states), make_record(blocked=blocked)) == expected


@pytest.mark.parametrize(
    ("states", "values", "expected"),
    [
        (("in-progress", "todo"), {"replan": "大きすぎる"}, "replan"),
        (("done", "todo"), {"verify_failed": True}, "fix_verify"),
        (("done", "todo"), {}, "review_diff"),
        (
            ("done", "todo"),
            {"done": [*WRITTEN, "final_review"], "findings": [FINDING]},
            "fix_findings",
        ),
        (("done", "todo"), {"done": [*WRITTEN, "final_review"]}, "report"),
        (("done", "paused"), {"done": [*WRITTEN, "final_review", "report"]}, "approve_delete"),
        (
            ("done", "paused"),
            {"done": [*WRITTEN, "final_review", "report"], "revision": "残す"},
            "report",
        ),
        (
            ("done", "paused"),
            {"done": [*WRITTEN, "final_review", "report"], "delete_approved": True},
            "delete",
        ),
        (("done", "done"), {}, "done"),
    ],
)
def test_after_starting(states, values, expected):
    assert next_stage(make_plan(*states), make_record(**values)).kind == expected


def test_every_stage_has_an_owner():
    assert set(COMPONENTS) | set(AFTER_APPROVAL) | {"done", "missing"} == set(get_args(Kind))


def test_record_round_trip_and_lookup(tmp_path):
    first = make_record(blocked={"a": "b"}, findings=[FINDING])
    first.file = tmp_path / "1.json"
    first.save()
    assert records.load(first.file) == first

    def find(**target):
        return records.find(tmp_path, Path("/w"), **target)

    first.workdir = str(Path("/w"))
    first.save()
    assert find(request="依頼") == first and find(plan="plans/p.md") == first
    assert find(request="別") is None and find(plan="plans/q.md") is None
    assert records.find(tmp_path, Path("/other"), request="依頼") is None
    first.finished = True
    first.save()
    assert find(request="依頼") is None  # 終わった依頼と同じ文なら、新しく始める


def test_record_written_before_a_field_was_added_is_readable(tmp_path):
    record = make_record()
    record.file = tmp_path / "1.json"
    record.save()
    data = json.loads(record.file.read_text(encoding="utf-8"))
    del data["note"]
    record.file.write_text(json.dumps(data), encoding="utf-8")
    assert records.load(record.file) == record


def test_broken_record_is_not_ignored(tmp_path):
    (tmp_path / "1.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="1.json"):
        records.find(tmp_path, Path("/w"), request="依頼")
