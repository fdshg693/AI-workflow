import json
import shutil
import time
from datetime import datetime

import pytest

from agentflow.common.ask import Answer, close_question
from agentflow.common.interface import AgentEvent, AgentResult
from agentflow.common.run_record import (
    COMMIT_FILE,
    VERIFY_FILE,
    RunNotFound,
    RunRecorder,
    list_run_dirs,
    read_iterations,
    resolve_run_dir,
)
from agentflow.common.test_ask import put, put_approval
from agentflow.common.test_run_record import make_run
from agentflow.test_core_views import AGY_USAGE, CLINE_USAGE
from agentflow_workflows import runs


def run_cli(capsys, *argv):
    code = runs.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_list_newest_first_and_filters(tmp_path, capsys):
    _, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    make_run(tmp_path, "20261202T000000Z-todo_detail_runner-bbbb", workflow="todo_detail_runner")
    capsys.readouterr()

    assert [d.name for d in list_run_dirs(log_file)] == [
        "20261202T000000Z-todo_detail_runner-bbbb",
        "20261201T000000Z-todo_runner-aaaa",
    ]
    code, out, _ = run_cli(capsys, "list", "--log-file", str(log_file), "--json")
    rows = json.loads(out)
    assert code == 0
    assert rows[0]["run_id"].endswith("bbbb") and rows[0]["iterations"] == 1
    assert rows[1]["stop_reason"] == "all_done" and rows[1]["cost_usd"] == 0.01

    _, out, _ = run_cli(
        capsys, "list", "--log-file", str(log_file), "--workflow", "todo_runner", "--json"
    )
    assert [r["run_id"] for r in json.loads(out)] == ["20261201T000000Z-todo_runner-aaaa"]

    _, out, _ = run_cli(capsys, "list", "--log-file", str(log_file), "--limit", "1")
    assert "bbbb" in out and "aaaa" not in out


@pytest.mark.parametrize(("cost", "shown"), [(0.01, "$0.0100"), (None, "-")])
def test_totals_of_a_running_run(tmp_path, capsys, cost, shown):
    """終わるまで meta.json に合計は無いので、反復の記録から出す。"""
    run_id = "20261201T000000Z-todo_runner-aaaa"
    recorder, log_file = make_run(tmp_path, run_id)
    meta_path = recorder.run_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta |= {"finished_at": None, "totals": {"iterations": 0, "cost_usd": None, "usage": {}}}
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    result_path = recorder.iteration_dir(1) / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) | {"cost_usd": cost}
    result_path.write_text(json.dumps(result), encoding="utf-8")
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", str(log_file))
    assert f"合計: 反復 1  コスト {shown}" in out
    _, out, _ = run_cli(capsys, "list", "--log-file", str(log_file), "--json")
    assert json.loads(out)[0]["cost_usd"] == cost


def test_list_empty(tmp_path, capsys):
    code, out, _ = run_cli(capsys, "list", "--log-file", str(tmp_path / "agent.jsonl"))
    assert code == 0 and "実行記録がありません" in out


def test_resolve_prefix(tmp_path, capsys):
    _, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    make_run(tmp_path, "20261201T000000Z-todo_runner-aabb")
    capsys.readouterr()

    assert resolve_run_dir("20261201T000000Z-todo_runner-aaaa", log_file).name.endswith("aaaa")
    with pytest.raises(RunNotFound, match="複数"):
        resolve_run_dir("20261201T000000Z-todo_runner-aa", log_file)
    assert resolve_run_dir("aabb", log_file).name.endswith("aabb")  # 末尾の 16 進
    with pytest.raises(RunNotFound, match="見つかりません"):
        resolve_run_dir("nope", log_file)

    code, _, err = run_cli(capsys, "show", "20261201", "--log-file", str(log_file))
    assert code == 1 and "aaaa" in err and "aabb" in err


