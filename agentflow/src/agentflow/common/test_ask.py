"""質問の置き場（ask.py）の単体テスト。サーバーは test_ask_mcp.py、反復への組み込みは test_loop.py。"""

import json
import subprocess
import sys
import threading
import time

import pytest

from agentflow.common.ask import (
    Answer,
    ApprovalAnswer,
    ApprovalRequest,
    AskClosed,
    AskEntry,
    AskLimits,
    Option,
    Question,
    RunLock,
    add_question,
    approval_answer,
    approval_question,
    ask_guidance,
    close_call,
    close_question,
    describe_answer,
    format_question,
    history_prompt,
    is_running,
    read_answer,
    read_asks,
    submit_answer,
)


def make_question(number=1, **kw):
    base = dict(
        number=number,
        call_id="call",
        iteration=1,
        component="worker",
        question="どちらにしますか",
        context="",
        options=(Option("赤", "明るい"), Option("青")),
        multi_select=False,
        fallback="赤で進める",
        asked_at=time.time(),
        deadline=time.time() + 60,
    )
    return Question(**{**base, **kw})


def put(asks_dir, **kw):
    asks_dir.mkdir(parents=True, exist_ok=True)
    return add_question(asks_dir, lambda number: make_question(number, **kw))


def answer_next(asks_dir, count=1, **kw):
    """答えの無い質問が来たら答えるスレッドを始める（答える人の代わり）。kw は submit_answer に渡す。"""

    def work():
        left, limit = count, time.time() + 20
        while left and time.time() < limit:
            for entry in read_asks(asks_dir):
                if entry.answer is None:
                    submit_answer(asks_dir, entry.question, **kw)
                    left -= 1
            time.sleep(0.02)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def test_round_trip_and_numbers(tmp_path):
    first = put(tmp_path, context="## 背景\n本文")
    second = put(tmp_path)
    assert (first.number, second.number) == (1, 2)
    answer = submit_answer(tmp_path, second, selected=[2], text=" 濃いめ ")
    assert (answer.outcome, answer.selected, answer.text) == ("answered", (2,), "濃いめ")
    assert read_asks(tmp_path) == [AskEntry(first, None), AskEntry(second, answer)]
    assert not list(tmp_path.glob(".*"))  # 一時ファイルを残さない


def test_concurrent_questions_get_different_numbers(tmp_path):
    threads = [threading.Thread(target=put, args=(tmp_path,)) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [e.question.number for e in read_asks(tmp_path)] == list(range(1, 13))


def test_first_answer_wins(tmp_path):
    question = put(tmp_path)
    submit_answer(tmp_path, question, selected=[1])
    assert not close_question(tmp_path, 1, Answer("timeout"))
    assert read_answer(tmp_path, 1).outcome == "answered"
    with pytest.raises(AskClosed, match="すでに答えがあります"):
        submit_answer(tmp_path, question, selected=[2])


def test_late_answer_is_refused(tmp_path):
    question = put(tmp_path)
    close_question(tmp_path, 1, Answer("timeout"))
    with pytest.raises(AskClosed, match="締め切り"):
        submit_answer(tmp_path, question, text="遅い")
    assert read_answer(tmp_path, 1).outcome == "timeout"


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({}, "空"),
        ({"text": "  "}, "空"),
        ({"selected": [3]}, "選択肢 3"),
        ({"selected": [0]}, "選択肢 0"),
        ({"selected": [1, 2]}, "1 つ"),
        ({"delegate": True, "text": "x"}, "一緒には"),
    ],
)
def test_invalid_answers(tmp_path, kw, message):
    question = put(tmp_path)
    with pytest.raises(ValueError, match=message):
        submit_answer(tmp_path, question, **kw)
    assert read_answer(tmp_path, 1) is None


def test_multi_select_and_delegate(tmp_path):
    many = put(tmp_path, multi_select=True)
    assert describe_answer(many, submit_answer(tmp_path, many, selected=[2, 1, 2])) == "青 / 赤"
    left = put(tmp_path)
    assert "赤で進める" in describe_answer(left, submit_answer(tmp_path, left, delegate=True))


def test_close_call_cancels_only_its_own_open_questions(tmp_path):
    answered, mine, other = put(tmp_path), put(tmp_path), put(tmp_path, call_id="other")
    submit_answer(tmp_path, answered, selected=[1])
    close_call(tmp_path, "call")
    outcomes = [e.answer and e.answer.outcome for e in read_asks(tmp_path)]
    assert outcomes == ["answered", "cancelled", None]
    with pytest.raises(AskClosed, match="取り消し"):
        submit_answer(tmp_path, mine, selected=[1])
    assert other.number == 3


