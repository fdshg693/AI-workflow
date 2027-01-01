import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agentflow.common.ask import is_running
from agentflow.common.interface import AgentEvent, AgentResult
from agentflow.common.run_record import (
    RunContext,
    RunNotFound,
    RunRecorder,
    agent_records,
    find_commits,
    git_info,
    new_run_id,
    read_iterations,
    resolve_run_dir,
    runs_dir,
)


def make_recorder(tmp_path, **kw):
    workdir = tmp_path / "work"
    workdir.mkdir(exist_ok=True)
    options = {
        "goal": "goal",
        "workdir": workdir,
        "state_files": ("todo.json", "NEXT.md"),
        "log_file": tmp_path / "logs" / "agent.jsonl",
    }
    options.update(kw)
    return RunRecorder("wf", **options)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_new_run_id_format():
    now = datetime(2026, 12, 2, 3, 4, 5, tzinfo=timezone.utc)
    run_id = new_run_id("todo_runner", now)
    assert re.fullmatch(r"20261202T030405Z-todo_runner-[0-9a-f]{4}", run_id)


def test_runs_dir_follows_log_file(tmp_path):
    assert runs_dir(tmp_path / "logs" / "agent.jsonl") == tmp_path / "logs" / "runs"


def test_start_and_finish_write_meta(tmp_path, capsys):
    config = tmp_path / "config.toml"
    config.write_text("x = 1\n", encoding="utf-8")
    recorder = make_recorder(tmp_path, config_path=config, argv=["todo_runner.py", "goal"])

    recorder.start(max_iterations=3, max_stagnant=2)
    meta = read_json(recorder.run_dir / "meta.json")
    assert recorder.run_dir == tmp_path / "logs" / "runs" / recorder.run_id
    assert meta["run_id"] == recorder.run_id
    assert meta["argv"] == ["todo_runner.py", "goal"]
    assert meta["limits"] == {"max_iterations": 3, "max_stagnant": 2}
    assert meta["config"]["sha256"] and len(meta["config"]["sha256"]) == 64
    assert meta["log_dir"] == str(tmp_path / "logs")
    assert meta["started_at"] and meta["finished_at"] is None
    assert meta["exit_code"] is None and meta["stop_reason"] is None

    recorder.finish(1, "stagnant")
    meta = read_json(recorder.run_dir / "meta.json")
    assert meta["exit_code"] == 1 and meta["stop_reason"] == "stagnant"
    assert meta["finished_at"]
    out = capsys.readouterr().out
    assert f"実行 ID: {recorder.run_id}（記録: {recorder.run_dir}）" in out
    assert f"実行 ID: {recorder.run_id} 終了（exit_code=1 stop_reason=stagnant）" in out


def test_iteration_files(tmp_path):
    recorder = make_recorder(tmp_path)
    recorder.start()
    workdir = recorder.workdir
    (workdir / "NEXT.md").write_text("handoff", encoding="utf-8")

    recorder.begin_iteration(1)
    (workdir / "NEXT.md").write_text("", encoding="utf-8")
    recorder.save_call(prompt="p", system_prompt="s", component="worker", alias="m", core="fake")
    (workdir / "todo.json").write_text("{}", encoding="utf-8")
    recorder.save_result(
        AgentResult(status="success", session_id="s1", usage={"total": 5}, cost_usd=0.1)
    )
    recorder.snapshot("after")

    directory = recorder.run_dir / "iterations" / "01"
    assert (directory / "before" / "NEXT.md").read_text(encoding="utf-8") == "handoff"
    assert not (directory / "before" / "todo.json").exists()
    assert (directory / "after" / "todo.json").read_text(encoding="utf-8") == "{}"
    assert (directory / "prompt.md").read_text(encoding="utf-8") == "p"
    assert (directory / "system_prompt.md").read_text(encoding="utf-8") == "s"
    result = read_json(directory / "result.json")
    assert result["session_id"] == "s1" and result["component"] == "worker"
    assert recorder.context() == RunContext(recorder.run_id, 1)
    assert recorder.meta["components"] == {"worker": {"alias": "m", "core": "fake"}}


def test_stop_file_is_read_back(tmp_path):
    recorder = make_recorder(tmp_path)
    recorder.start()
    recorder.begin_iteration(1)
    recorder.save_stop("prepare_stopped")
    recorder.begin_iteration(2)

    assert read_json(recorder.iteration_dir(1) / "stop.json") == {"reason": "prepare_stopped"}
    first, second = read_iterations(recorder.run_dir)
    assert first.stop == {"reason": "prepare_stopped"} and first.result is None
    assert second.stop is None  # 古い記録・コアの例外の回


