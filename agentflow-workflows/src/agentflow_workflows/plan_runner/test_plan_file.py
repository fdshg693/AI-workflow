"""プランの読み方。アンブレラの lint_plans.py と同じに読めることも、見本で確かめる。"""

import importlib.util
from pathlib import Path

import pytest

from agentflow_workflows.plan_runner.plan_file import (
    PlanError,
    checked_units,
    find_plans,
    load,
    locate,
    nearby_rules,
    parse_frontmatter,
)

TEXT = """---
type: Plan
status: implementing-started # コメント
order: 2/3
depends_on:
  - ../other/00-overview.md # Step 3 まで
steps: # 上から
  01-api: done
  "02-form": in-progress # 途中
  99-wrap-up: todo
---

# 本文
"""


def test_frontmatter():
    head = parse_frontmatter(TEXT.replace("\n", "\r\n"))
    assert (head["type"], head["status"]) == ("Plan", "implementing-started")
    assert head["steps"] == {"01-api": "done", "02-form": "in-progress", "99-wrap-up": "todo"}
    assert parse_frontmatter("# 見出しだけ") == {}


def test_units_are_counted_only_in_their_section():
    text = "## やること\n- [x] a\n## 作業単位\n- [x] b\n- [ ] c\n* [X] d\n## 進め方\n- [x] e\n"
    assert checked_units(text) == 2


def _folder(root, status="ready"):
    folder = root / "plans" / "foo"
    folder.mkdir(parents=True)
    (folder / "00-overview.md").write_bytes(
        f"---\ntype: Plan\nstatus: {status}\nsteps:\n  01-a: todo\n  99-wrap-up: todo\n---\n".encode()
    )
    (folder / "01-a.md").write_bytes("---\ntype: Plan Step\n---\n本文\n".encode())
    return folder


def test_locate_and_load(tmp_path):
    folder = _folder(tmp_path)
    overview = folder / "00-overview.md"
    for given in ("plans/foo", "plans/foo/00-overview.md", "plans/foo/01-a.md", folder):
        assert locate(tmp_path, given) == overview.resolve()
    plan = load(overview)
    assert (plan.location, plan.last_step, plan.open_steps) == (folder, "99-wrap-up", ["01-a"])
    assert not plan.started and not plan.finished
    for given in ("plans/none", "../outside.md"):
        with pytest.raises(PlanError):
            locate(tmp_path, given)


def test_digest_follows_the_steps_but_not_line_endings_or_progress(tmp_path):
    folder = _folder(tmp_path)
    before = load(folder / "00-overview.md").digest
    step = folder / "01-a.md"
    step.write_bytes(step.read_bytes().replace(b"\n", b"\r\n"))
    (folder / "progress").mkdir()
    (folder / "progress" / "01.md").write_text("記録", encoding="utf-8")
    assert load(folder / "00-overview.md").digest == before
    step.write_text("変えた", encoding="utf-8")
    assert load(folder / "00-overview.md").digest != before


def test_unreadable_plans(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("---\ntype: Plan Step\n---\n", encoding="utf-8")
    with pytest.raises(PlanError, match="type が Plan でない.*\n[^$]*99-wrap-up: todo"):
        load(path)
    path.write_text("---\ntype: Plan\nsteps:\n  a: finished\n---\n", encoding="utf-8")
    with pytest.raises(PlanError, match="a: finished[^$]*todo / in-progress / paused / done"):
        load(path)


def test_find_plans(tmp_path):
    folder = _folder(tmp_path)
    (folder.parent / "AGENTS.md").write_text("ルール", encoding="utf-8")
    (folder.parent / "memo.md").write_text("メモ", encoding="utf-8")
    (folder.parent / "small.md").write_text("---\ntype: Plan\n---\n", encoding="utf-8")
    assert find_plans(tmp_path) == {"plans/foo/00-overview.md", "plans/small.md"}


@pytest.mark.parametrize(
    ("last", "body", "expected"),
    [
        ("99-wrap-up", "## 報告事項\n", True),
        ("99-wrap-up", None, True),
        ("02-form", "## 報告事項\n", False),
        ("99-wrap-up", "## 触るファイル\n", False),
        ("99-wrap-up", "## 作業単位\n", False),
    ],
)
def test_last_step_that_does_not_look_like_a_wrap_up(tmp_path, last, body, expected):
    overview = _folder(tmp_path) / "00-overview.md"
    text = overview.read_text(encoding="utf-8").replace("99-wrap-up", last)
    overview.write_text(text, encoding="utf-8")
    if body is not None:
        (overview.parent / f"{last}.md").write_text(body, encoding="utf-8")
    assert load(overview).ends_with_wrap_up is expected


def test_single_file_plan_is_judged_only_by_the_name(tmp_path):
    path = tmp_path / "a.md"
    text = "---\ntype: Plan\nsteps:\n  implement: todo\n  wrap-up: todo\n---\n## 触るファイル\n"
    path.write_text(text, encoding="utf-8")
    assert load(path).ends_with_wrap_up
    path.write_text(text.replace("  wrap-up: todo\n", ""), encoding="utf-8")
    assert not load(path).ends_with_wrap_up


def test_nearby_rules_go_up_to_just_below_the_workdir(tmp_path):
    overview = _folder(tmp_path) / "00-overview.md"
    (tmp_path / "AGENTS.md").write_text("全体", encoding="utf-8")
    assert nearby_rules(tmp_path, overview) == []
    for folder in ("plans", "plans/foo"):
        (tmp_path / folder / "AGENTS.md").write_text("ルール", encoding="utf-8")
    assert nearby_rules(tmp_path, overview) == ["plans/foo/AGENTS.md", "plans/AGENTS.md"]
    assert nearby_rules(tmp_path, tmp_path / "root.md") == []


UMBRELLA_PLANS = Path(__file__).resolve().parents[5] / "plans"


@pytest.mark.skipif(
    not (UMBRELLA_PLANS / "lint_plans.py").is_file(), reason="アンブレラの外（正本が無い）"
)
def test_reads_the_samples_like_lint_plans():
    spec = importlib.util.spec_from_file_location("lint_plans", UMBRELLA_PLANS / "lint_plans.py")
    lint = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint)
    assert tuple(lint.STEP_STATES) == ("todo", "in-progress", "paused", "done")
    samples = [
        *(UMBRELLA_PLANS / "references").glob("*.md"),
        *(UMBRELLA_PLANS / "references").glob("*/00-overview.md"),
    ]
    assert samples
    for text in [TEXT, *(path.read_text(encoding="utf-8") for path in samples)]:
        ours, theirs = parse_frontmatter(text), lint.parse_frontmatter(text)
        assert ours["steps"] == theirs.steps
        assert list(ours["steps"]) == list(theirs.steps)
        assert (ours["type"], ours["status"]) == (theirs.text("type"), theirs.text("status"))