def test_broken_files_are_ignored(tmp_path):
    put(tmp_path)
    (tmp_path / "002.question.json").write_text("{", encoding="utf-8")
    (tmp_path / "x.question.json").write_text(json.dumps({"number": 9}), encoding="utf-8")
    assert [e.question.number for e in read_asks(tmp_path)] == [1]
    assert put(tmp_path).number == 3


def test_run_lock(tmp_path):
    assert not is_running(tmp_path)
    lock = RunLock(tmp_path / "asks")
    assert is_running(tmp_path / "asks") and is_running(tmp_path / "asks")
    with pytest.raises(RuntimeError, match="ほかのプロセス"):
        RunLock(tmp_path / "asks")
    lock.release()
    assert not is_running(tmp_path / "asks")


def test_run_lock_is_released_when_the_process_is_killed(tmp_path):
    code = (
        "import sys, time; from pathlib import Path; from agentflow.common.ask import RunLock\n"
        "lock = RunLock(Path(sys.argv[1])); print('ready', flush=True); time.sleep(60)"
    )
    process = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE)
    try:
        assert process.stdout.readline().strip() == b"ready"
        assert is_running(tmp_path)
    finally:
        process.kill()
        process.communicate()
    assert not is_running(tmp_path)


def test_texts():
    question = make_question(context="背景の説明", multi_select=True)
    text = format_question(question)
    for part in ("質問 1: どちら", "背景の説明", "1. 赤 — 明るい", "2. 青", "複数", "赤で進める"):
        assert part in text
    entries = [
        AskEntry(question, Answer("answered", (2,), "濃いめ")),
        AskEntry(make_question(2, question="形は"), Answer("timeout")),
        AskEntry(make_question(3, question="取り消した質問"), Answer("cancelled")),
        AskEntry(make_question(4, question="待っている質問"), None),
    ]
    history = history_prompt(entries)
    assert "青 / 濃いめ" in history and "時間切れ" in history
    assert "取り消した質問" not in history and "待っている質問" not in history
    assert history_prompt(entries[2:]) is None
    assert "3 回まで" in ask_guidance(AskLimits(max_questions=3))


# --- 承認の依頼 ---
def put_approval(asks_dir, **kw):
    asks_dir.mkdir(parents=True, exist_ok=True)
    request = ApprovalRequest("このプランで進めてよいですか", "決定事項: A", lambda _: None)
    times = {"asked_at": time.time(), "deadline": time.time() + 60, **kw}
    return add_question(
        asks_dir,
        lambda number: approval_question(
            request, number, iteration=1, component="plan_runner", **times
        ),
    )


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"selected": [1]}, ApprovalAnswer("approve")),
        ({"selected": [2], "text": "範囲を狭める"}, ApprovalAnswer("revise", "範囲を狭める")),
        ({"selected": [3]}, ApprovalAnswer("stop")),
        ({"selected": [3], "text": "不要になった"}, ApprovalAnswer("stop", "不要になった")),
    ],
)
def test_approval_answers(tmp_path, kw, expected):
    question = put_approval(tmp_path)
    submit_answer(tmp_path, question, **kw)
    [entry] = read_asks(tmp_path)
    assert entry.question == question and approval_answer(entry.answer) == expected


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"delegate": True}, "任せる"),
        ({"text": "よさそう"}, "番号で"),
        ({}, "番号で"),
        ({"selected": [1], "text": "ただし名前は変える"}, "添えられません"),
        ({"selected": [2]}, "直す内容"),
        ({"selected": [1, 3]}, "1 つ"),
        ({"selected": [4]}, "選択肢 4"),
    ],
)
def test_approval_refuses_ambiguous_answers(tmp_path, kw, message):
    question = put_approval(tmp_path)
    with pytest.raises(ValueError, match=message):
        submit_answer(tmp_path, question, **kw)
    assert read_answer(tmp_path, 1) is None


@pytest.mark.parametrize(
    "answer",
    [
        Answer("timeout"),
        Answer("cancelled"),
        Answer("delegated"),
        Answer("answered", (), "はい"),
        Answer("answered", (1, 2)),
        Answer("answered", (0,)),
    ],
)
def test_only_a_chosen_option_counts_as_an_approval(answer):
    assert approval_answer(answer) is None


def test_approval_texts(tmp_path):
    question = put_approval(tmp_path)
    text = format_question(question)
    assert text.startswith("承認 1: このプラン") and "決定事項: A" in text and "先に進まず" in text
    assert "進め方" not in text
    close_question(tmp_path, 1, Answer("timeout"))
    with pytest.raises(AskClosed, match="承認 1 は時間切れ"):
        submit_answer(tmp_path, question, selected=[1])
    assert history_prompt([AskEntry(question, Answer("answered", (1,)))]) is None


def test_records_without_a_kind_are_questions(tmp_path):
    put(tmp_path)
    path = tmp_path / "001.question.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["kind"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert read_asks(tmp_path)[0].question.kind == "question"