@pytest.mark.parametrize(
    ("costs", "expected"),
    [([0.1, 0.2], 0.3), ([0.1, None], None), ([None, 0.2], None)],
)
def test_totals(tmp_path, costs, expected):
    recorder = make_recorder(tmp_path)
    recorder.start()
    for i, cost in enumerate(costs, start=1):
        recorder.begin_iteration(i)
        recorder.save_result(AgentResult(status="success", usage={"total": 5}, cost_usd=cost))
    assert recorder.meta["totals"] == {
        "iterations": 2,
        "cost_usd": expected,
        "usage": {"total": 10},
    }


def test_events_are_recorded_even_without_display(tmp_path):
    recorder = make_recorder(tmp_path)
    recorder.start()
    recorder.begin_iteration(1)
    shown = []

    recorder.wrap_on_event(None)(AgentEvent("text", "hello"))
    recorder.wrap_on_event(shown.append)(AgentEvent("tool", "Write"))
    recorder.wrap_on_event(None)(AgentEvent("tool", "Read", {"input": "a.py", "id": 1}))

    lines = (recorder.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    assert [(e["iteration"], e["kind"], e["text"]) for e in events] == [
        (1, "text", "hello"),
        (1, "tool", "Write"),
        (1, "tool", "Read"),
    ]
    assert [e.get("input") for e in events] == [None, None, "a.py"]
    assert "input" not in events[1] and "id" not in events[2]
    assert shown == [AgentEvent("tool", "Write")]


def test_tool_results_are_recorded_even_when_empty(tmp_path):
    recorder = make_recorder(tmp_path)
    recorder.start()
    recorder.begin_iteration(1)
    record = recorder.wrap_on_event(None)
    record(AgentEvent("tool_result", "Read", {"output": "無い", "is_error": True, "id": 1}))
    record(AgentEvent("tool_result", "Write", {"output": "", "is_error": False}))

    lines = (recorder.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [{k: v for k, v in json.loads(line).items() if k != "ts"} for line in lines]
    base = {"iteration": 1, "kind": "tool_result"}
    assert events == [
        {**base, "text": "Read", "output": "無い", "is_error": True},
        {**base, "text": "Write", "output": "", "is_error": False},
    ]


def test_git_info(tmp_path):
    assert git_info(tmp_path) is None
    subprocess.run(["git", "init", "-q", "-b", "dogfood/x", str(tmp_path)], check=True)
    info = git_info(tmp_path)
    assert info["head"] is None  # まだコミットが無い
    assert info["branch"] == "dogfood/x"
    assert Path(info["common_dir"]) == (tmp_path / ".git").resolve()  # git は Windows でも / で返す


def test_git_info_reads_non_ascii_branch(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "dogfood/表示", str(tmp_path)], check=True)
    assert git_info(tmp_path)["branch"] == "dogfood/表示"


def finished_run(tmp_path, run_id, stop_reason, **kw):
    recorder = make_recorder(tmp_path, run_id=run_id, **kw)
    recorder.start(max_iterations=1)
    recorder.finish(1 if stop_reason != "all_done" else 0, stop_reason)
    return recorder


def test_resumed_from_links_latest_unfinished_run_on_same_workdir(tmp_path, capsys):
    workdir = tmp_path / "work"
    workdir.mkdir()
    finished_run(tmp_path, "20261201T000000Z-wf-aaaa", "stagnant")
    finished_run(tmp_path, "20261202T000000Z-wf-bbbb", "max_iterations")
    finished_run(tmp_path, "20261203T000000Z-wf-cccc", "all_done")
    other = tmp_path / "other"
    other.mkdir()
    finished_run(tmp_path, "20261204T000000Z-wf-dddd", "max_iterations", workdir=other)
    capsys.readouterr()

    recorder = make_recorder(
        tmp_path, run_id="20261205T000000Z-wf-eeee", resume_note="途中の state から再開"
    )
    recorder.start(max_iterations=1)

    assert recorder.meta["resumed_from"] == "20261202T000000Z-wf-bbbb"
    assert read_json(recorder.run_dir / "meta.json")["resumed_from"] == "20261202T000000Z-wf-bbbb"
    assert "続き: 20261202T000000Z-wf-bbbb（途中の state から再開）\n" in capsys.readouterr().out


def test_resumed_from_is_none_without_resume_note(tmp_path):
    finished_run(tmp_path, "20261201T000000Z-wf-aaaa", "max_iterations")

    recorder = make_recorder(tmp_path, run_id="20261202T000000Z-wf-bbbb")
    recorder.start(max_iterations=1)

    assert recorder.meta["resumed_from"] is None


def test_resumed_from_ignores_other_workflow(tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    RunRecorder(
        "other_wf",
        goal="g",
        workdir=workdir,
        state_files=("todo.json",),
        log_file=tmp_path / "logs" / "agent.jsonl",
        run_id="20261201T000000Z-other_wf-aaaa",
    ).start()

    recorder = make_recorder(tmp_path, run_id="20261202T000000Z-wf-bbbb", resume_note="再開")
    recorder.start(max_iterations=1)

    assert recorder.meta["resumed_from"] is None


@dataclass(frozen=True)
class _Limits:
    max_iterations: int
    max_cost_usd: float | None = None


@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        (_Limits(40), {"max_iterations": 40}),  # 省略した任意の上限は落とす
        (_Limits(40, 1.5), {"max_iterations": 40, "max_cost_usd": 1.5}),
        ({"max_turns": 3, "max_cost_usd": None}, {"max_turns": 3}),
    ],
)
def test_result_keeps_core_limits(tmp_path, limits, expected):
    recorder = make_recorder(tmp_path)
    recorder.start()
    recorder.begin_iteration(1)
    recorder.save_call(
        prompt="p", system_prompt=None, component="worker", alias="m", core="fake", limits=limits
    )
    recorder.save_result(AgentResult(status="success"))
    assert read_json(recorder.iteration_dir(1) / "result.json")["limits"] == expected


