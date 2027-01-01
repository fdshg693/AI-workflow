"""質問を待つ・答えるコマンド（asks.py）のテスト。質問の置き場を直接作って確かめる。"""

import io
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from agentflow.common.ask import Answer, close_question, read_answer, read_asks
from agentflow.common.run_record import RunRecorder
from agentflow.common.test_ask import make_question, put, put_approval
from agentflow_workflows import asks, cli


def run_cli(capsys, *argv):
    capsys.readouterr()
    code = asks.main([str(a) for a in argv])
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.fixture
def make_run(tmp_path):
    """動いている実行を作る（finish() するまでロックを持つ）。"""
    recorders = []

    def make(*, ask=True):
        recorder = RunRecorder(
            "todo_runner",
            goal="g",
            workdir=tmp_path,
            state_files=(),
            log_file=tmp_path / "my logs" / "agent.jsonl",
        )
        recorder.start(ask=ask)
        recorders.append(recorder)
        return recorder, (recorder.run_id, "--log-dir", tmp_path / "my logs")

    yield make
    for recorder in recorders:
        if recorder._lock is not None:
            recorder._lock.release()


def crash(recorder):
    """終わりの記録を残さずに消えた実行にする。"""
    recorder._lock.release()


# --- wait ---
def test_wait_prints_every_open_question_with_usable_commands(make_run, capsys):
    recorder, run = make_run()
    put(recorder.asks_dir, context="背景の説明")
    close_question(recorder.asks_dir, 1, Answer("answered", (1,)))
    put(recorder.asks_dir, context="## 背景\n二つ目")
    put(recorder.asks_dir, options=(), question="名前は")

    code, out, _ = run_cli(capsys, "wait", *run)

    assert code == 0
    assert out.startswith("状態: question（答えを待つ質問が 2 件")
    assert "背景の説明" not in out  # 答え済み
    assert "## 背景\n二つ目" in out and "質問 3: 名前は" in out
    commands = [line.strip() for line in out.splitlines() if " asks answer " in line]
    assert [c.split(" --")[-1] for c in commands] == [
        *("select 1", 'text "答え"', "delegate"),
        *('text "答え"', "delegate"),  # 選択肢の無い質問
    ]
    # 出たコマンドを、空白を含む --log-dir ごとそのまま使える
    program, *argv = shlex.split(commands[0])
    assert program == "agentflow-workflows"
    assert cli.main(argv) == 0
    assert read_answer(recorder.asks_dir, 2).selected == (1,)


def test_wait_json_has_the_question_and_the_command(make_run, capsys):
    recorder, run = make_run()
    put(recorder.asks_dir)
    code, out, _ = run_cli(capsys, "wait", *run, "--json")
    data = json.loads(out)
    assert (code, data["status"], data["run_id"]) == (0, "question", recorder.run_id)
    [question] = data["questions"]
    assert question["number"] == 1 and question["answer"] is None
    assert question["options"][0] == {"label": "赤", "description": "明るい"}
    assert f"asks answer {recorder.run_id} 1 --log-dir" in question["answer_command"]


def test_wait_returns_when_a_question_arrives(make_run, capsys):
    recorder, run = make_run()
    timer = threading.Timer(0.3, put, args=(recorder.asks_dir,))
    timer.start()
    code, out, _ = run_cli(capsys, "wait", *run, "--timeout-seconds", 20)
    timer.join()
    assert code == 0 and out.startswith("状態: question")


def test_wait_tells_how_the_run_ended(make_run, capsys):
    recorder, run = make_run()
    recorder.finish(1, "stagnant")
    code, out, _ = run_cli(capsys, "wait", *run)
    assert code == 0
    assert out.startswith("状態: finished（実行が終わった。exit_code=1 stop_reason=stagnant）")
    _, out, _ = run_cli(capsys, "wait", *run, "--json")
    assert json.loads(out)["status"] == "finished"


def test_wait_reports_a_run_that_vanished_even_with_open_questions(make_run, capsys):
    recorder, run = make_run()
    put(recorder.asks_dir)
    crash(recorder)
    code, out, _ = run_cli(capsys, "wait", *run)
    assert code == 0 and out.startswith("状態: lost")


def test_wait_times_out(make_run, capsys):
    _, run = make_run()
    code, out, _ = run_cli(capsys, "wait", *run, "--timeout-seconds", "0.1")
    assert code == 0 and out.startswith("状態: timeout（0.1 秒")