def test_show_table_and_transcript(tmp_path, capsys):
    run_id = "20261201T000000Z-todo_runner-aaaa"
    _, log_file = make_run(tmp_path, run_id)
    capsys.readouterr()

    code, out, _ = run_cli(capsys, "show", "20261201", "--log-file", str(log_file))
    assert code == 0
    assert f"実行 ID: {run_id}" in out
    assert "stop_reason: all_done" in out
    line = next(line for line in out.splitlines() if line.startswith("01 "))
    assert "worker" in line and "success" in line and "sess-123" in line
    assert "agent-logs show claude:sess-1234-abcd" in out

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", str(log_file), "--json")
    data = json.loads(out)
    assert data["iterations"][0]["result"]["session_id"] == "sess-1234-abcd"
    assert data["agent_records"] == [
        {"run_id": run_id, "iteration": 1, "session_id": "sess-1234-abcd"}
    ]
    assert data["transcripts"][0]["command"].endswith("agent-logs show claude:sess-1234-abcd")


def test_show_transcript_for_agy_core(tmp_path, capsys):
    run_id = "20261204T000000Z-todo_runner-abcd"
    recorder, log_file = make_run(tmp_path, run_id, session_id="conv-agy-9999")
    result_path = recorder.iteration_dir(1) / "result.json"
    result_data = json.loads(result_path.read_text(encoding="utf-8"))
    result_data["core"] = "agy"
    result_path.write_text(json.dumps(result_data), encoding="utf-8")
    capsys.readouterr()

    code, out, _ = run_cli(capsys, "show", run_id, "--log-file", str(log_file))
    assert code == 0
    assert "agent-logs show antigravity:conv-agy-9999" in out

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", str(log_file), "--json")
    data = json.loads(out)
    assert data["transcripts"][0]["command"].endswith("agent-logs show antigravity:conv-agy-9999")


def test_show_commit_and_verify_columns(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    it_dir = recorder.iteration_dir(1)
    (it_dir / COMMIT_FILE).write_text(
        json.dumps({"hash": "0123456789abcdef", "subject": "s", "insertions": 3, "deletions": 1}),
        encoding="utf-8",
    )
    (it_dir / VERIFY_FILE).write_text(
        json.dumps(
            {
                "ok": False,
                "tail": "boom",
                "commands": [{"command": "pytest -x", "exit_code": 1, "duration_s": 0.5}],
            }
        ),
        encoding="utf-8",
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    line = next(line for line in out.splitlines() if line.startswith("01 "))
    assert "01234567 +3/-1" in line and line.endswith("fail (pytest -x — 終了コード 1)")

    (it_dir / COMMIT_FILE).write_text("null", encoding="utf-8")
    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    assert "差分なし" in out

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "-i", "1", "--log-file", str(log_file))
    assert "検証: fail" in out and "boom" in out
    assert "$ pytest -x  （終了コード 1、0.5 秒）" in out and "verify.log" in out


def test_show_verify_summary_from_last_nonempty_tail_line(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    (recorder.iteration_dir(1) / VERIFY_FILE).write_text(
        json.dumps({"ok": True, "tail": "...\n===== 185 passed, 1 skipped in 3.2s =====\n\n"}),
        encoding="utf-8",
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    line = next(line for line in out.splitlines() if line.startswith("01 "))
    assert line.endswith("pass (185 passed, 1 skipped in 3.2s)")


def _write_todo(directory, statuses):
    directory.mkdir(parents=True, exist_ok=True)
    tasks = [{"id": i, "title": f"t{i}", "status": s} for i, s in enumerate(statuses)]
    (directory / "todo.json").write_text(json.dumps({"tasks": tasks}), encoding="utf-8")


def test_show_done_column_warning_and_final_next(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    it1 = recorder.iteration_dir(1)
    _write_todo(it1 / "before", ["pending", "pending", "pending"])
    _write_todo(it1 / "after", ["done", "done", "pending"])
    recorder.begin_iteration(2)
    it2 = recorder.iteration_dir(2)
    _write_todo(it2 / "before", ["done", "done", "pending"])
    _write_todo(it2 / "after", ["done", "done", "done"])
    (it2 / "after" / "NEXT.md").write_text(
        "\n".join(f"line {n}" for n in range(25)) + "\n", encoding="utf-8"
    )
    recorder.begin_iteration(3)  # 古い all_done の記録: before/ だけの回
    (recorder.iteration_dir(3) / "before").mkdir(parents=True, exist_ok=True)
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    header = next(line for line in out.splitlines() if line.startswith("# "))
    assert "OUTCOME  DONE" in header
    rows = {line[:2]: line.split() for line in out.splitlines() if line[:2] in ("01", "02", "03")}
    assert [rows[n][4] for n in ("01", "02", "03")] == ["+2", "+1", "-"]
    assert "警告: 反復 01 で 2 件まとめて done" in out
    assert "反復 02 で" not in out
    assert "最後の NEXT.md:\n  line 0\n" in out
    assert "  line 19\n" in out and "line 20" not in out and "残り 5 行" in out

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file), "--json")
    data = json.loads(out)
    assert [it["newly_done"] for it in data["iterations"]] == [["t0", "t1"], ["t2"], None]
    assert data["final_next"].splitlines()[-1] == "line 24"


def test_show_stop_reason_for_prepare_stopped_iteration(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    recorder.begin_iteration(2)
    recorder.save_stop("all_done")
    recorder.begin_iteration(3)  # stop.json の無い古い記録（コアの例外など）は none のまま
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    rows = {line[:2]: line for line in out.splitlines() if line[:2] in ("01", "02", "03")}
    assert "success" in rows["01"]
    assert "stop: all_done" in rows["02"]
    assert " none " in rows["03"]

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "-i", "2", "--log-file", str(log_file))
    assert "結果: なし（stop: all_done。起動時点で全タスクが完了" in out

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file), "--json")
    stops = [it["stop"] for it in json.loads(out)["iterations"]]
    assert stops == [None, {"reason": "all_done"}, None]


