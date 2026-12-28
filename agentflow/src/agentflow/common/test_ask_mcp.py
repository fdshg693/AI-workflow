"""質問の MCP サーバー（ask_mcp.py）のテスト。プロトコルと止まり方は、コアに渡すのと同じ引数の子プロセスで見る。"""

import json
import subprocess
import threading
import time

import pytest

from agentflow.common import ask, ask_mcp
from agentflow.common.ask import AskChannel, AskLimits, AskWatcher, RunLock, read_asks
from agentflow.common.test_ask import answer_next, put

ARGS = {"question": "色は", "options": [{"label": "赤"}, {"label": "青"}], "fallback": "赤にする"}


@pytest.fixture
def asks_dir(tmp_path):
    """実行が生きている置き場。"""
    lock = RunLock(tmp_path / "asks")
    yield tmp_path / "asks"
    lock.release()


def make_server(asks_dir, *, minutes=1.0, questions=5, run_deadline=None):
    channel = AskChannel(asks_dir, AskLimits(minutes, questions), run_deadline)
    return ask_mcp.server_from_args(list(AskWatcher(channel, "worker", 2).tool.args[3:]))


class Client:
    """子プロセスのサーバーと話す。"""

    def __init__(self, asks_dir, cwd, *, minutes=1.0):
        tool = AskWatcher(AskChannel(asks_dir, AskLimits(minutes)), "worker", 2).tool
        pipe = subprocess.PIPE
        self.process = subprocess.Popen(
            [tool.command, *tool.args], cwd=cwd, stdin=pipe, stdout=pipe, stderr=pipe
        )

    def send(self, method, id=None, **params):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        self.raw(json.dumps(message if id is None else {**message, "id": id}))

    def raw(self, line):
        self.process.stdin.write(line.encode() + b"\n")
        self.process.stdin.flush()

    def read(self):
        return json.loads(self.process.stdout.readline())

    def call(self, id, **arguments):
        self.send("tools/call", id, name="ask", arguments={**ARGS, **arguments})


