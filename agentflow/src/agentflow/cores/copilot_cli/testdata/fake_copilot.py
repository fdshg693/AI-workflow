"""copilot_cli コアのテスト用の偽 `copilot`。API は呼ばない。

FAKE_COPILOT_SCENARIO の台本どおりに stdout へ JSONL を出し、本物と同じく
`$COPILOT_HOME/session-state/<session-id>/events.jsonl` に `session.usage_record` を書く。
受け取った引数・cwd・環境変数・pid を FAKE_COPILOT_RECORD（JSON）に書く。

台本の JSONL は CLI 1.0.119 の実機の出力（read_only.jsonl / read_only.session.jsonl。
パスは /work に置き換え、ほかのイベントの中身を削ったもの）。
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
argv = sys.argv[1:]
scenario = os.environ.get("FAKE_COPILOT_SCENARIO", "read_only")
record_path = Path(os.environ["FAKE_COPILOT_RECORD"])
session_id = argv[argv.index("--session-id") + 1]
session_file = Path(os.environ["COPILOT_HOME"]) / "session-state" / session_id / "events.jsonl"
session_file.parent.mkdir(parents=True, exist_ok=True)

record = {
    "argv": argv,
    "cwd": os.getcwd(),
    "stdin": sys.stdin.read() if not sys.stdin.isatty() else None,
    "env": {k: v for k, v in os.environ.items() if k.startswith(("COPILOT_", "FAKE_SECRET"))},
    "pid": os.getpid(),
}


def out(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def session(event: dict) -> None:
    with session_file.open("a", encoding="utf-8") as file:
        file.write(json.dumps(event) + "\n")


def interrupted(signum, frame) -> None:  # Step 1 の SIGTERM の結果と同じ形
    out({"type": "abort", "data": {"reason": "user_initiated"}})
    out({"type": "result", "sessionId": session_id, "exitCode": 143, "usage": {}})
    sys.exit(143)


def usage_record(input_tokens: int, output_tokens: int) -> dict:
    usage = {"model": "fake-model", "inputTokens": input_tokens, "outputTokens": output_tokens}
    return {"type": "session.usage_record", "data": {"usage": usage}}


def start() -> None:
    out(
        {
            "type": "session.start",
            "data": {"sessionId": session_id, "copilotVersion": "1.0.119", "alreadyInUse": False},
        }
    )


def replay() -> None:
    """実機の出力を流す。assistant.message の前に、対応する usage_record をセッションの記録に書く。"""
    usage = [
        json.loads(line)
        for line in (HERE / "read_only.session.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    for line in (HERE / "read_only.jsonl").read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["type"] == "session.start":
            event["data"]["sessionId"] = session_id
        elif event["type"] == "result":
            event["sessionId"] = session_id
        elif event["type"] == "assistant.message":
            session(usage.pop(0))
        out(event)


signal.signal(signal.SIGTERM, interrupted)
if scenario in ("hang", "stubborn"):
    # 孫プロセス（シェル・MCP に当たる）。プロセスグループごと止まることを確かめる
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    record["grandchild"] = child.pid
record_path.write_text(json.dumps(record), encoding="utf-8")

if scenario == "read_only":
    replay()
elif scenario == "noise":
    print("warning: not json", flush=True)
    sys.stderr.write("x" * (1024 * 1024) + "\nlast stderr line\n")  # 読まないとパイプが詰まる量
    sys.stderr.flush()
    replay()
elif scenario == "auth_error":
    sys.stderr.write("Error: No authentication information found.\n")
    sys.exit(1)
elif scenario == "exit_error":
    start()
    out({"type": "result", "sessionId": session_id, "exitCode": 1, "usage": {}})
    sys.exit(1)
elif scenario == "loop":
    start()
    turn = 0
    while True:
        out({"type": "assistant.turn_start", "data": {"turnId": str(turn)}})
        session(usage_record(1000, 10))
        out(
            {
                "type": "assistant.message",
                "data": {"model": "fake-model", "content": f"turn {turn}", "outputTokens": 10},
            }
        )
        out({"type": "assistant.turn_end", "data": {"turnId": str(turn)}})
        turn += 1
        time.sleep(0.02)
elif scenario in ("hang", "stubborn"):
    if scenario == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    start()
    while True:
        time.sleep(1)
else:
    raise SystemExit(f"unknown scenario: {scenario}")