def test_result_has_no_limits_key_without_limits(tmp_path):
    recorder = make_recorder(tmp_path)
    recorder.start()
    recorder.begin_iteration(1)
    recorder.save_call(prompt="p", system_prompt=None, component="worker", alias="m", core="fake")
    recorder.save_result(AgentResult(status="success"))
    assert "limits" not in read_json(recorder.iteration_dir(1) / "result.json")


# --- 記録を引く関数 ---
def make_run(tmp_path, run_id, *, workflow="todo_runner", goal="goal", session_id="sess-1234-abcd"):
    """RunRecorder で 1 反復分の実行ディレクトリと agent.jsonl の行を作る。"""
    log_file = tmp_path / "logs" / "agent.jsonl"
    workdir = tmp_path / f"work-{run_id}"
    workdir.mkdir()
    (workdir / "todo.json").write_text('{"tasks": [{"done": false}]}\n', encoding="utf-8")
    recorder = RunRecorder(
        workflow,
        goal=goal,
        workdir=workdir,
        state_files=("todo.json", "NEXT.md"),
        log_file=log_file,
        run_id=run_id,
    )
    recorder.start(max_iterations=3)
    recorder.begin_iteration(1)
    recorder.save_call(
        prompt="PROMPT", system_prompt="SYS", component="worker", alias="haiku", core="claude"
    )
    recorder.wrap_on_event(None)(type("E", (), {"kind": "text", "text": "hello"})())
    (workdir / "todo.json").write_text('{"tasks": [{"done": true}]}\n', encoding="utf-8")
    recorder.snapshot("agent")
    (workdir / "NEXT.md").write_text("next\n", encoding="utf-8")
    recorder.snapshot("after")
    recorder.save_result(
        AgentResult(
            status="success",
            terminal_reason="completed",
            model="claude-haiku",
            session_id=session_id,
            num_turns=3,
            usage={"total_tokens": 10},
            cost_usd=0.01,
        )
    )
    recorder.finish(0, "all_done")
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": run_id, "iteration": 1, "session_id": session_id}) + "\n")
    return recorder, log_file


def test_resolve_not_found_lists_newest_five(tmp_path):
    for day in range(1, 8):
        _, log_file = make_run(tmp_path, f"202612{day:02d}T000000Z-todo_runner-{day:04x}")
    with pytest.raises(RunNotFound) as exc_info:
        resolve_run_dir("nope", log_file)
    msg = str(exc_info.value)
    assert "実行が見つかりません: nope" in msg
    listed = [line.strip() for line in msg.splitlines()[2:]]
    assert listed == [f"202612{day:02d}T000000Z-todo_runner-{day:04x}" for day in range(7, 2, -1)]