@pytest.fixture
def client(asks_dir, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    # -P が無いと、これが標準ライブラリの代わりに読み込まれる
    (work / "json.py").write_text("raise SystemExit('作業フォルダの json.py')", encoding="utf-8")
    client = Client(asks_dir, work)
    yield client
    client.process.kill()
    client.process.wait()
    for pipe in (client.process.stdin, client.process.stdout, client.process.stderr):
        pipe.close()


def wait_for(condition, seconds=15):
    limit = time.time() + seconds
    while not (value := condition()):
        assert time.time() < limit, "待ち時間を超えました"
        time.sleep(0.02)
    return value


def test_protocol(client):
    client.send("server/discover", 0)  # Claude Code は initialize の前に送る
    assert client.read()["error"]["code"] == -32601
    client.send("initialize", 1, protocolVersion="2025-11-25", capabilities={})
    reply = client.read()
    assert reply["id"] == 1 and reply["result"]["protocolVersion"] == "2025-11-25"
    client.send("notifications/initialized")  # 通知には返事をしない
    client.raw("{broken")
    assert client.read()["error"]["code"] == -32700
    client.send("tools/list", 2)
    [tool] = client.read()["result"]["tools"]
    assert tool["name"] == "ask" and tool["inputSchema"]["required"] == ["question", "fallback"]
    client.send("tools/call", 3, name="other", arguments={})
    assert client.read()["error"]["code"] == -32602
    client.send("tools/call", 4, name="ask", arguments={"question": "色は"})
    result = client.read()["result"]
    assert result["isError"] and "fallback" in result["content"][0]["text"]


def test_parallel_calls_and_ping_while_waiting(client, asks_dir):
    client.call("a", question="1 つ目")
    wait_for(lambda: len(read_asks(asks_dir)) == 1)
    client.call("b", question="2 つ目")
    wait_for(lambda: len(read_asks(asks_dir)) == 2)
    client.send("ping", "p")
    assert client.read() == {"jsonrpc": "2.0", "id": "p", "result": {}}
    first, second = (e.question for e in read_asks(asks_dir))
    assert (first.iteration, first.component) == (2, "worker")
    ask.submit_answer(asks_dir, second, selected=[2], text="濃いめ")
    reply = client.read()
    assert reply["id"] == "b" and not reply["result"]["isError"]
    assert reply["result"]["content"][0]["text"] == "選択: 青\n答え: 濃いめ"
    ask.submit_answer(asks_dir, first, delegate=True)
    reply = client.read()
    assert reply["id"] == "a" and "赤にする" in reply["result"]["content"][0]["text"]


def test_exits_when_stdin_closes_while_waiting(client, asks_dir):
    client.call(1)
    wait_for(lambda: read_asks(asks_dir))
    client.process.stdin.close()
    assert client.process.wait(timeout=10) == 0


def test_cancel_notification_closes_the_question(client, asks_dir):
    client.call(1)
    wait_for(lambda: read_asks(asks_dir))
    client.send("notifications/cancelled", requestId=1)
    entry = wait_for(lambda: next((e for e in read_asks(asks_dir) if e.answer), None))
    assert entry.answer.outcome == "cancelled"
    client.send("ping", 2)
    assert client.read()["id"] == 2  # 取り消した要求には返事をしない


def test_run_gone_while_waiting(tmp_path):
    """ワークフローが強制終了すると、標準入力が閉じないままサーバーが残ることがある。"""
    lock = RunLock(tmp_path)
    server = make_server(tmp_path)
    replies = []
    thread = threading.Thread(target=lambda: replies.append(server.ask(ARGS)), daemon=True)
    thread.start()
    wait_for(lambda: read_asks(tmp_path))
    lock.release()
    thread.join(10)
    assert replies == [(ask_mcp.RUN_ENDED, False)]
    assert server.ask(ARGS) == (ask_mcp.RUN_ENDED, False)  # 新しい質問も置かない
    assert len(read_asks(tmp_path)) == 1


def test_question_placed_just_after_the_call_ended_is_cancelled(asks_dir, monkeypatch):
    """終わった印を確かめてから質問を置くまでの間に、呼び出しが終わった場合。"""
    server = make_server(asks_dir)
    add_question = ask.add_question

    def close_first(directory, build):
        ask.close_call(directory, server._call_id)
        return add_question(directory, build)

    monkeypatch.setattr(ask, "add_question", close_first)
    assert server.ask(ARGS) == (ask_mcp.RUN_ENDED, False)
    assert [e.answer.outcome for e in read_asks(asks_dir)] == ["cancelled"]


def test_timeout_returns_fallback(asks_dir):
    text, is_error = make_server(asks_dir, minutes=0.005).ask(ARGS)
    assert not is_error and "赤にする" in text
    assert read_asks(asks_dir)[0].answer.outcome == "timeout"


def test_wait_is_short_after_a_timeout_until_someone_answers(asks_dir, monkeypatch):
    monkeypatch.setattr(ask, "SHORT_WAIT_SECONDS", 0.2)
    ask.close_question(asks_dir, put(asks_dir).number, ask.Answer("timeout", answered_at=1))
    server = make_server(asks_dir, minutes=10)
    server.ask(ARGS)
    waited = read_asks(asks_dir)[-1].question
    assert waited.deadline - waited.asked_at == pytest.approx(0.2, abs=0.01)
    # 締め切りの前に答えが来たら、次からは元の長さに戻る
    monkeypatch.setattr(ask, "SHORT_WAIT_SECONDS", 60)
    answer_next(asks_dir, 2, selected=[1])
    server.ask(ARGS)
    server.ask(ARGS)
    lengths = [e.question.deadline - e.question.asked_at for e in read_asks(asks_dir)[-2:]]
    assert lengths == pytest.approx([60, 600], abs=0.01)


def test_question_limit_is_per_call(asks_dir):
    server = make_server(asks_dir, questions=1)
    answer_next(asks_dir, 2, selected=[1])
    assert server.ask(ARGS)[0] == "選択: 赤"
    text, is_error = server.ask(ARGS)
    assert "使い切りました" in text and not is_error
    assert make_server(asks_dir, questions=1).ask(ARGS)[0] == "選択: 赤"  # 次の呼び出し


def test_deadline_is_capped_by_the_run(asks_dir):
    end = time.time() + 0.3
    assert "赤にする" in make_server(asks_dir, minutes=10, run_deadline=end).ask(ARGS)[0]
    assert read_asks(asks_dir)[0].question.deadline == pytest.approx(end)
    assert "時間の上限" in make_server(asks_dir, run_deadline=end).ask(ARGS)[0]
    assert len(read_asks(asks_dir)) == 1


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"fallback": " "}, "fallback は必須"),
        ({"question": 1}, "question は文字列"),
        ({"options": [{"label": str(i)} for i in range(5)]}, "4 個まで"),
        ({"options": ["赤"]}, "配列"),
        ({"options": [{"description": "x"}]}, "label は必須"),
        ({"multi_select": "yes"}, "true / false"),
    ],
)
def test_invalid_arguments(asks_dir, change, message):
    text, is_error = make_server(asks_dir).ask({**ARGS, **change})
    assert is_error and message in text
    assert read_asks(asks_dir) == []
