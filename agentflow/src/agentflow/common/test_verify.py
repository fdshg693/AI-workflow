import shlex
import sys
import time

from agentflow.common.verify import (
    TAIL_CHARS,
    TAIL_LINES,
    failure_prompt,
    run_command,
    run_verify,
    tail_text,
    verify_guidance,
)


def py(code: str) -> str:
    """python -c のコマンド文字列（shlex で分けられる形）。"""
    return shlex.join([sys.executable, "-c", code])


def test_success_runs_in_workdir(tmp_path):
    (tmp_path / "marker.txt").write_text("here", encoding="utf-8")

    result = run_verify([py("print(open('marker.txt').read())")], tmp_path)

    assert result.ok
    assert result.commands[0].exit_code == 0
    assert result.tail == "here"
    assert result.trailer() == "pass (1)"
    assert failure_prompt(result) is None


def test_stops_at_first_failure(tmp_path):
    commands = [
        py("print('ok')"),
        py("import sys; print('boom', flush=True); sys.stderr.write('err\\n'); sys.exit(3)"),
        py("open('never.txt', 'w')"),
    ]

    result = run_verify(commands, tmp_path)

    assert not result.ok
    assert [c.exit_code for c in result.commands] == [0, 3]
    assert not (tmp_path / "never.txt").exists()
    assert result.tail == "boom\nerr"  # stderr もまとめて拾い、失敗したコマンドの出力を見る
    assert result.trailer() == "fail (2/2: 終了コード 3)"
    record = result.to_record()
    assert record["ok"] is False and record["tail"] == "boom\nerr"
    assert [c["exit_code"] for c in record["commands"]] == [0, 3]
    assert "$ " in result.log_text() and "# 終了コード 3" in result.log_text()

    prompt = failure_prompt(result)
    assert prompt is not None
    assert prompt.startswith("前回の検証結果（失敗）:")
    assert "終了コード 3" in prompt and "---\nboom\nerr\n---" in prompt


def test_timeout_kills_process_group(tmp_path):
    # 孫プロセスまで止めないと communicate が戻らない
    code = (
        "import subprocess, sys, time;"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']);"
        "print('started', flush=True); time.sleep(30)"
    )

    result = run_command(py(code), tmp_path, timeout=1)

    assert result.timed_out and result.exit_code is None and not result.ok
    assert result.duration_s < 10
    assert "started" in result.output
    assert result.status_text() == "タイムアウト"


def test_timeout_leaves_no_descendants(tmp_path):
    # 孫が生き残れば、3 秒後に marker を書く
    grandchild = "import time; time.sleep(3); open('survived.txt', 'w').close()"
    code = (
        "import subprocess, sys, time;"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}]);"
        "time.sleep(30)"
    )

    result = run_command(py(code), tmp_path, timeout=1)
    time.sleep(4)

    assert result.timed_out
    assert not (tmp_path / "survived.txt").exists()


def test_unstartable_command_is_failure(tmp_path):
    result = run_verify(["definitely-not-a-command-xyz", py("print(1)")], tmp_path)

    assert not result.ok
    assert len(result.commands) == 1
    assert result.commands[0].error is not None


def test_env_prefix_passes_variables(tmp_path):
    result = run_verify(["env FOO=bar " + py("import os; print(os.environ['FOO'])")], tmp_path)

    assert result.ok and result.tail == "bar"


def test_tail_text_limits_lines_and_chars():
    text = "\n".join(f"line{i}" for i in range(200)) + "\n"
    tail = tail_text(text)
    assert tail.splitlines()[0] == f"line{200 - TAIL_LINES}"
    assert tail.endswith("line199")

    long = "x" * (TAIL_CHARS * 2)
    assert len(tail_text(long)) == TAIL_CHARS


def test_verify_guidance_lists_commands():
    assert verify_guidance([]) == ""
    assert verify_guidance(()) == ""

    text = verify_guidance(["uv run pytest -q", "uv run ruff check {x}"])

    assert "## 検証（アプリが実行する）" in text
    assert "- `uv run pytest -q`\n- `uv run ruff check {x}`" in text
    assert "前回の検証結果（失敗）" in text  # failure_prompt の見出しと揃える
    assert "だけのタスクは作らない" in text
