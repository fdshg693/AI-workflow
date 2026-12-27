"""実行中のエージェントからの質問（`--ask`）と承認の依頼を待つ・見る・答える CLI。使い方は docs/asks.md。

    agentflow-workflows asks wait <run_id> [--timeout-seconds N]   質問が来るか、実行が終わるまで待つ
    agentflow-workflows asks answer <run_id> <番号> --select N | --text T | --text-file F | --delegate
    agentflow-workflows asks list <run_id>                         質問と答えの一覧
    agentflow-workflows asks reply <run_id>                        人間向け。質問が来るたびに入力を受ける

質問と答えはコアの置き場（agentflow の common/ask.py）のファイルで受け渡すので、実行とは別の端末から使える。
"""

from __future__ import annotations

import argparse
import json
import queue
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agentflow.common.ask import (
    APPROVAL_OPTIONS,
    ASKS_DIR,
    AskClosed,
    AskEntry,
    Question,
    describe_answer,
    format_question,
    is_running,
    read_asks,
    submit_answer,
)
from agentflow.common.paths import log_file_in, resolve_log_dir
from agentflow.common.run_record import RunNotFound, read_meta, resolve_run_dir
from agentflow_workflows.command import PROG, positive_number, shown_command

# 置き場と実行のロックを見る間隔
POLL_SECONDS = 0.5
# 使い方の誤り（run_id が無い・締め切った質問など）。wait の 4 つの結果は、どれも 0 で返す
USAGE_ERROR = 1
INTERRUPTED = 130

OUTCOME_LABELS = {
    "answered": "答え",
    "delegated": "任せる",
    "timeout": "時間切れ",
    "cancelled": "取り消し",
}
DELEGATE_INPUT = "/d"


class AskError(RuntimeError):
    """使い方の誤り。文をそのまま表示して終わる。"""


# --- runs.py と共有する読み方 ---
def pending_asks(run_dir: Path) -> list[AskEntry]:
    """答えを待っている質問。強制終了した実行に残った質問は、待っているとみなさない。"""
    asks_dir = run_dir / ASKS_DIR
    if not is_running(asks_dir):
        return []
    return [entry for entry in read_asks(asks_dir) if entry.answer is None]


def ask_data(entry: AskEntry) -> dict[str, Any]:
    """--json の 1 件。質問の項目に、答え（無ければ null）を足す。"""
    return {
        **asdict(entry.question),
        "answer": asdict(entry.answer) if entry.answer is not None else None,
    }


def outcome_label(entry: AskEntry) -> str:
    """終わり方の短い名前。承認の答えは、選んだもの（承認・直す・やめる）。"""
    if entry.question.kind == "approval" and entry.answer and entry.answer.outcome == "answered":
        return " / ".join(entry.question.options[n - 1].label for n in entry.answer.selected)
    return OUTCOME_LABELS[entry.answer.outcome] if entry.answer is not None else "答えなし"


def count_text(entries: Sequence[AskEntry]) -> str:
    """質問の数と、終わり方の内訳。"""
    counts = Counter(outcome_label(entry) for entry in entries)
    detail = "・".join(f"{label} {n}" for label, n in counts.items())
    return f"{len(entries)} 件" + (f"（{detail}）" if detail else "")


def ask_text(entry: AskEntry) -> str:
    """質問と答えの全文。"""
    answer = describe_answer(entry.question, entry.answer) if entry.answer else "（なし）"
    return f"{format_question(entry.question)}\n答え: {answer}"


# --- 共通 ---
def _find_run(args: argparse.Namespace) -> Path:
    """実行ディレクトリ。`--ask` の付いていない実行は断る。"""
    run_dir = resolve_run_dir(args.run_id, log_file_in(resolve_log_dir(args.log_dir)))
    if not (run_dir / ASKS_DIR).is_dir():
        raise AskError(f"--ask を付けずに起動した実行なので、質問はありません: {run_dir.name}")
    return run_dir


def _command(args: argparse.Namespace, *words: str) -> str:
    log_dir = resolve_log_dir(args.log_dir) if args.log_dir is not None else None
    return shown_command(*words, log_dir=log_dir)


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