def test_resolve_not_found_without_runs_has_no_candidates(tmp_path):
    with pytest.raises(RunNotFound) as exc_info:
        resolve_run_dir("nope", tmp_path / "logs" / "agent.jsonl")
    assert "候補" not in str(exc_info.value)


def test_agent_records_skips_old_and_broken_lines(tmp_path):
    log_file = tmp_path / "agent.jsonl"
    log_file.write_text(
        '{"workflow": "todo_runner"}\n{broken\n{"run_id": "r1", "iteration": 1}\n{"run_id": "r2"}\n',
        encoding="utf-8",
    )
    assert agent_records("r1", log_file) == [{"run_id": "r1", "iteration": 1}]


def test_find_commits_by_trailer(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    git("commit", "-q", "--allow-empty", "-m", "dogfood: iter 1\n\nRun-Id: r1\nIteration: 1")
    git("commit", "-q", "--allow-empty", "-m", "feat: 取り込み表示\n\nDogfood-Run: r1")
    git("commit", "-q", "--allow-empty", "-m", "other\n\nRun-Id: r2")

    found = find_commits("r1", repo / ".git")
    assert sorted(c["kind"] for c in found) == ["iteration", "merged"]
    # git の出力は UTF-8。ロケールの文字コード（Windows の cp932 など）で読まない
    assert {c["subject"] for c in found} == {"dogfood: iter 1", "feat: 取り込み表示"}
    assert find_commits("r1", tmp_path / "missing") == []
    assert find_commits("r1", None) == []


# --- やり直し（--wait） ---
def test_retry_moves_the_failed_result_and_counts_one_iteration(tmp_path):
    recorder = make_recorder(tmp_path)
    recorder.start()
    recorder.begin_iteration(1)
    recorder.save_call(prompt="p", system_prompt=None, component="worker", alias="m", core="fake")
    failed = AgentResult(
        status="failed", session_id="s1", usage={"total_tokens": 3}, cost_usd=0.5, violations=("x",)
    )
    recorder.save_result(failed)
    recorder.save_retry("overloaded", 30.0)
    result_path = recorder.iteration_dir(1) / "result.json"
    assert not result_path.exists()

    recorder.save_result(AgentResult(status="success", usage={"total_tokens": 4}, cost_usd=1.0))
    recorder.finish(0, "all_done")

    (record,) = read_iterations(recorder.run_dir)
    (retry,) = record.retries
    assert (retry["status"], retry["session_id"], retry["component"]) == ("failed", "s1", "worker")
    assert (retry["retry_reason"], retry["wait_seconds"]) == ("overloaded", 30)
    assert retry["violations"] == ["x"]
    assert record.result["status"] == "success"
    totals = read_json(recorder.run_dir / "meta.json")["totals"]
    assert totals == {"iterations": 1, "cost_usd": 1.5, "usage": {"total_tokens": 7}}


def test_waiting_is_in_meta_only_while_waiting(tmp_path):
    recorder = make_recorder(tmp_path)
    recorder.start()
    path = recorder.run_dir / "meta.json"
    assert "waiting" not in read_json(path)
    recorder.start_waiting("usage_limit", 1_800_000_000)
    assert read_json(path)["waiting"] == {
        "reason": "usage_limit",
        "until": "2027-01-15T08:00:00+00:00",
    }
    recorder.stop_waiting()
    assert "waiting" not in read_json(path)
    recorder.start_waiting("overloaded", 1_800_000_000)
    recorder.finish(None, "cancelled")
    assert "waiting" not in read_json(path)


def test_ask_lock_covers_the_run_and_outlives_the_final_meta(tmp_path, monkeypatch):
    """run_id を見た人が、始まったばかりや終わった直後の実行を「異常に消えた」と取り違えない。"""
    recorder = make_recorder(tmp_path)
    seen = []
    write_meta = RunRecorder._write_meta

    def spy(self):
        write_meta(self)
        meta = read_json(self.run_dir / "meta.json")
        seen.append((meta["stop_reason"], is_running(self.asks_dir)))

    monkeypatch.setattr(RunRecorder, "_write_meta", spy)
    recorder.start(ask=True)
    recorder.finish(0, "all_done")
    assert seen == [(None, True), ("all_done", True)]
    assert not is_running(recorder.asks_dir)
    assert not list(recorder.run_dir.glob(".*"))  # 置き換えの一時ファイルを残さない
