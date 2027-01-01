"""todo_detail_runner の 1 件差し替え・RESULT 契約テスト（旧 claude-wrapper から移植）と、FakeCore でのループのテスト。
実 API は呼ばない。
"""

import json
import tempfile
import unittest
from pathlib import Path

import anyio
import pytest
from agentflow.common.config import load_config
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentResult, CoreCapabilities
from agentflow.common.registry import Registry
from agentflow_workflows.command import PACKAGE_ROOT
from agentflow_workflows.conftest import with_loop_options
from agentflow_workflows.entries import TODO_DETAIL_RUNNER, workflow_specs
from agentflow_workflows.todo_detail_runner.prompts import (
    build_prompt,
    build_system_prompt,
    public_task,
)
from agentflow_workflows.todo_detail_runner.result import apply_result_to_todo
from agentflow_workflows.todo_detail_runner.todo_detail_runner import (
    apply_complete,
    apply_plan,
    apply_split,
    component_for,
    next_open_task,
    normalize_detail,
    outcome_allowed,
    parse_result,
    run,
)
from agentflow_workflows.todo_detail_runner.todo_state import load_todo_state, save_todo

EXAMPLE = PACKAGE_ROOT / "config.example.toml"


def _example_registry() -> Registry:
    # 実 API を呼ばないよう、本物の claude コアと同じ上限キーを検証する FakeCore を使う。
    return Registry(
        modules={},
        cores={
            "claude": FakeCore(
                name="claude",
                limit_keys={"max_turns": "int", "max_budget_usd": "float"},
                option_keys=frozenset({"effort"}),
            )
        },
    )


CATALOG = load_config(
    EXAMPLE, workflows=workflow_specs(), registry=_example_registry()
).allowed_catalog("todo_detail_runner")
FALLBACK = CATALOG.default_id


class NormalizeDetailTest(unittest.TestCase):
    def test_true_variants(self):
        self.assertEqual(normalize_detail(True), "true")
        self.assertEqual(normalize_detail("true"), "true")

    def test_auto(self):
        self.assertEqual(normalize_detail("auto"), "auto")

    def test_false_and_missing(self):
        self.assertEqual(normalize_detail(False), "false")
        self.assertEqual(normalize_detail("false"), "false")
        self.assertEqual(normalize_detail(None), "false")
        self.assertEqual(normalize_detail("unknown"), "false")


class NextOpenTaskTest(unittest.TestCase):
    def test_picks_smallest_id_not_done(self):
        tasks = [
            {"id": 2, "status": "pending", "title": "b"},
            {"id": 1, "status": "done", "title": "a"},
            {"id": 3, "status": "in_progress", "title": "c"},
        ]
        self.assertEqual(next_open_task(tasks)["id"], 2)

    def test_none_when_all_done(self):
        self.assertIsNone(next_open_task([{"id": 1, "status": "done"}]))


