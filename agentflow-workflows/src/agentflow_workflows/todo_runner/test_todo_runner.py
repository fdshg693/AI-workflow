"""todo_runner のループを FakeCore で確かめる（完了・停滞・異常終了・上限）。実 API は呼ばない。"""

import json

import anyio
from agentflow.common.config import load_config
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentResult
from agentflow.common.registry import Registry
from agentflow_workflows.conftest import with_loop_options
from agentflow_workflows.entries import TODO_RUNNER
from agentflow_workflows.todo_runner.todo_runner import build_prompt, build_system_prompt, run

CONFIG = """
[models]
default = "m"
[models.m]
core = "claude"
id = "fake-model"
note = "テスト"
[models.o]
core = "other"
id = "other-model"
note = "別コア"
[workflows.todo_runner]
max_iterations = {max_iterations}
max_stagnant = 2
[workflows.todo_runner.components.worker]
limits.timeout_seconds = 5
limits.claude = {{ max_turns = 3 }}
limits.other = {{ max_turns = 9 }}
"""


def todo(*statuses: str) -> str:
    tasks = [{"id": i, "title": f"t{i}", "status": s} for i, s in enumerate(statuses, start=1)]
    return json.dumps({"tasks": tasks})


def setup(tmp_path, steps, other_steps=(), max_iterations=10):
    cores = {
        "claude": FakeCore(list(steps), name="claude"),
        "other": FakeCore(list(other_steps), name="other"),
    }
    path = tmp_path / "config.toml"
    path.write_text(CONFIG.format(max_iterations=max_iterations), encoding="utf-8")
    config = load_config(
        path,
        registry=Registry(modules={}, cores=cores),
        workflows={"todo_runner": TODO_RUNNER.spec},
    )
    return config, cores, tmp_path / "work"


def go(config, workdir, tmp_path, **kw):
    kw = with_loop_options(config, "todo_runner", kw)
    return anyio.run(
        lambda: run("goal", workdir, config, on_event=None, log_file=tmp_path / "agent.jsonl", **kw)
    )


def test_completes_all_tasks(tmp_path):
    steps = [
        FakeStep(writes={"todo.json": todo("done", "pending"), "NEXT.md": "次は t2"}),
        FakeStep(writes={"todo.json": todo("done", "done")}),
    ]
    config, cores, workdir = setup(tmp_path, steps)
    assert go(config, workdir, tmp_path) == 0
    reqs = cores["claude"].requests
    assert len(reqs) == 2
    assert reqs[0].access == "workspace-write" and reqs[0].protected_paths == ()
    assert reqs[0].limits == {"max_turns": 3} and reqs[0].model_id == "fake-model"
    assert "まだ存在しません" in reqs[0].prompt
    assert "次は t2" in reqs[1].prompt  # NEXT.md の注入
    assert (workdir / "NEXT.md").read_text(encoding="utf-8") == ""  # 注入後に空にする
    assert str(workdir) in reqs[0].system_prompt


def test_stagnation_aborts(tmp_path):
    steps = [FakeStep(writes={"todo.json": todo("pending")}), FakeStep(), FakeStep()]
    config, cores, workdir = setup(tmp_path, steps)
    assert go(config, workdir, tmp_path) == 1
    assert len(cores["claude"].requests) == 2  # max_stagnant = 2