def test_usage_errors_return_one(make_run, capsys):
    recorder, run = make_run(ask=False)
    for sub in (["wait"], ["list"], ["reply"], ["answer"]):
        rest = ["1", "--delegate"] if sub == ["answer"] else []
        code, _, err = run_cli(capsys, *sub, run[0], *rest, *run[1:])
        assert code == 1 and "--ask を付けずに起動した実行" in err
    code, _, err = run_cli(capsys, "wait", "nope", *run[1:])
    assert code == 1 and "実行が見つかりません" in err


def test_interrupt_leaves_the_question_open(make_run, capsys, monkeypatch):
    recorder, run = make_run()

    def interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(asks, "time", SimpleNamespace(time=time.time, sleep=interrupt))
    code, _, err = run_cli(capsys, "wait", *run)
    assert code == 130 and "影響しません" in err


# --- answer ---
@pytest.mark.parametrize(
    "argv, expected",
    [
        (["--select", "2"], ("answered", (2,), "")),
        (["--select", "1", "2", "--text", "両方"], ("answered", (1, 2), "両方")),
        (["--text", "緑"], ("answered", (), "緑")),
        (["--delegate"], ("delegated", (), "")),
    ],
)
def test_answer(make_run, capsys, argv, expected):
    recorder, run = make_run()
    put(recorder.asks_dir, multi_select=True)
    code, out, _ = run_cli(capsys, "answer", run[0], 1, *argv, *run[1:])
    answer = read_answer(recorder.asks_dir, 1)
    assert code == 0 and out.startswith("質問 1 に答えた: ")
    assert (answer.outcome, answer.selected, answer.text) == expected


@pytest.mark.parametrize("source", ["file", "stdin"])
def test_answer_reads_long_text(make_run, capsys, monkeypatch, tmp_path, source):
    recorder, run = make_run()
    put(recorder.asks_dir)
    text = "1 行目 \"引用\" 'と' $HOME\n2 行目"
    path = tmp_path / "answer.md"
    path.write_text(text, encoding="utf-8", newline="\n")
    if source == "stdin":
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode())))
        path = "-"
    code, _, _ = run_cli(capsys, "answer", run[0], 1, "--text-file", path, *run[1:])
    assert code == 0
    assert read_answer(recorder.asks_dir, 1).text == text


@pytest.mark.parametrize(
    "argv, message",
    [
        (["1", "--select", "3"], "選択肢 3 はありません"),
        (["1", "--select", "1", "2"], "選べる選択肢は 1 つ"),
        (["1"], "答えが空です"),
        (["1", "--delegate", "--text", "x"], "一緒には使えません"),
        (["1", "--text-file", "nope.md"], "答えを読めません"),
        (["9", "--delegate"], "質問 9 はありません（ある番号: 1）"),
    ],
)
def test_answer_refuses_a_wrong_form(make_run, capsys, argv, message):
    recorder, run = make_run()
    put(recorder.asks_dir)
    code, _, err = run_cli(capsys, "answer", run[0], *argv, *run[1:])
    assert code == 1 and message in err
    assert read_answer(recorder.asks_dir, 1) is None


@pytest.mark.parametrize(
    "first, message",
    [
        (Answer("answered", (2,)), "すでに答えがあります: 青"),
        (Answer("timeout"), "時間切れで締め切り済み"),
        (Answer("cancelled"), "取り消し済み"),
    ],
)
def test_answer_to_a_closed_question_tells_why(make_run, capsys, first, message):
    recorder, run = make_run()
    put(recorder.asks_dir)
    close_question(recorder.asks_dir, 1, first)
    code, _, err = run_cli(capsys, "answer", run[0], 1, "--select", 1, *run[1:])
    assert code == 1 and message in err
    assert read_answer(recorder.asks_dir, 1) == first


def test_answer_to_a_vanished_run_is_refused(make_run, capsys):
    recorder, run = make_run()
    put(recorder.asks_dir)
    crash(recorder)
    code, _, err = run_cli(capsys, "answer", run[0], 1, "--delegate", *run[1:])
    assert code == 1 and "もう動いていない" in err


# --- list ---
def test_list(make_run, capsys):
    recorder, run = make_run()
    assert "質問はまだありません" in run_cli(capsys, "list", *run)[1]
    put(recorder.asks_dir)
    close_question(recorder.asks_dir, 1, Answer("answered", (2,), "濃いめ"))
    put(recorder.asks_dir)
    _, out, _ = run_cli(capsys, "list", *run)
    assert "1. [答え] どちらにしますか（反復 1・worker）\n   → 青 / 濃いめ\n" in out
    assert "2. [答え待ち]" in out
    _, out, _ = run_cli(capsys, "list", *run, "--json")
    assert [row["answer"] and row["answer"]["selected"] for row in json.loads(out)] == [[2], None]
    crash(recorder)
    assert "2. [答えなし]" in run_cli(capsys, "list", *run)[1]