# --- wait ---
def _wait(run_dir: Path, timeout_seconds: float | None) -> dict[str, Any]:
    """質問が来るか、実行が終わるか、時間が切れるまで待ち、結果を status と一緒に返す。"""
    started = time.time()
    while True:
        if pending := pending_asks(run_dir):
            return {"status": "question", "questions": pending}
        if not is_running(run_dir / ASKS_DIR):
            # 終わり方はロックを放す前に書かれるので、空いているのを見た後で読む
            meta = read_meta(run_dir)
            ended = meta.get("finished_at") is not None
            return {
                "status": "finished" if ended else "lost",
                "stop_reason": meta.get("stop_reason"),
                "exit_code": meta.get("exit_code"),
            }
        if timeout_seconds is None:
            time.sleep(POLL_SECONDS)
            continue
        left = started + timeout_seconds - time.time()
        if left <= 0:
            return {"status": "timeout"}
        time.sleep(min(POLL_SECONDS, left))


def _answer_help(question: Question, command: str) -> str:
    """その質問に、そのまま使える答え方のコマンド。"""
    lines = ["答え方（どれか 1 つ）:"]
    if question.kind == "approval":
        for number, (decision, option) in enumerate(APPROVAL_OPTIONS, 1):
            text = ' --text "直す内容"' if decision == "revise" else ""
            lines += [f"- {option.label}", f"  {command} --select {number}{text}"]
        lines.append("（長い内容は --text-file <パス か ->。「任せる」--delegate は使えない）")
        return "\n".join(lines)
    if question.options:
        several = "。複数は空白で区切る" if question.multi_select else ""
        lines += [
            f"- 選択肢の番号（1〜{len(question.options)}{several}）",
            f"  {command} --select 1",
        ]
    lines += [
        "- 自由記述（--select と一緒でもよい。長い答えは --text-file <パス か ->）",
        f'  {command} --text "答え"',
        "- 任せる（「答えが無いときの進め方」で進む）",
        f"  {command} --delegate",
    ]
    return "\n".join(lines)


def cmd_wait(args: argparse.Namespace) -> int:
    run_dir = _find_run(args)
    result = _wait(run_dir, args.timeout_seconds)
    status = result["status"]
    pending: list[AskEntry] = result.get("questions", [])
    answers = {
        e.question.number: _command(args, "asks", "answer", run_dir.name, str(e.question.number))
        for e in pending
    }
    again = _command(args, "asks", "wait", run_dir.name)
    if args.json:
        data = {**result, "run_id": run_dir.name, "run_dir": str(run_dir)}
        if pending:
            data["questions"] = [
                {**ask_data(e), "answer_command": answers[e.question.number]} for e in pending
            ]
        _print_json(data)
        return 0
    if status == "question":
        print(f"状態: question（答えを待つ質問が {len(pending)} 件。実行 ID: {run_dir.name}）")
        for entry in pending:
            print(f"\n{format_question(entry.question)}")
            print(_answer_help(entry.question, answers[entry.question.number]))
        print(f"\n答えたら、次の質問か終了をもう一度待つ:\n  {again}")
    elif status == "finished":
        print(
            f"状態: finished（実行が終わった。exit_code={result['exit_code']}"
            f" stop_reason={result['stop_reason']}）"
        )
        if result["stop_reason"] == "awaiting_approval":
            print("承認の答えが無いまま期限が来た。起動し直すと、同じ承認から始まる")
        print(f"結果:\n  {_command(args, 'runs', 'show', run_dir.name)}")
    elif status == "lost":
        print("状態: lost（終わりの記録を残さずに、実行が消えた。強制終了か端末の停止）")
        print(f"記録: {run_dir}")
    else:
        print(f"状態: timeout（{args.timeout_seconds:g} 秒待ったが質問は無い。実行は続いている）")
        print(f"続けて待つ:\n  {again}")
    return 0


# --- answer ---
def _submit(run_dir: Path, question: Question, **answer: Any) -> str:
    """答えを置き、表示する文を返す。断られたら AskError。"""
    try:
        placed = submit_answer(run_dir / ASKS_DIR, question, **answer)
    except AskClosed as exc:
        detail = ""
        if exc.answer.outcome in ("answered", "delegated"):
            detail = f": {describe_answer(question, exc.answer)}"
        raise AskError(f"{exc}{detail}") from exc
    except ValueError as exc:
        raise AskError(str(exc)) from exc
    return f"{question.label} に答えた: {describe_answer(question, placed)}"