class ParseResultTest(unittest.TestCase):
    def test_complete(self):
        action, children, err = parse_result({"action": "complete"})
        self.assertEqual(action, "complete")
        self.assertEqual(children, [])
        self.assertIsNone(err)

    def test_complete_with_tasks_is_both(self):
        action, children, err = parse_result(
            {"action": "complete", "tasks": [{"title": "x", "detail": False}]}
        )
        self.assertEqual(action, "both")
        self.assertIsNotNone(err)

    def test_split_strips_id_and_status(self):
        action, children, err = parse_result(
            {
                "action": "split",
                "tasks": [
                    {"id": 99, "status": "done", "title": "a", "detail": True},
                    {"title": "b", "detail": "auto"},
                ],
            }
        )
        self.assertEqual(action, "split")
        self.assertIsNone(err)
        self.assertEqual(
            children,
            [
                {"title": "a", "detail": "true", "model": None},
                {"title": "b", "detail": "auto", "model": None},
            ],
        )

    def test_split_requires_two(self):
        action, children, err = parse_result({"action": "split", "tasks": [{"title": "only"}]})
        self.assertIsNotNone(err)
        self.assertEqual(children, [])

    def test_plan(self):
        action, children, err = parse_result(
            {"action": "plan", "tasks": [{"title": "one", "detail": False}]}
        )
        self.assertEqual(action, "plan")
        self.assertIsNone(err)
        self.assertEqual(children, [{"title": "one", "detail": "false", "model": None}])

    def test_split_keeps_model(self):
        action, children, err = parse_result(
            {
                "action": "split",
                "tasks": [
                    {"title": "a", "detail": False, "model": "opus"},
                    {"title": "b", "model": "haiku"},
                ],
            }
        )
        self.assertEqual(action, "split")
        self.assertIsNone(err)
        self.assertEqual(children[0]["model"], "opus")
        self.assertEqual(children[1]["model"], "haiku")


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.tasks = [
            {"id": 1, "title": "coarse", "status": "pending", "detail": True},
            {"id": 2, "title": "other", "status": "pending", "detail": False},
        ]

    def test_complete_only_target(self):
        after = apply_complete(self.tasks, 1)
        self.assertEqual(after[0]["status"], "done")
        self.assertEqual(after[1], self.tasks[1])
        self.assertTrue(outcome_allowed("false", "completed"))

    def test_split_replaces_only_target_and_renumbers(self):
        after, err = apply_split(
            self.tasks,
            1,
            [
                {"title": "part a", "detail": "false"},
                {"title": "part b", "detail": "false"},
            ],
            fallback_model=FALLBACK,
            catalog=CATALOG,
        )
        self.assertIsNone(err)
        self.assertEqual([t["id"] for t in after], [3, 4, 2])
        self.assertEqual(after[0]["title"], "part a")
        self.assertEqual(after[0]["status"], "pending")
        self.assertIs(after[0]["detail"], False)
        self.assertEqual(after[0]["model"], FALLBACK)
        self.assertEqual(after[2], self.tasks[1])
        self.assertTrue(outcome_allowed("true", "split"))
        self.assertFalse(outcome_allowed("false", "split"))

    def test_split_uses_explicit_and_inherited_model(self):
        after, err = apply_split(
            self.tasks,
            1,
            [
                {"title": "part a", "detail": "false", "model": "opus"},
                {"title": "part b", "detail": "false"},
            ],
            fallback_model="sonnet",
            catalog=CATALOG,
        )
        self.assertIsNone(err)
        self.assertEqual(after[0]["model"], "opus")
        self.assertEqual(after[1]["model"], "sonnet")

    def test_split_rejects_unknown_model(self):
        after, err = apply_split(
            self.tasks,
            1,
            [
                {"title": "part a", "detail": "false", "model": "gpt-4"},
                {"title": "part b", "detail": "false"},
            ],
            fallback_model=FALLBACK,
            catalog=CATALOG,
        )
        self.assertIsNone(after)
        self.assertIn("不明な model", err)

    def test_plan_assigns_ids(self):
        after, err = apply_plan(
            [
                {"title": "a", "detail": "auto"},
                {"title": "b", "detail": "false", "model": "opus"},
            ],
            fallback_model=FALLBACK,
            catalog=CATALOG,
        )
        self.assertIsNone(err)
        self.assertEqual(
            after[0],
            {
                "id": 1,
                "title": "a",
                "status": "pending",
                "detail": "auto",
                "model": FALLBACK,
            },
        )
        self.assertEqual(after[1]["id"], 2)
        self.assertIs(after[1]["detail"], False)
        self.assertEqual(after[1]["model"], "opus")


class ApplyResultToTodoTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.workdir = Path(self._td.name)
        self.tasks = [
            {"id": 1, "title": "coarse", "status": "pending", "detail": True},
            {"id": 2, "title": "other", "status": "pending", "detail": False},
        ]

    def tearDown(self):
        self._td.cleanup()

    def _apply(self, state, target, detail, raw):
        return apply_result_to_todo(
            self.workdir,
            state,
            target,
            detail,
            raw,
            catalog=CATALOG,
            fallback_model=FALLBACK,
        )

    def test_plan_creates_todo_when_missing(self):
        outcome = self._apply(
            None,
            None,
            "-",
            {"action": "plan", "tasks": [{"title": "a", "detail": False}]},
        )
        self.assertEqual(outcome, "plan")
        state = load_todo_state(self.workdir)
        self.assertEqual(state["tasks"][0]["title"], "a")
        self.assertIs(state["tasks"][0]["detail"], False)
        self.assertEqual(state["tasks"][0]["model"], FALLBACK)

    def test_plan_rejects_unknown_model(self):
        outcome = self._apply(
            None,
            None,
            "-",
            {
                "action": "plan",
                "tasks": [{"title": "a", "detail": False, "model": "not-a-model"}],
            },
        )
        self.assertIsNone(outcome)
        self.assertIsNone(load_todo_state(self.workdir))

    def test_complete_marks_only_target(self):
        save_todo(self.workdir, self.tasks)
        state = load_todo_state(self.workdir)
        outcome = self._apply(
            state,
            state["tasks"][1],
            "false",
            {"action": "complete"},
        )
        self.assertEqual(outcome, "completed")
        after = load_todo_state(self.workdir)["tasks"]
        self.assertEqual(after[0]["status"], "pending")
        self.assertEqual(after[1]["status"], "done")

    def test_split_rejected_when_detail_false(self):
        save_todo(self.workdir, self.tasks)
        state = load_todo_state(self.workdir)
        outcome = self._apply(
            state,
            state["tasks"][1],
            "false",
            {
                "action": "split",
                "tasks": [{"title": "a"}, {"title": "b"}],
            },
        )
        self.assertIsNone(outcome)
        self.assertEqual(load_todo_state(self.workdir)["tasks"], self.tasks)

    def test_split_inherits_parent_model(self):
        tasks = [
            {"id": 1, "title": "coarse", "status": "pending", "detail": True, "model": "opus"},
            {"id": 2, "title": "other", "status": "pending", "detail": False, "model": "haiku"},
        ]
        save_todo(self.workdir, tasks)
        state = load_todo_state(self.workdir)
        outcome = self._apply(
            state,
            state["tasks"][0],
            "true",
            {
                "action": "split",
                "tasks": [
                    {"title": "a", "detail": False},
                    {"title": "b", "detail": False, "model": "sonnet"},
                ],
            },
        )
        self.assertEqual(outcome, "split")
        after = load_todo_state(self.workdir)["tasks"]
        self.assertEqual(after[0]["model"], "opus")
        self.assertEqual(after[1]["model"], "sonnet")
        self.assertEqual(after[2]["model"], "haiku")


class PromptModelTest(unittest.TestCase):
    def test_public_task_includes_resolved_model(self):
        shown = public_task(
            {"id": 1, "title": "a", "status": "pending", "detail": False},
            "opus",
        )
        self.assertEqual(shown["model"], "opus")
        self.assertIs(shown["detail"], False)

    def test_plan_prompt_lists_catalog(self):
        text = build_prompt(
            "goal",
            Path("/work"),
            None,
            "",
            None,
            catalog=CATALOG,
            fallback_model=FALLBACK,
            resolved_model=FALLBACK,
        )
        self.assertIn("`haiku`", text)
        self.assertIn(CATALOG.get("opus").note, text)
        self.assertIn(f"model は省略すると `{FALLBACK}` で実行される", text)
        self.assertIn("既定から変える理由があるタスク", text)
        self.assertIn("理由が無ければ省略する", text)

    def test_split_prompt_mentions_parent_model(self):
        target = {
            "id": 1,
            "title": "coarse",
            "status": "pending",
            "detail": True,
            "model": "opus",
        }
        text = build_prompt(
            "goal",
            Path("/work"),
            {"tasks": [target], "parse_error": None},
            "",
            target,
            catalog=CATALOG,
            fallback_model=FALLBACK,
            resolved_model="opus",
        )
        self.assertIn('"model": "opus"', text)
        self.assertIn("省略すると親の `opus` を引き継ぐ", text)
        self.assertIn("変える理由がある子タスクにだけ", text)