def test_show_fix_final_verify_iteration_is_last_verify(tmp_path, capsys):
    """修正反復は OUTCOME に（修正）と出し、その検証を最後の検証として扱う（通れば警告しない）。"""
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    (recorder.iteration_dir(1) / VERIFY_FILE).write_text(
        json.dumps({"ok": False, "tail": "boom"}), encoding="utf-8"
    )
    recorder.begin_iteration(2)
    recorder.save_call(
        prompt="FIX",
        system_prompt="SYS",
        component="worker",
        alias="haiku",
        core="claude",
        fix_final_verify=True,
    )
    recorder.save_result(AgentResult(status="success"))
    verify_file = recorder.iteration_dir(2) / VERIFY_FILE
    verify_file.write_text(json.dumps({"ok": True, "tail": "1 passed"}), encoding="utf-8")
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    rows = {line[:2]: line for line in out.splitlines() if line[:2] in ("01", "02")}
    assert "（修正）" not in rows["01"]
    assert "success（修正）" in rows["02"]
    assert "警告: 最後の検証" not in out

    verify_file.write_text(json.dumps({"ok": False, "tail": "still"}), encoding="utf-8")
    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    assert "警告: 最後の検証（反復 02）が失敗したまま" in out

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file), "--json")
    results = [it["result"] for it in json.loads(out)["iterations"]]
    assert "fix_final_verify" not in results[0]
    assert results[1]["fix_final_verify"] is True