def _read_text_file(source: str) -> str:
    try:
        data = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
        return data.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise AskError(f"答えを読めません（{source}）: {exc}") from exc


def cmd_answer(args: argparse.Namespace) -> int:
    run_dir = _find_run(args)
    entries = {entry.question.number: entry for entry in read_asks(run_dir / ASKS_DIR)}
    entry = entries.get(args.number)
    if entry is None:
        known = "、".join(map(str, entries)) or "まだありません"
        raise AskError(f"質問 {args.number} はありません（ある番号: {known}）")
    if entry.answer is None and not is_running(run_dir / ASKS_DIR):
        raise AskError(f"実行がもう動いていないので、答えても届きません: {run_dir.name}")
    text = args.text if args.text_file is None else _read_text_file(args.text_file)
    message = _submit(
        run_dir,
        entry.question,
        selected=args.select or (),
        text=text or "",
        delegate=args.delegate,
    )
    print(message)
    return 0


# --- list ---
def cmd_list(args: argparse.Namespace) -> int:
    run_dir = _find_run(args)
    waiting = {entry.question.number for entry in pending_asks(run_dir)}
    entries = read_asks(run_dir / ASKS_DIR)
    if args.json:
        _print_json([ask_data(entry) for entry in entries])
        return 0
    if not entries:
        print("質問はまだありません。")
    for entry in entries:
        q = entry.question
        label = "答え待ち" if q.number in waiting else outcome_label(entry)
        mark = "承認の依頼: " if q.kind == "approval" else ""
        print(f"{q.number}. [{label}] {mark}{q.question}（反復 {q.iteration}・{q.component}）")
        if entry.answer is not None and entry.answer.outcome != "cancelled":
            print(f"   → {describe_answer(q, entry.answer)}")
    return 0


# --- reply ---
def _start_reading() -> queue.Queue[str | None]:
    """標準入力を 1 行ずつ別スレッドで読む（入力を待つ間も、締め切りと実行の終了に気づけるように）。

    終わりは None。sys.stdin は使わず開き直す。読みかけのスレッドが sys.stdin のロックを持っていると、
    Python の終了処理が異常終了する。
    """
    lines: queue.Queue[str | None] = queue.Queue()
    stream = open(  # noqa: SIM115 - 読みかけのまま終わるので閉じない
        sys.stdin.fileno(), encoding=sys.stdin.encoding, errors="replace", closefd=False
    )

    def work() -> None:
        while line := stream.readline():
            lines.put(line)
        lines.put(None)

    threading.Thread(target=work, daemon=True).start()
    return lines


def parse_reply(question: Question, line: str) -> dict[str, Any] | None:
    """入力の 1 行を submit_answer() の引数にする。空行は None。

    選択肢のある質問では、数字だけの行を選択肢の番号として読む。承認では、番号の後に文章を続けられる。
    """
    line = line.strip()
    if not line:
        return None
    if line == DELEGATE_INPUT:
        return {"delegate": True}
    if question.kind == "approval":
        number, text = re.fullmatch(r"(\d*)[\s,、.:：]*(.*)", line).groups()
        return {"selected": [int(number)] if number else [], "text": text}
    if question.options and re.fullmatch(r"\d+(?:[\s,、]+\d+)*", line):
        return {"selected": [int(n) for n in re.findall(r"\d+", line)]}
    return {"text": line}


def _show_for_reply(question: Question) -> None:
    how = "番号か文章" if question.options else "文章"
    print(f"\n{format_question(question)}")
    if question.kind == "approval":
        print("番号を入力（直すなら「2 直す内容」）> ", end="", flush=True)
        return
    print(f"{how}を入力（{DELEGATE_INPUT} で任せる）> ", end="", flush=True)


def _reply_line(run_dir: Path, question: Question, line: str) -> bool:
    """入力の 1 行で答える。答えられなければ理由を出して False。"""
    answer = parse_reply(question, line)
    if answer is None:
        return False
    try:
        print(_submit(run_dir, question, **answer), flush=True)
    except AskError as exc:
        print(exc, flush=True)
        return False
    return True