class SystemPromptTest(unittest.TestCase):
    def test_no_tool_names_and_guidance(self):
        text = build_system_prompt(Path("/work"), "補足の一行")
        for name in ("Read", "Write", "Edit", "Glob", "Grep", "Bash"):
            self.assertNotIn(name, text)
        self.assertIn(str(Path("/work/RESULT.json")), text)
        self.assertIn("補足の一行", text)
        self.assertIn('{"action": "complete"}', text)  # テンプレートの {{ }} が残っていない
        self.assertNotIn("{{", text)

    def test_verify_only_when_given(self):
        plain = build_system_prompt(Path("/work"), "補足の一行")
        self.assertEqual(build_system_prompt(Path("/work"), "補足の一行", ()), plain)
        self.assertNotIn("検証", plain)
        text = build_system_prompt(Path("/work"), "補足の一行", ["pytest -k '{{x}}'"])
        self.assertTrue(text.startswith(plain))
        self.assertIn("- `pytest -k '{{x}}'`", text)  # 置換の後に足すので {{ }} もそのまま
        self.assertIn("だけのタスクは作らない", text)


# --- FakeCore でのループのテスト ---

LOOP_CONFIG = """
[models]
default = "a1"
[models.a1]
core = "claude"
id = "a-model-1"
note = "A の既定"
[models.a2]
core = "claude"
id = "a-model-2"
note = "A の強い方"
[models.b1]
core = "other"
id = "b-model-1"
note = "B"
[models.c1]
core = "claude"
id = "c-model-1"
note = "allowed_models の外"
[workflows.todo_detail_runner]
max_iterations = 10
max_stagnant = 2
allowed_models = ["a1", "a2", "b1"]
[workflows.todo_detail_runner.components.plan]
model = "a2"
limits.timeout_seconds = 5
limits.claude = { max_turns = 3 }
limits.other = { max_turns = 4 }
[workflows.todo_detail_runner.components.execute]
limits.timeout_seconds = 5
limits.claude = { max_turns = 5 }
limits.other = { max_turns = 6 }
[workflows.todo_detail_runner.components.split]
model = "b1"
limits.timeout_seconds = 5
limits.claude = { max_turns = 7 }
limits.other = { max_turns = 8 }
"""


def result_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def complete_step(**writes) -> FakeStep:
    return FakeStep(writes={"RESULT.json": result_json({"action": "complete"}), **writes})


def make_loop(tmp_path, claude_steps, other_steps=(), *, guidance=""):
    caps = CoreCapabilities(
        can_disable_shell=True,
        protection="post-check",
        system_prompt="native",
        tool_guidance=guidance,
    )
    cores = {
        "claude": FakeCore(list(claude_steps), name="claude", capabilities=caps),
        "other": FakeCore(list(other_steps), name="other"),
    }
    path = tmp_path / "config.toml"
    path.write_text(LOOP_CONFIG, encoding="utf-8")
    config = load_config(
        path,
        registry=Registry(modules={}, cores=cores),
        workflows={"todo_detail_runner": TODO_DETAIL_RUNNER.spec},
    )
    workdir = tmp_path / "work"
    workdir.mkdir()
    return config, cores, workdir


def go(config, workdir, tmp_path, **kw):
    kw = with_loop_options(config, "todo_detail_runner", kw)
    return anyio.run(
        lambda: run("goal", workdir, config, on_event=None, log_file=tmp_path / "agent.jsonl", **kw)
    )


def test_component_for():
    assert component_for(None, None) == "plan"
    assert component_for({"tasks": []}, {"detail": True}) == "split"
    assert component_for({"tasks": []}, {"detail": "auto"}) == "execute"
    assert component_for({"tasks": []}, {"detail": False}) == "execute"