# --- reply ---
@pytest.mark.parametrize(
    "line, options, expected",
    [
        ("2\n", True, {"selected": [2]}),
        ("1, 2", True, {"selected": [1, 2]}),
        ("2 番目がよい", True, {"text": "2 番目がよい"}),
        ("8080", False, {"text": "8080"}),
        (" /d ", True, {"delegate": True}),
        ("  \n", True, None),
    ],
)
def test_parse_reply(line, options, expected):
    question = make_question() if options else make_question(options=())
    assert asks.parse_reply(question, line) == expected


def test_reply_answers_each_question_until_the_run_ends(make_run):
    """本物の標準入力で動かす（読みかけのスレッドがあっても、実行が終われば正常に終わる）。"""
    recorder, run = make_run()
    process = subprocess.Popen(
        [sys.executable, "-m", "agentflow_workflows.asks", "reply", *map(str, run)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    seen = []
    reader = threading.Thread(target=lambda: seen.extend(iter(lambda: process.stdout.read(1), "")))
    reader.start()

    def wait_for(pattern):
        limit = time.time() + 20
        while not re.search(pattern, "".join(seen)):
            assert time.time() < limit, "".join(seen)
            time.sleep(0.02)

    def send(line):
        process.stdin.write(line + "\n")
        process.stdin.flush()

    try:
        wait_for("質問を待っています")
        put(recorder.asks_dir)
        wait_for(r"質問 1: [\s\S]*番号か文章を入力")
        send("9")
        wait_for("選択肢 9 はありません")
        send("2")
        wait_for("質問 1 に答えた: 青")
        put(recorder.asks_dir, options=())
        wait_for(r"質問 2: [\s\S]*\n文章を入力")
        close_question(recorder.asks_dir, 2, Answer("timeout"))  # 入力を待つ間に締め切られる
        wait_for(r"質問 2 は締め切られた（時間切れ）")
        recorder.finish(0, "all_done")
        assert process.wait(20) == 0
    finally:
        process.kill()
        reader.join()
        errors = process.stderr.read()
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()
    assert "実行が終わった（finished、stop_reason=all_done）" in "".join(seen)
    assert errors == ""
    assert read_asks(recorder.asks_dir)[0].answer.selected == (2,)


# --- 承認の依頼 ---
def test_wait_shows_an_approval_with_usable_commands(make_run, capsys):
    recorder, run = make_run()
    put_approval(recorder.asks_dir)
    _, out, _ = run_cli(capsys, "wait", *run)
    assert out.startswith("状態: question") and "承認 1: このプランで進めてよいですか" in out
    commands = [line.strip() for line in out.splitlines() if " asks answer " in line]
    assert [c.split(" --select ")[1] for c in commands] == ["1", '2 --text "直す内容"', "3"]
    _, out, _ = run_cli(capsys, "wait", *run, "--json")
    assert json.loads(out)["questions"][0]["kind"] == "approval"

    assert cli.main(shlex.split(commands[1])[1:]) == 0
    assert "承認 1 に答えた: 直す / 直す内容" in capsys.readouterr().out
    _, out, _ = run_cli(capsys, "list", *run)
    assert "1. [直す] 承認の依頼: このプラン" in out


def test_approval_cannot_be_delegated(make_run, capsys):
    recorder, run = make_run()
    put_approval(recorder.asks_dir)
    code, _, err = run_cli(capsys, "answer", run[0], 1, "--delegate", *run[1:])
    assert code == 1 and "選択肢の番号で" in err
    assert read_answer(recorder.asks_dir, 1) is None


def test_wait_tells_that_the_run_ended_without_an_approval(make_run, capsys):
    recorder, run = make_run()
    recorder.finish(3, "awaiting_approval")
    _, out, _ = run_cli(capsys, "wait", *run)
    assert "exit_code=3 stop_reason=awaiting_approval" in out and "同じ承認から始まる" in out


@pytest.mark.parametrize(
    "line, expected",
    [
        ("1", {"selected": [1], "text": ""}),
        ("2 名前を変える", {"selected": [2], "text": "名前を変える"}),
        ("2. 3 件にする", {"selected": [2], "text": "3 件にする"}),
        ("よさそう", {"selected": [], "text": "よさそう"}),
        ("/d", {"delegate": True}),
    ],
)
def test_parse_reply_to_an_approval(tmp_path, line, expected):
    assert asks.parse_reply(put_approval(tmp_path), line) == expected