def cmd_reply(args: argparse.Namespace) -> int:
    run_dir = _find_run(args)
    asks_dir = run_dir / ASKS_DIR
    lines = _start_reading()
    print(f"質問を待っています（実行 ID: {run_dir.name}。Ctrl+C で止めても実行は続く）", flush=True)
    current: Question | None = None
    while True:
        pending = [entry.question for entry in pending_asks(run_dir)]
        if current is not None and current not in pending:
            closed = next((e for e in read_asks(asks_dir) if e.question == current), None)
            label = outcome_label(closed) if closed is not None else "答えなし"
            print(f"\n{current.label} は締め切られた（{label}）", flush=True)
            current = None
        if current is None and pending:
            current = pending[0]
            while not lines.empty():  # 質問が出る前に打たれた行を、答えとして扱わない
                if lines.get_nowait() is None:
                    lines.put(None)
                    break
            _show_for_reply(current)
        if not pending and not is_running(asks_dir):
            result = _wait(run_dir, None)
            print(f"実行が終わった（{result['status']}、stop_reason={result['stop_reason']}）")
            return 0
        try:
            line = lines.get(timeout=POLL_SECONDS)
        except queue.Empty:
            continue
        if line is None:
            raise AskError("標準入力が閉じたので終わります（実行は続いています）")
        if current is None:
            continue
        if _reply_line(run_dir, current, line):
            current = None
        elif current in [entry.question for entry in pending_asks(run_dir)]:
            print("> ", end="", flush=True)


# --- 引数 ---
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"{PROG} asks",
        description="実行中のエージェントからの質問（--ask）と承認の依頼を待つ・見る・答える",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("run_id", help="run_id かその前方一致")
    common.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "runs/ のあるディレクトリ"
            "（既定: AGENTFLOW_LOG_DIR、無ければ <作業先の Git ルート>/.agentflow/logs）"
        ),
    )
    as_json = argparse.ArgumentParser(add_help=False)
    as_json.add_argument("--json", action="store_true", help="機械向けの JSON で出す")
    sub = parser.add_subparsers(dest="command", required=True)

    p_wait = sub.add_parser(
        "wait",
        parents=[common, as_json],
        help="質問が来るか、実行が終わるまで待つ",
        description=(
            "答えを待つ質問が出るか、実行が終わるまで待つ。結果は先頭の行（--json では status）の "
            "question / finished / lost / timeout で見分ける。終了コードはどれも 0"
        ),
    )
    p_wait.add_argument(
        "--timeout-seconds",
        type=positive_number,
        default=None,
        metavar="SECONDS",
        help="この秒数で待つのをやめ、timeout を返す（既定: なし。実行には影響しない）",
    )
    p_wait.set_defaults(func=cmd_wait)

    p_answer = sub.add_parser("answer", parents=[common], help="質問か承認の依頼に答える")
    p_answer.add_argument("number", type=int, help="質問の番号")
    p_answer.add_argument(
        "--select",
        type=int,
        nargs="+",
        metavar="N",
        help="選択肢の番号（複数選べる質問では複数可）",
    )
    text = p_answer.add_mutually_exclusive_group()
    text.add_argument("--text", help="自由記述の答え（--select に添えてもよい）")
    text.add_argument(
        "--text-file",
        metavar="PATH",
        help="自由記述の答えを読む UTF-8 のファイル。- なら標準入力（長い答え・改行や引用符を含む答え）",
    )
    p_answer.add_argument(
        "--delegate",
        action="store_true",
        help="任せる（「答えが無いときの進め方」で進んでよい。承認には使えない）",
    )
    p_answer.set_defaults(func=cmd_answer)

    p_list = sub.add_parser("list", parents=[common, as_json], help="質問と答えの一覧")
    p_list.set_defaults(func=cmd_list)

    p_reply = sub.add_parser(
        "reply", parents=[common], help="人間向け。実行が終わるまで、質問が来るたびに入力を受ける"
    )
    p_reply.set_defaults(func=cmd_reply)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(None if argv is None else list(argv))
    try:
        return args.func(args)
    except (AskError, RunNotFound) as exc:
        print(exc, file=sys.stderr)
        return USAGE_ERROR
    except KeyboardInterrupt:
        print("\n待つのをやめました（実行と質問には影響しません）", file=sys.stderr)
        return INTERRUPTED


if __name__ == "__main__":
    raise SystemExit(main())