def test_plan_then_execute_until_done(tmp_path):
    plan = FakeStep(
        writes={
            "RESULT.json": result_json(
                {"action": "plan", "tasks": [{"title": "t1"}, {"title": "t2", "model": "b1"}]}
            ),
            "NEXT.md": "引継ぎメモ",
        }
    )
    config, cores, workdir = make_loop(
        tmp_path, [plan, complete_step(**{"out1.txt": "x"})], [complete_step()], guidance="ガイド"
    )
    assert go(config, workdir, tmp_path) == 0
    tasks = load_todo_state(workdir)["tasks"]
    assert [t["status"] for t in tasks] == ["done", "done"]
    assert "model" not in tasks[0] and tasks[1]["model"] == "b1"  # 省略した model は付けない
    claude, other = cores["claude"].requests, cores["other"].requests
    # plan は components.plan.model、model の無いタスクは execute（models.default）、b1 のタスクは other コア
    assert [r.model_id for r in claude] == ["a-model-2", "a-model-1"]
    assert [r.limits for r in claude] == [{"max_turns": 3}, {"max_turns": 5}]
    assert [r.model_id for r in other] == ["b-model-1"] and other[0].limits == {"max_turns": 6}
    for req in claude + other:
        assert req.access == "workspace-write"
        assert req.protected_paths == ((workdir / "todo.json").resolve(),)
    assert "ガイド" in claude[0].system_prompt and "ガイド" not in other[0].system_prompt
    assert "引継ぎメモ" in claude[1].prompt  # NEXT.md の注入
    assert not (workdir / "RESULT.json").exists()
    assert len((tmp_path / "agent.jsonl").read_text(encoding="utf-8").splitlines()) == 3


def test_split_component_and_cli_model(tmp_path):
    split = FakeStep(
        writes={
            "RESULT.json": result_json(
                {"action": "split", "tasks": [{"title": "c1"}, {"title": "c2", "model": "a1"}]}
            )
        }
    )
    config, cores, workdir = make_loop(tmp_path, [split, complete_step(), complete_step()])
    save_todo(workdir, [{"id": 1, "title": "coarse", "status": "pending", "detail": True}])
    # --model はタスクの model が無いときに components.<c>.model より優先する
    assert go(config, workdir, tmp_path, cli_model="a2") == 0
    assert [r.model_id for r in cores["other"].requests] == []  # split も --model（a2）で動く
    tasks = load_todo_state(workdir)["tasks"]
    assert [t["id"] for t in tasks] == [2, 3] and "model" not in tasks[0]
    assert [r.model_id for r in cores["claude"].requests] == ["a-model-2", "a-model-2", "a-model-1"]
    assert [r.limits for r in cores["claude"].requests][0] == {"max_turns": 7}


def test_split_uses_component_model(tmp_path):
    split = FakeStep(
        writes={
            "RESULT.json": result_json(
                {"action": "split", "tasks": [{"title": "c1"}, {"title": "c2"}]}
            )
        }
    )
    config, cores, workdir = make_loop(tmp_path, [complete_step(), complete_step()], [split])
    save_todo(workdir, [{"id": 1, "title": "coarse", "status": "pending", "detail": True}])
    assert go(config, workdir, tmp_path) == 0
    assert cores["other"].requests[0].limits == {"max_turns": 8}