def test_failed_status_aborts(tmp_path):
    steps = [FakeStep(result=AgentResult(status="failed", terminal_reason="error"))]
    config, cores, workdir = setup(tmp_path, steps)
    assert go(config, workdir, tmp_path) == 1
    rows = (tmp_path / "agent.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(rows[0])["outcome"] == "failed"


def test_timeout_aborts(tmp_path):
    # タイムアウトの検出そのものは common/test_run.py で確かめる。ここでは timeout の結果で中断することだけ見る
    steps = [FakeStep(result=AgentResult(status="timeout", terminal_reason="timeout"))]
    config, cores, workdir = setup(tmp_path, steps)
    assert go(config, workdir, tmp_path) == 1


def test_iteration_limit(tmp_path):
    steps = [
        FakeStep(writes={"todo.json": todo("done", "pending", "pending")}),
        FakeStep(writes={"todo.json": todo("done", "done", "pending")}),
    ]
    config, cores, workdir = setup(tmp_path, steps, max_iterations=2)
    assert go(config, workdir, tmp_path) == 1
    assert len(cores["claude"].requests) == 2


def test_already_done_does_not_call_agent(tmp_path):
    config, cores, workdir = setup(tmp_path, [])
    workdir.mkdir()
    (workdir / "todo.json").write_text(todo("done"), encoding="utf-8")
    assert go(config, workdir, tmp_path) == 0
    assert cores["claude"].requests == []


def test_cli_model_and_max_turns(tmp_path):
    config, cores, workdir = setup(tmp_path, [], [FakeStep(writes={"todo.json": todo("done")})])
    assert go(config, workdir, tmp_path, cli_model="o", max_turns=42) == 0
    # --max-turns は claude コアだけを上書きする
    assert cores["other"].requests[0].limits == {"max_turns": 9}

    config, cores, _ = setup(tmp_path, [FakeStep(writes={"todo.json": todo("done")})])
    assert go(config, tmp_path / "work2", tmp_path, max_turns=42) == 0
    assert cores["claude"].requests[0].limits == {"max_turns": 42}


def test_prompts_are_tool_neutral(tmp_path):
    text = build_system_prompt(tmp_path, "ガイド")
    for name in ("Read", "Write", "Edit", "Glob", "Grep", "Bash"):
        assert name not in text
    assert "ガイド" in text and str(tmp_path / "todo.json") in text
    broken = build_prompt("g", tmp_path, {"tasks": [], "parse_error": "bad"}, "")
    assert "壊れています" in broken and "引継ぎ事項はありません" in broken


def test_system_prompt_mentions_verify_only_when_given(tmp_path):
    plain = build_system_prompt(tmp_path, "ガイド")
    assert build_system_prompt(tmp_path, "ガイド", ()) == plain
    assert "検証" not in plain

    text = build_system_prompt(tmp_path, "ガイド", ["uv run pytest {workdir}"])
    assert text.startswith(plain)
    assert "- `uv run pytest {workdir}`" in text  # コマンドの中は置き換えない
    assert "だけのタスクは作らない" in text


def test_run_directory(tmp_path):
    steps = [
        FakeStep(writes={"todo.json": todo("done", "pending"), "NEXT.md": "次は t2"}),
        FakeStep(writes={"todo.json": todo("done", "done")}),
    ]
    config, _, workdir = setup(tmp_path, steps)
    assert go(config, workdir, tmp_path) == 0

    (run_dir,) = (tmp_path / "runs").iterdir()
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["goal"] == "goal" and meta["state_files"] == ["todo.json", "NEXT.md"]
    assert (meta["exit_code"], meta["stop_reason"]) == (0, "all_done")
    assert meta["totals"]["iterations"] == 2
    first, second = run_dir / "iterations" / "01", run_dir / "iterations" / "02"
    assert not any((first / "before").iterdir())  # 初回は state ファイルが無い
    assert (first / "after" / "NEXT.md").read_text(encoding="utf-8") == "次は t2"
    # NEXT.md は prepare で空になるので、その前に写した before/ に中身が残る
    assert (second / "before" / "NEXT.md").read_text(encoding="utf-8") == "次は t2"
    assert "次は t2" in (second / "prompt.md").read_text(encoding="utf-8")
    assert json.loads((second / "result.json").read_text(encoding="utf-8"))["status"] == "success"
    assert (second / "after" / "todo.json").read_text(encoding="utf-8") == todo("done", "done")
    # 全完了は 2 回目の後に判定するので、確かめるだけの 3 回目は作らない
    assert sorted(d.name for d in (run_dir / "iterations").iterdir()) == ["01", "02"]


def test_already_done_writes_stop_record(tmp_path):
    config, _, workdir = setup(tmp_path, [])
    workdir.mkdir()
    (workdir / "todo.json").write_text(todo("done"), encoding="utf-8")
    assert go(config, workdir, tmp_path) == 0

    (run_dir,) = (tmp_path / "runs").iterdir()
    first = run_dir / "iterations" / "01"
    assert json.loads((first / "stop.json").read_text(encoding="utf-8")) == {"reason": "all_done"}
    assert not (first / "result.json").exists()
