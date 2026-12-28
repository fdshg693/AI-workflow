"""起動者に質問するツールを配る、stdio の MCP サーバー（`python -P -m agentflow.common.ask_mcp`）。

コアが SDK の設定に入れ、エージェントの CLI が子プロセスとして起動する。起動方法は ask.AskWatcher が作る。
要るのは初期化・ツールの一覧・呼び出しだけなので、標準ライブラリだけで書く。

止まり方: 標準入力が閉じたら終わる。ワークフローが強制終了すると標準入力は閉じないことがあるので、待っている間は
実行のロックも確かめる。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from typing import IO, Any

from agentflow.common import ask
from agentflow.common.ask import Answer, Option, Question

# 答えと期限を確かめる間隔。期限は実時間で比べる（長い sleep や monotonic は、PC がスリープした分だけ遅れる）。
POLL_SECONDS = 0.25
MAX_OPTIONS = 4
DEFAULT_PROTOCOL = "2025-06-18"  # 相手が版を送ってこないときだけ使う

RUN_ENDED = "この実行はもう終わっています。これ以上何もせずに終わってください。"
NOT_ASKED = "質問は送っていません。自分で判断して進めてください"

TOOL = {
    "name": ask.TOOL_NAME,
    "description": (
        "起動した人に質問し、答えを待つ。目標やファイルから分からず、答えによって成果物が変わるときだけ使う。"
        "答えが無ければ、fallback に書いた進め方で進めるよう返る。"
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "聞きたいこと（1 文）"},
            "context": {
                "type": "string",
                "description": "判断に要る背景（Markdown）。相手は作業の途中を見ていない",
            },
            "options": {
                "type": "array",
                "maxItems": MAX_OPTIONS,
                "description": "選択肢（0〜4 個）。相手は選択肢に無い答えも書ける",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "短い名前"},
                        "description": {"type": "string", "description": "選ぶとどうなるか"},
                    },
                    "required": ["label"],
                },
            },
            "multi_select": {"type": "boolean", "description": "複数選べるか（既定は false）"},
            "fallback": {
                "type": "string",
                "description": "答えが無いときの進め方。急いで答えるべきかの判断にも使われる",
            },
        },
        "required": ["question", "fallback"],
    },
}


def parse_arguments(raw: Any) -> dict[str, Any]:
    """ツールの引数を検証し、Question の項目にする。誤りは ValueError。"""
    if not isinstance(raw, dict):
        raise ValueError("引数はオブジェクトで渡してください")

    def text(source: dict, key: str, *, required: bool = False) -> str:
        value = source.get(key)
        value = "" if value is None else value
        if not isinstance(value, str):
            raise ValueError(f"{key} は文字列で渡してください")
        if required and not value.strip():
            raise ValueError(f"{key} は必須です")
        return value.strip()

    options = raw.get("options") or []
    if not isinstance(options, list) or not all(isinstance(o, dict) for o in options):
        raise ValueError("options は {label, description} の配列で渡してください")
    if len(options) > MAX_OPTIONS:
        raise ValueError(f"options は {MAX_OPTIONS} 個までです")
    multi_select = raw.get("multi_select") or False
    if not isinstance(multi_select, bool):
        raise ValueError("multi_select は true / false で渡してください")
    return {
        "question": text(raw, "question", required=True),
        "context": text(raw, "context"),
        "options": tuple(
            Option(text(o, "label", required=True), text(o, "description")) for o in options
        ),
        "multi_select": multi_select,
        "fallback": text(raw, "fallback", required=True),
    }


class AskServer:
    """エージェントの 1 回の呼び出しのための、質問の受け付け。"""

    def __init__(
        self,
        asks_dir: Path,
        call_id: str,
        *,
        component: str,
        iteration: int | None,
        timeout_seconds: float,
        max_questions: int,
        run_deadline: float | None,
    ):
        self._dir = asks_dir
        self._call_id = call_id
        self._component = component
        self._iteration = iteration
        self._timeout = timeout_seconds
        self._max_questions = max_questions
        self._run_deadline = run_deadline
        self._adding = threading.Lock()  # 並行した呼び出しが、質問の数の上限を超えないようにする

    def ask(self, raw: Any, cancelled: threading.Event | None = None) -> tuple[str, bool]:
        """質問を置いて答えを待つ。(エージェントに返す文, 引数の誤りか) を返す。"""
        try:
            fields = parse_arguments(raw)
        except ValueError as exc:
            return f"質問の形が違います: {exc}", True
        if not self._alive():
            return RUN_ENDED, False
        with self._adding:
            entries = ask.read_asks(self._dir)
            if sum(e.question.call_id == self._call_id for e in entries) >= self._max_questions:
                return (
                    f"質問できる回数（{self._max_questions} 回）を使い切りました。{NOT_ASKED}。",
                    False,
                )
            now = time.time()
            deadline = now + self._wait_seconds(entries)
            if self._run_deadline is not None:
                deadline = min(deadline, self._run_deadline)
            if deadline <= now:
                return f"実行全体の時間の上限に達しています。{NOT_ASKED}。", False
            question = ask.add_question(
                self._dir,
                lambda number: Question(
                    number=number,
                    call_id=self._call_id,
                    iteration=self._iteration,
                    component=self._component,
                    asked_at=now,
                    deadline=deadline,
                    **fields,
                ),
            )
        answer = self._wait(question, cancelled or threading.Event())
        # 実行が終わった後に置かれた答えで、残った CLI が作業を続けないようにする
        if answer.outcome == "cancelled" or not self._alive():
            return RUN_ENDED, False
        return reply_text(question, answer), False

    def _alive(self) -> bool:
        return ask.is_running(self._dir) and not ask.is_call_closed(self._dir, self._call_id)

    def _wait_seconds(self, entries: list[ask.AskEntry]) -> float:
        """直前に終わった質問が時間切れなら、答える人がいないとみて短くする。"""
        closed = [e.answer for e in entries if e.answer and e.answer.outcome != "cancelled"]
        last = max(closed, key=lambda a: a.answered_at, default=None)
        if last is not None and last.outcome == "timeout":
            return min(self._timeout, ask.SHORT_WAIT_SECONDS)
        return self._timeout

    def _wait(self, question: Question, cancelled: threading.Event) -> Answer:
        """答えが置かれるまで待つ。期限が来たら時間切れを、実行や呼び出しが終わっていたら取り消しを置く。"""
        while True:
            answer = ask.read_answer(self._dir, question.number)
            if answer is not None:
                return answer
            if cancelled.is_set() or not self._alive():
                outcome = "cancelled"
            elif time.time() >= question.deadline:
                outcome = "timeout"
            else:
                cancelled.wait(POLL_SECONDS)
                continue
            closing = Answer(outcome, answered_at=time.time())
            if ask.close_question(self._dir, question.number, closing):
                return closing


def reply_text(question: Question, answer: Answer) -> str:
    """エージェントに返す文。時間切れと「任せる」も、エラーにせず進め方を伝える。"""
    if answer.outcome == "timeout":
        return f"時間内に答えがありませんでした。次の進め方で続けてください: {question.fallback}"
    if answer.outcome == "delegated":
        return f"判断を任されました。次の進め方で続けてください: {question.fallback}"
    lines = [f"選択: {ask.option_text(question.options[n - 1])}" for n in answer.selected]
    if answer.text:
        lines.append(f"答え: {answer.text}")
    return "\n".join(lines)


class StdioServer:
    """1 行 1 メッセージの JSON-RPC。呼び出しごとにスレッドを立て、待っている間もほかの要求に答える。"""

    def __init__(self, server: AskServer, stdin: IO[bytes], stdout: IO[bytes]):
        self._server = server
        self._stdin = stdin
        self._stdout = stdout
        self._writing = threading.Lock()
        self._calls: dict[Any, threading.Event] = {}  # 要求の id → 取り消されたか

    def serve(self) -> None:
        """標準入力が閉じるまで続ける。"""
        for line in self._stdin:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                self._error(None, -32700, "Parse error")
                continue
            if not isinstance(message, dict):
                self._error(None, -32600, "Invalid Request")
                continue
            self._handle(message)

    def _handle(self, message: dict[str, Any]) -> None:
        method, request_id = message.get("method"), message.get("id")
        params = message.get("params")
        params = params if isinstance(params, dict) else {}
        if method is None:  # こちらからは要求を送らないので、応答は来ない
            return
        if request_id is None:
            if method == "notifications/cancelled":
                call = self._calls.get(params.get("requestId"))
                if call is not None:
                    call.set()
            return
        if method == "initialize":
            self._result(
                request_id,
                {
                    "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": ask.SERVER_NAME, "version": "1"},
                },
            )
        elif method == "ping":
            self._result(request_id, {})
        elif method == "tools/list":
            self._result(request_id, {"tools": [TOOL]})
        elif method == "tools/call":
            if params.get("name") != ask.TOOL_NAME:
                self._error(request_id, -32602, f"Unknown tool: {params.get('name')}")
                return
            self._calls[request_id] = cancelled = threading.Event()
            threading.Thread(
                target=self._call,
                args=(request_id, params.get("arguments"), cancelled),
                daemon=True,  # 標準入力が閉じたら、待っている途中でも終わる
            ).start()
        else:
            self._error(request_id, -32601, f"Method not found: {method}")

    def _call(self, request_id: Any, arguments: Any, cancelled: threading.Event) -> None:
        try:
            text, is_error = self._server.ask(arguments, cancelled)
        except Exception as exc:  # 返事をしないと、エージェントが上限まで待ち続ける
            text, is_error = f"質問ツールの内部エラー: {type(exc).__name__}: {exc}", True
        self._calls.pop(request_id, None)
        if not cancelled.is_set():
            content = [{"type": "text", "text": text}]
            self._result(request_id, {"content": content, "isError": is_error})

    def _result(self, request_id: Any, result: dict[str, Any]) -> None:
        self._send({"id": request_id, "result": result})

    def _error(self, request_id: Any, code: int, message: str) -> None:
        self._send({"id": request_id, "error": {"code": code, "message": message}})

    def _send(self, message: dict[str, Any]) -> None:
        data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode() + b"\n"
        with self._writing:
            self._stdout.write(data)
            self._stdout.flush()


def server_from_args(argv: list[str]) -> AskServer:
    parser = argparse.ArgumentParser(prog="python -m agentflow.common.ask_mcp")
    parser.add_argument("--asks-dir", type=Path, required=True)
    parser.add_argument("--call-id", required=True)
    parser.add_argument("--component", required=True)
    parser.add_argument("--iteration", type=int)
    parser.add_argument("--timeout-seconds", type=float, required=True)
    parser.add_argument("--max-questions", type=int, required=True)
    parser.add_argument("--run-deadline", type=float)
    args = vars(parser.parse_args(argv))
    return AskServer(args.pop("asks_dir"), args.pop("call_id"), **args)


def main() -> None:
    server = server_from_args(sys.argv[1:])
    StdioServer(server, sys.stdin.buffer, sys.stdout.buffer).serve()


if __name__ == "__main__":
    main()