def test_protected_todo_is_restored_and_counts_as_stagnant(tmp_path):
    tampered = result_json({"tasks": [{"id": 1, "title": "t", "status": "done"}]})
    steps = [complete_step(**{"todo.json": tampered}) for _ in range(2)]
    config, cores, workdir = make_loop(tmp_path, steps)
    tasks = [{"id": 1, "title": "t", "status": "pending", "detail": False}]
    save_todo(workdir, tasks)
    assert go(config, workdir, tmp_path) == 1  # max_stagnant = 2
    assert load_todo_state(workdir)["tasks"] == tasks  # 元に戻り、RESULT も適用されていない
    assert not (workdir / "RESULT.json").exists()
    rows = [
        json.loads(x) for x in (tmp_path / "agent.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert all(r["violations"] for r in rows)


def test_plan_writing_todo_directly_is_rejected(tmp_path):
    step = FakeStep(writes={"todo.json": result_json({"tasks": []})})
    config, cores, workdir = make_loop(tmp_path, [step, step])
    assert go(config, workdir, tmp_path) == 1
    assert not (workdir / "todo.json").exists()


def test_failed_status_aborts(tmp_path):
    step = FakeStep(result=AgentResult(status="limit_exceeded", terminal_reason="max_turns"))
    config, cores, workdir = make_loop(tmp_path, [step])
    assert go(config, workdir, tmp_path) == 1
    assert len(cores["claude"].requests) == 1


def test_max_turns_overrides_claude_only(tmp_path):
    config, cores, workdir = make_loop(tmp_path, [complete_step()], [complete_step()])
    save_todo(
        workdir,
        [
            {"id": 1, "title": "a", "status": "pending", "detail": False},
            {"id": 2, "title": "b", "status": "pending", "detail": False, "model": "b1"},
        ],
    )
    assert go(config, workdir, tmp_path, max_turns=42) == 0
    assert cores["claude"].requests[0].limits == {"max_turns": 42}
    assert cores["other"].requests[0].limits == {"max_turns": 6}


def test_task_model_outside_allowed_models_aborts(tmp_path):
    config, cores, workdir = make_loop(tmp_path, [])
    save_todo(
        workdir, [{"id": 1, "title": "a", "status": "pending", "detail": False, "model": "c1"}]
    )
    assert go(config, workdir, tmp_path) == 1
    assert cores["claude"].requests == []


def test_plan_prompt_shows_only_allowed_models(tmp_path):
    step = FakeStep()
    config, cores, workdir = make_loop(tmp_path, [step])
    go(config, workdir, tmp_path, max_stagnant=1)
    prompt = cores["claude"].requests[0].prompt
    assert "`b1`" in prompt and "`c1`" not in prompt


@pytest.mark.parametrize("bad", ["not json", '{"action": "complete", "tasks": [{"title": "x"}]}'])
def test_bad_result_is_stagnant(tmp_path, bad):
    config, cores, workdir = make_loop(tmp_path, [FakeStep(writes={"RESULT.json": bad})] * 2)
    save_todo(workdir, [{"id": 1, "title": "a", "status": "pending", "detail": False}])
    assert go(config, workdir, tmp_path) == 1
    assert load_todo_state(workdir)["tasks"][0]["status"] == "pending"


def _only_meta(tmp_path):
    (run_dir,) = (tmp_path / "runs").iterdir()
    return run_dir, json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))


def test_configured_models_recorded_and_task_model_override_shown(tmp_path, capsys):
    """設定上のモデルを meta に残し、タスクの model で別のモデルが使われたら runs show の冒頭で知らせる。"""
    from agentflow_workflows import runs

    config, _, workdir = make_loop(tmp_path, [complete_step()], [complete_step()])
    save_todo(
        workdir,
        [
            {"id": 1, "title": "t1", "status": "pending", "detail": False, "model": "b1"},
            {"id": 2, "title": "t2", "status": "pending", "detail": False},
        ],
    )
    assert go(config, workdir, tmp_path) == 0
    run_dir, meta = _only_meta(tmp_path)
    assert meta["configured_models"] == {"execute": "a1", "plan": "a2", "split": "b1"}
    capsys.readouterr()

    runs.main(["show", run_dir.name, "--log-file", str(tmp_path / "agent.jsonl")])
    out = capsys.readouterr().out
    assert "注意: components.execute.model=a1 だが、反復 01 は b1 で実行された" in out
    assert "反復 02" not in out.split("注意:")[1].splitlines()[0]


def test_configured_models_not_recorded_with_cli_model(tmp_path):
    config, _, workdir = make_loop(tmp_path, [complete_step()])
    save_todo(workdir, [{"id": 1, "title": "t1", "status": "pending", "detail": False}])
    assert go(config, workdir, tmp_path, cli_model="a2") == 0
    _, meta = _only_meta(tmp_path)
    assert meta["configured_models"] is None


@pytest.mark.usefixtures("no_sleep")
def test_wait_drops_the_result_of_the_failed_call(tmp_path):
    """失敗した回が書いた RESULT.json を、やり直した回の結果として適用しない。"""
    failed = complete_step()
    failed.result = AgentResult(status="failed", terminal_reason="error")
    config, cores, workdir = make_loop(tmp_path, [failed, FakeStep()])
    (workdir / "todo.json").write_text(
        json.dumps({"tasks": [{"id": 1, "title": "t", "status": "pending", "detail": False}]}),
        encoding="utf-8",
    )

    code = go(config, workdir, tmp_path, wait=True, max_total_minutes=60, max_iterations=1)

    assert code == 1
    assert len(cores["claude"].requests) == 2
    (task,) = json.loads((workdir / "todo.json").read_text(encoding="utf-8"))["tasks"]
    assert task["status"] == "pending"