def test_show_iteration_detail(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    capsys.readouterr()

    code, out, _ = run_cli(
        capsys,
        "show",
        recorder.run_id,
        "-i",
        "1",
        "--events",
        "--prompt",
        "--log-file",
        str(log_file),
    )
    assert code == 0
    assert "結果: success (completed)" in out
    assert "todo.json（エージェント）" in out and '+{"tasks": [{"done": true}]}' in out
    assert "NEXT.md（after_run）" in out and "+next" in out
    assert "[text] hello" in out
    assert "=== system_prompt.md ===\nSYS" in out and "=== prompt.md ===\nPROMPT" in out

    _, out, _ = run_cli(
        capsys, "show", recorder.run_id, "-i", "1", "--log-file", str(log_file), "--json"
    )
    data = json.loads(out)
    assert data["prompt"] == "PROMPT" and data["events"][0]["text"] == "hello"
    assert {d["file"] for d in data["state_diffs"]} == {"todo.json", "NEXT.md"}

    code, _, err = run_cli(capsys, "show", recorder.run_id, "-i", "9", "--log-file", str(log_file))
    assert code == 1 and "反復 9" in err


def test_show_events_with_tool_input(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    record = recorder.wrap_on_event(None)
    record(AgentEvent("tool", "Read", {"input": '{"file_path": "a.py"}'}))
    record(AgentEvent("tool", "Read: failed"))
    capsys.readouterr()

    show = ("show", recorder.run_id, "-i", "1", "--log-file", str(log_file))
    _, out, _ = run_cli(capsys, *show, "--events")
    lines = out.splitlines()
    assert any(line.endswith('[tool] Read {"file_path": "a.py"}') for line in lines)
    assert any(line.endswith("[tool] Read: failed") for line in lines)

    _, out, _ = run_cli(capsys, *show, "--json")
    assert json.loads(out)["events"][1]["input"] == '{"file_path": "a.py"}'


def test_show_events_with_tool_result(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    record = recorder.wrap_on_event(None)
    record(AgentEvent("tool_result", "Read", {"output": "無い", "is_error": True}))
    record(AgentEvent("tool_result", "Write", {"output": "", "is_error": False}))
    capsys.readouterr()

    show = ("show", recorder.run_id, "-i", "1", "--log-file", str(log_file), "--events")
    _, out, _ = run_cli(capsys, *show)
    lines = out.splitlines()
    assert any(line.endswith("[tool_result] Read（失敗）: 無い") for line in lines)
    assert any(line.endswith("[tool_result] Write: （空）") for line in lines)


def test_show_iteration_final_answer(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    show = ("show", recorder.run_id, "-i", "1", "--log-file", str(log_file))
    _, out, _ = run_cli(capsys, *show)
    assert "最後の応答" not in out  # final の無い古い記録

    recorder.wrap_on_event(None)(AgentEvent("final", "1 行目\n2 行目"))
    _, out, _ = run_cli(capsys, *show)
    assert "\n最後の応答:\n  1 行目\n  2 行目\n" in out
    assert "イベント（" not in out


def test_events_requires_iteration(tmp_path, capsys):
    with pytest.raises(SystemExit):
        runs.main(["show", "x", "--events", "--log-file", str(tmp_path / "a.jsonl")])


def test_copilot_cli_show_timeout_with_custom_home(tmp_path, capsys):
    run_id = "20261201T000000Z-todo_runner-aaaa"
    recorder, log_file = make_run(tmp_path, run_id)
    recorder.save_call(
        prompt="p", system_prompt=None, component="worker", alias="m", core="copilot_cli"
    )
    recorder.save_result(
        AgentResult(status="timeout", session_id="session-1", extra={"copilot_home": str(tmp_path)})
    )
    expected = str(tmp_path / "session-state/session-1/events.jsonl")
    for args in ((), ("--iteration", "1")):
        code, out, _ = run_cli(capsys, "show", run_id, "--log-file", str(log_file), *args)
        assert code == 0 and expected in out
        code, out, _ = run_cli(capsys, "show", run_id, "--log-file", str(log_file), *args, "--json")
        data = json.loads(out)
        transcript = data["transcript"] if args else data["transcripts"][0]
        assert transcript["path"] == expected


def test_show_resumed_from(tmp_path, capsys):
    run_id = "20261201T000000Z-todo_runner-aaaa"
    recorder, log_file = make_run(tmp_path, run_id)
    meta_path = recorder.run_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["resumed_from"] = "20261130T000000Z-todo_runner-ffff"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", str(log_file))
    assert "続き: 20261130T000000Z-todo_runner-ffff" in out


def test_show_verify_failure_names_command_not_last_line(tmp_path, capsys):
    """make 経由の失敗でも、出力の最終行（make: Leaving directory ...）ではなく失敗したコマンドを出す。"""
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    (recorder.iteration_dir(1) / VERIFY_FILE).write_text(
        json.dumps(
            {
                "ok": False,
                "tail": "error TS2304\nmake: Leaving directory '/x'",
                "commands": [
                    {"command": "make test", "exit_code": 0},
                    {"command": "make lint", "exit_code": 2},
                ],
            }
        ),
        encoding="utf-8",
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    line = next(line for line in out.splitlines() if line.startswith("01 "))
    assert line.endswith("fail (make lint — 終了コード 2)")
    # 最後の検証が失敗したまま all_done（make_run は all_done で終える）
    assert "警告: 最後の検証（反復 01）が失敗したまま全タスクが完了しました" in out


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ({"command": "slow", "exit_code": None, "timed_out": True}, "fail (slow — タイムアウト)"),
        (
            {"command": "nope", "exit_code": None, "error": "not found"},
            "fail (nope — 起動できません: not found)",
        ),
    ],
)
def test_show_verify_failure_timeout_and_start_error(tmp_path, capsys, command, expected):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    (recorder.iteration_dir(1) / VERIFY_FILE).write_text(
        json.dumps({"ok": False, "tail": "", "commands": [command]}), encoding="utf-8"
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    line = next(line for line in out.splitlines() if line.startswith("01 "))
    assert line.endswith(expected)


def test_show_verify_failure_without_commands_falls_back_to_tail(tmp_path, capsys):
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    (recorder.iteration_dir(1) / VERIFY_FILE).write_text(
        json.dumps({"ok": False, "tail": "boom"}), encoding="utf-8"
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    line = next(line for line in out.splitlines() if line.startswith("01 "))
    assert line.endswith("fail (boom)")


def add_iteration(recorder, number, core, result, limits=None):
    recorder.begin_iteration(number)
    recorder.save_call(
        prompt="p", system_prompt=None, component="worker", alias="m", core=core, limits=limits
    )
    recorder.save_result(result)


def make_core_run(tmp_path, *iterations):
    """(コア, AgentResult, 上限) を 1 反復ずつ記録した実行を作る。"""
    log_file = tmp_path / "logs" / "agent.jsonl"
    recorder = RunRecorder(
        "todo_runner",
        goal="goal",
        workdir=tmp_path,
        state_files=(),
        log_file=log_file,
        run_id="20261201T000000Z-todo_runner-aaaa",
    )
    recorder.start()
    for number, (core, result, limits) in enumerate(iterations, 1):
        add_iteration(recorder, number, core, result, limits)
    recorder.finish(0, "max_iterations")
    return recorder.run_id, str(log_file)


USED_CASES = [
    ("agy", {"num_turns": 1, "extra": {"steps": 24}}, {"max_steps": 80}, "24/80 steps"),
    ("codex", {"extra": {"items": 21}}, {"max_items": 120}, "21/120 items"),
    ("cline", {"num_turns": 38}, {"max_iterations": 40}, "38/40 iterations"),
    ("copilot_cli", {"num_turns": 21}, {"max_turns": 80}, "21/80 turns"),
    ("copilot", {"num_turns": 21}, {"max_turns": 80}, "21/80 turns"),
    ("cursor", {"num_turns": 21}, {"max_turns": 80}, "21/80 turns"),
    ("claude", {"num_turns": 21}, {"max_turns": 15}, "21 turns"),
    ("agy", {"num_turns": 1, "extra": {"steps": 24}}, None, "24 steps"),  # 上限の無い古い記録
    ("agy", {"num_turns": 1}, {"max_steps": 80}, "-"),
    ("codex", {}, {"max_items": 120}, "-"),
]


@pytest.mark.parametrize(("core", "fields", "limits", "expected"), USED_CASES)
def test_show_used_in_the_unit_of_the_limit(tmp_path, capsys, core, fields, limits, expected):
    run_id, log_file = make_core_run(
        tmp_path, (core, AgentResult(status="success", **fields), limits)
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", log_file)
    header = next(line for line in out.splitlines() if line.startswith("# "))
    row = next(line for line in out.splitlines() if line.startswith("01 "))
    assert "TURNS" not in header
    assert row[header.index("USED") : header.index("COST")].strip() == expected

    _, out, _ = run_cli(capsys, "show", run_id, "-i", "1", "--log-file", log_file)
    line = next(line for line in out.splitlines() if line.startswith("使用量: "))
    assert line.startswith(f"使用量: {expected}")
    assert ("max_turns=15 とは数え方が違う" in line) is (core == "claude")


def test_show_tokens_of_mixed_cores(tmp_path, capsys):
    """コアが混ざっても反復ごとの内訳を足す。--json の記録は変えない。"""
    run_id, log_file = make_core_run(
        tmp_path,
        ("agy", AgentResult(status="success", usage=AGY_USAGE), {"max_total_tokens": 200000}),
        ("cline", AgentResult(status="success", usage=CLINE_USAGE), None),
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", log_file)
    assert "トークン 2,020（新規の入力 200・キャッシュの読み取り 1,800・出力 20）" in out

    _, out, _ = run_cli(capsys, "show", run_id, "-i", "1", "--log-file", log_file)
    assert (
        "トークン: 1,010（新規の入力 100・キャッシュの読み取り 900・出力 10）  上限 200,000" in out
    )

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", log_file, "--json")
    data = json.loads(out)
    assert data["meta"]["totals"]["usage"]["total_tokens"] == 1120
    assert data["iterations"][0]["result"]["limits"] == {"max_total_tokens": 200000}


@pytest.mark.parametrize(
    ("core", "usage", "expected"),
    [("cursor", CLINE_USAGE, "トークン 2,020\n"), ("agy", {}, "トークン 1,010\n")],
)
def test_show_run_tokens_without_split(tmp_path, capsys, core, usage, expected):
    """内訳の分からない反復が混じれば合計だけにする。"""
    run_id, log_file = make_core_run(
        tmp_path,
        ("cline", AgentResult(status="success", usage=CLINE_USAGE), None),
        (core, AgentResult(status="success", usage=usage), None),
    )
    capsys.readouterr()
    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", log_file)
    assert expected in out


def test_show_tool_failures(tmp_path, capsys):
    errors = [
        "read_file: not found: a.py",
        "replace_in_file: oldString not found",
        "replace_in_file: 2 matches",
    ]
    cases = [
        ("cline", "success", {"tool_errors": errors}, "3 件（replace_in_file 2・read_file 1）"),
        ("copilot_cli", "success", {"tool_failures": 4}, "4 件"),
        ("agy", "success", {"steps": 3}, "0 件"),
        ("claude", "success", {}, "記録なし"),
        ("cline", "timeout", {}, "記録なし"),
    ]
    run_id, log_file = make_core_run(
        tmp_path,
        *(
            (core, AgentResult(status=status, extra=extra), None)
            for core, status, extra, _ in cases
        ),
    )
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", log_file)
    lines = [line for line in out.splitlines() if line.startswith("ツールの失敗")]
    assert lines == [
        "ツールの失敗: 反復 01 で 3 件（replace_in_file 2・read_file 1）、反復 02 で 4 件"
    ]
    for number, (*_, expected) in enumerate(cases, 1):
        _, out, _ = run_cli(capsys, "show", run_id, "-i", str(number), "--log-file", log_file)
        assert f"ツールの失敗: {expected}\n" in out


def test_show_without_tool_failures_has_no_line(tmp_path, capsys):
    run_id, log_file = make_core_run(tmp_path, ("cline", AgentResult(status="success"), None))
    capsys.readouterr()
    _, out, _ = run_cli(capsys, "show", run_id, "--log-file", log_file)
    assert "ツールの失敗" not in out


def _state_diffs(tmp_path, capsys, snapshots):
    """写し（フォルダ名 → ファイル名と中身。None はフォルダ自体が無い）から `state_diffs` を引く。"""
    recorder, log_file = make_run(tmp_path, "20261201T000000Z-todo_runner-aaaa")
    capsys.readouterr()
    it_dir = read_iterations(list_run_dirs(log_file)[0])[0].path
    for snap in ("before", "agent", "after"):
        shutil.rmtree(it_dir / snap, ignore_errors=True)
        if snapshots[snap] is None:
            continue
        (it_dir / snap).mkdir()
        for name, text in snapshots[snap].items():
            (it_dir / snap / name).write_text(text, encoding="utf-8")
    argv = ("show", recorder.run_id, "-i", "1", "--log-file", str(log_file), "--json")
    _, out, _ = run_cli(capsys, *argv)
    return json.loads(out)["state_diffs"]


def test_state_diffs_of_changed_added_and_unchanged_files(tmp_path, capsys):
    diffs = _state_diffs(
        tmp_path,
        capsys,
        {
            "before": {"todo.json": "a\n"},
            "agent": {"todo.json": "b\n"},
            "after": {"todo.json": "b\n", "NEXT.md": "next\n"},
        },
    )
    assert diffs == [
        {
            "file": "todo.json",
            "step": "エージェント",
            "from": "before",
            "to": "agent",
            "diff": "--- before/todo.json\n+++ agent/todo.json\n@@ -1 +1 @@\n-a\n+b\n",
        },
        {
            "file": "NEXT.md",
            "step": "after_run",
            "from": "agent",
            "to": "after",
            "diff": "--- /dev/null\n+++ after/NEXT.md\n@@ -0,0 +1 @@\n+next\n",
        },
    ]


def test_state_diffs_skip_missing_snapshot_dir(tmp_path, capsys):
    snapshots = {"before": {"todo.json": "a\n"}, "agent": None, "after": None}
    assert _state_diffs(tmp_path, capsys, snapshots) == []


def test_state_diffs_report_file_missing_in_existing_dir_as_deletion(tmp_path, capsys):
    snapshots = {"before": {"todo.json": "a\n"}, "agent": {}, "after": None}
    assert _state_diffs(tmp_path, capsys, snapshots) == [
        {
            "file": "todo.json",
            "step": "エージェント",
            "from": "before",
            "to": "agent",
            "diff": "--- before/todo.json\n+++ /dev/null\n@@ -1 +0,0 @@\n-a\n",
        }
    ]


def test_state_diffs_compare_after_even_if_agent_dir_is_missing(tmp_path, capsys):
    snapshots = {"before": {"todo.json": "a\n"}, "agent": None, "after": {"todo.json": "a\n"}}
    diffs = _state_diffs(tmp_path, capsys, snapshots)
    assert [(d["from"], d["to"]) for d in diffs] == [("agent", "after")]
    assert diffs[0]["diff"].startswith("--- /dev/null\n+++ after/todo.json\n")


# --- やり直し（--wait） ---
def test_show_retries(tmp_path, capsys):
    """やり直す前の呼び出しも、回数・理由・費用・トークン・セッションに出る。"""

    def result(status, session_id, cost):
        usage = {
            "input_tokens": 1,
            "cache_creation_input_tokens": 2,
            "cache_read_input_tokens": 3,
            "output_tokens": 4,
        }
        return AgentResult(
            status=status, terminal_reason="why", session_id=session_id, usage=usage, cost_usd=cost
        )

    log_file = tmp_path / "logs" / "agent.jsonl"
    recorder = RunRecorder(
        "todo_runner", goal="goal", workdir=tmp_path, state_files=(), log_file=log_file
    )
    recorder.start()
    add_iteration(recorder, 1, "claude", result("failed", "first-session", 0.25))
    recorder.save_retry("usage_limit", 3600)
    recorder.save_result(result("failed", "second-session", 0.5))
    recorder.save_retry("overloaded", 30)
    recorder.save_result(result("success", "third-session", 1.0))
    recorder.finish(0, "all_done")
    capsys.readouterr()

    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    assert "合計: 反復 1  コスト $1.7500  トークン 30（" in out
    assert "やり直し: 反復 01 で 2 回（利用上限 1・過負荷 1、費用 $0.7500）" in out
    sessions = [line for line in out.splitlines() if "agent-logs show claude:" in line]
    assert [s.rpartition(":")[2] for s in sessions] == [
        "first-session",
        "second-session",
        "third-session",
    ]

    args = ("show", recorder.run_id, "-i", "1", "--log-file", str(log_file))
    _, out, _ = run_cli(capsys, *args)
    assert "  1: failed (why)  利用上限  3600 秒待った  コスト $0.2500" in out
    assert "agent-logs show claude:first-session" in out
    _, out, _ = run_cli(capsys, *args, "--json")
    data = json.loads(out)
    assert [r["wait_seconds"] for r in data["retries"]] == [3600, 30]
    assert len(data["retry_transcripts"]) == 2


@pytest.mark.parametrize("minutes, waiting", [(90, True), (-1, False)])
def test_waiting_run_is_shown_until_the_planned_time(tmp_path, capsys, minutes, waiting):
    """強制終了で waiting が残っても、予定の時刻を過ぎれば待機中とは出さない。"""
    log_file = tmp_path / "logs" / "agent.jsonl"
    recorder = RunRecorder(
        "todo_runner", goal="goal", workdir=tmp_path, state_files=(), log_file=log_file
    )
    recorder.start()
    until = time.time() + minutes * 60
    recorder.start_waiting("usage_limit", until)
    capsys.readouterr()

    clock = f"{datetime.fromtimestamp(until):%m-%d %H:%M}"
    _, out, _ = run_cli(capsys, "list", "--log-file", str(log_file))
    assert (f"待機中（〜{clock}）" in out) is waiting
    assert ("実行中/中断" in out) is not waiting
    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--log-file", str(log_file))
    assert (f"待機中: 利用上限のため {clock} まで" in out) is waiting


# --- 質問（--ask） ---


@pytest.fixture
def ask_run(tmp_path, capsys):
    """反復 2 で動いている、質問を有効にした実行。"""
    log_file = tmp_path / "logs" / "agent.jsonl"
    recorder = RunRecorder(
        "todo_runner", goal="goal", workdir=tmp_path, state_files=(), log_file=log_file
    )
    recorder.start(ask=True)
    for number in (1, 2):
        recorder.begin_iteration(number)
    yield recorder, ("--log-file", str(log_file))
    recorder._lock.release()


def test_run_waiting_for_an_answer(ask_run, capsys):
    """質問待ちと出すのは、実行が生きている間だけ（強制終了で質問が残っても出し続けない）。"""
    recorder, where = ask_run
    assert "実行中/中断" in run_cli(capsys, "list", *where)[1]
    put(recorder.asks_dir)
    assert "質問待ち" in run_cli(capsys, "list", *where)[1]
    assert json.loads(run_cli(capsys, "list", *where, "--json")[1])[0]["open_questions"] == [1]
    _, out, _ = run_cli(capsys, "show", recorder.run_id, *where)
    assert "質問: 1 件（答えなし 1）\n質問待ち: 質問 1（" in out
    assert f"asks wait {recorder.run_id}" in out

    recorder._lock.release()  # 強制終了
    assert "実行中/中断" in run_cli(capsys, "list", *where)[1]
    assert "質問待ち" not in run_cli(capsys, "show", recorder.run_id, *where)[1]


def test_show_questions_and_answers(ask_run, capsys):
    recorder, where = ask_run
    answers = [
        Answer("answered", (2,), "濃いめ"),
        Answer("answered", (1,)),
        Answer("delegated"),
        Answer("timeout"),
    ]
    for number, answer in enumerate(answers, 1):
        put(recorder.asks_dir, iteration=1 if number == 1 else 2, context=f"背景 {number}")
        close_question(recorder.asks_dir, number, answer)
    recorder.finish(0, "all_done")

    _, out, _ = run_cli(capsys, "show", recorder.run_id, *where)
    assert "質問: 4 件（答え 2・任せる 1・時間切れ 1）\n" in out and "質問待ち" not in out
    _, out, _ = run_cli(capsys, "show", recorder.run_id, "--iteration", "1", *where)
    assert "質問と答え: 1 件（答え 1）\n  質問 1: どちらにしますか\n" in out
    assert "  背景 1\n" in out and "  答え: 青 / 濃いめ\n" in out and "背景 2" not in out

    data = json.loads(run_cli(capsys, "show", recorder.run_id, *where, "--json")[1])
    assert [a["answer"]["outcome"] for a in data["asks"]] == [a.outcome for a in answers]
    data = json.loads(run_cli(capsys, "show", recorder.run_id, "-i", "2", *where, "--json")[1])
    assert [a["number"] for a in data["asks"]] == [2, 3, 4]


def test_runs_without_ask_show_nothing_about_questions(tmp_path, capsys):
    run_id = "20261201T000000Z-todo_runner-aaaa"
    _, log_file = make_run(tmp_path, run_id)
    for extra in ([], ["--iteration", "1"]):
        _, out, _ = run_cli(capsys, "show", run_id, *extra, "--log-file", str(log_file))
        assert "質問" not in out


def test_run_waiting_for_an_approval(ask_run, capsys):
    recorder, where = ask_run
    put_approval(recorder.asks_dir)
    assert "承認待ち" in run_cli(capsys, "list", *where)[1]
    [row] = json.loads(run_cli(capsys, "list", *where, "--json")[1])
    assert (row["open_approvals"], row["open_questions"]) == ([1], [])
    assert "承認待ち: 承認 1（" in run_cli(capsys, "show", recorder.run_id, *where)[1]

    recorder.save_stop("awaiting_approval")
    close_question(recorder.asks_dir, 1, Answer("timeout"))
    recorder.finish(3, "awaiting_approval")
    _, out, _ = run_cli(capsys, "show", recorder.run_id, *where)
    assert "stop_reason: awaiting_approval" in out and "stop: awaiting_approval" in out
    _, out, _ = run_cli(capsys, "show", recorder.run_id, "-i", "2", *where)
    assert "期限までに承認が無かったため" in out
