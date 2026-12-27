"""起動者への質問（`LoopOptions.ask`）と承認の依頼の型と、置き場の読み書き。仕様は docs/ask.md。

質問と答えは `<実行ディレクトリ>/asks/` に 1 件ずつ別のファイルで置く。エージェント側の MCP サーバー
（ask_mcp.py）・ワークフロー・答える人のコマンドは別のプロセスなので、このファイルだけで受け渡す。
どのファイルも「先に置いたものが勝つ」。書き終えてから置くので、読む側が書きかけを見ることは無い。
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any, Literal

from agentflow.common.interface import AgentEvent, AskTool

ASKS_DIR = "asks"
LOCK_FILE = "run.lock"
SERVER_NAME = "agentflow_ask"
TOOL_NAME = "ask"

# answered = 選択肢か自由記述、delegated = 「任せる」。ほかの 2 つは答えが来なかった終わり方。
Outcome = Literal["answered", "delegated", "timeout", "cancelled"]
# question = エージェントの質問、approval = アプリの承認の依頼（答えが無ければ先に進まない）
AskKind = Literal["question", "approval"]
Decision = Literal["approve", "revise", "stop"]

# 時間切れの次の質問を待つ秒数。答える人がいないときに、質問のたびに上限まで待たないようにする。
SHORT_WAIT_SECONDS = 60
# 期限をこれだけ過ぎても答えのファイルが無ければ、サーバーが落ちたとみて run_agent が時間切れを書く。
GRACE_SECONDS = 5
# コアのツール呼び出しの上限に足す余裕。サーバーが時間切れを返す前に、コアが呼び出しを切らないようにする。
TOOL_MARGIN_SECONDS = 600
# run_agent が置き場を見る間隔。
WATCH_SECONDS = 0.25


@dataclass(frozen=True)
class AskLimits:
    """設定の `[ask]`。"""

    timeout_minutes: float = 30
    """1 つの質問の答えを待つ時間（分）。"""

    max_questions: int = 5
    """エージェントの 1 回の呼び出しで質問できる数。"""


@dataclass(frozen=True)
class AskOptions:
    """質問を有効にするとき、使う側が渡すもの（LoopOptions.ask）。

    start_hint・question_hint は、起動時と質問が来たときに画面へ出す文（答えるためのコマンドなど）。コアは
    コマンド名を知らないので、使う側が渡す。`{run_id}` と、question_hint では `{number}`（質問の番号）を置き換える。
    """

    limits: AskLimits = AskLimits()
    start_hint: str = ""
    question_hint: str = ""


@dataclass(frozen=True)
class AskChannel:
    """run_agent に渡す、1 回の起動での質問の置き場と上限。"""

    asks_dir: Path
    limits: AskLimits = AskLimits()
    run_deadline: float | None = None
    """実行全体の時間の上限に達する時刻（Unix 秒）。質問の期限をここで切る。"""

    hint: str = ""
    """質問と一緒に画面へ出す文。`{number}` を質問の番号に置き換える。"""


@dataclass(frozen=True)
class Option:
    label: str
    description: str = ""


# 承認の選択肢。並びが --select の番号になる。
APPROVAL_OPTIONS: tuple[tuple[Decision, Option], ...] = (
    ("approve", Option("承認", "このまま先に進む")),
    ("revise", Option("直す", "直す内容を文章で添える")),
    ("stop", Option("やめる", "先に進まずに終える")),
)


@dataclass(frozen=True)
class ApprovalAnswer:
    """承認の依頼への答え。"""

    decision: Decision
    text: str = ""
    """直す内容（revise では必ずある）か、やめる理由。"""


@dataclass(frozen=True)
class ApprovalRequest:
    """LoopHooks.prepare が返す承認の依頼。答えがあるまで、エージェントを呼ばない。"""

    question: str
    """何を承認するか（1 文）。"""

    context: str
    """判断の材料（Markdown）。相手がファイルを開かずに決められるように書く。"""

    on_answer: Callable[[ApprovalAnswer], None]
    """答えを使う側の記録に残す。この後に同じ反復の prepare を呼び直すので、残さないと同じ承認を繰り返す。

    時間切れでは呼ばない（実行が「承認待ち」で終わる）。
    """


@dataclass(frozen=True)
class Question:
    number: int
    """実行の中で 1 から始まる番号。"""

    call_id: str
    """質問したエージェントの呼び出し（run_agent 1 回）。承認では空。"""

    iteration: int | None
    component: str
    question: str
    context: str
    options: tuple[Option, ...]
    multi_select: bool
    fallback: str
    """答えが無いときの進め方。承認では空（進まない）。"""

    asked_at: float
    deadline: float
    """答えを締め切る時刻（Unix 秒）。"""

    kind: AskKind = "question"

    @property
    def label(self) -> str:
        """画面に出す呼び名（「質問 1」「承認 2」）。番号は両方を通して振る。"""
        return f"{'承認' if self.kind == 'approval' else '質問'} {self.number}"


@dataclass(frozen=True)
class Answer:
    outcome: Outcome
    selected: tuple[int, ...] = ()
    """選んだ選択肢の番号（1 始まり）。"""

    text: str = ""
    """自由記述。"""

    answered_at: float = 0.0


@dataclass(frozen=True)
class AskEntry:
    """質問と、あればその答え。"""

    question: Question
    answer: Answer | None


class AskClosed(RuntimeError):
    """答えようとした質問が、答え済みか締め切り済み。answer が先に置かれていたもの。"""

    def __init__(self, question: Question, answer: Answer):
        reason = {
            "timeout": "時間切れで締め切り済みです",
            "cancelled": "取り消し済みです（待っていた側が終わりました）",
        }.get(answer.outcome, "すでに答えがあります")
        super().__init__(f"{question.label} は{reason}")
        self.answer = answer


# ---------------------------------------------------------------------------
# 置き場
# ---------------------------------------------------------------------------


def _publish(path: Path, data: Any) -> bool:
    """data を path に置く。既にあれば何もせず False。

    os.replace は後から来たほうが上書きするので使わない（「答えた」と表示した答えを、時間切れが消してしまう）。
    """
    temp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.link(temp, path)
    except FileExistsError:
        return False
    finally:
        temp.unlink(missing_ok=True)
    return True


def _question_path(asks_dir: Path, number: int) -> Path:
    return asks_dir / f"{number:03d}.question.json"


def _answer_path(asks_dir: Path, number: int) -> Path:
    return asks_dir / f"{number:03d}.answer.json"


def _closed_path(asks_dir: Path, call_id: str) -> Path:
    return asks_dir / f"{call_id}.closed.json"


def _read_question(path: Path) -> Question | None:
    """形の違うファイル（置き場に書けるエージェントが作ったものなど）は無いものとして扱う。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["options"] = tuple(Option(**option) for option in data["options"])
        return Question(**data)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def read_answer(asks_dir: Path, number: int) -> Answer | None:
    try:
        data = json.loads(_answer_path(asks_dir, number).read_text(encoding="utf-8"))
        return Answer(**{**data, "selected": tuple(data["selected"])})
    except (OSError, ValueError, TypeError, KeyError):
        return None


def read_asks(asks_dir: Path) -> list[AskEntry]:
    """質問と答えを番号順に返す。置き場が無ければ空。"""
    questions = [_read_question(path) for path in asks_dir.glob("*.question.json")]
    return [
        AskEntry(q, read_answer(asks_dir, q.number))
        for q in sorted((q for q in questions if q is not None), key=lambda q: q.number)
    ]


def add_question(asks_dir: Path, build: Callable[[int], Question]) -> Question:
    """空いている次の番号で質問を置く。build は番号を受け取って Question を作る。"""
    names = [path.name.split(".")[0] for path in asks_dir.glob("*.question.json")]
    number = max((int(name) for name in names if name.isdecimal()), default=0) + 1
    while not _publish(_question_path(asks_dir, number), asdict(question := build(number))):
        number += 1
    return question


def close_question(asks_dir: Path, number: int, answer: Answer) -> bool:
    """答え（時間切れ・取り消しを含む）を置く。先に置かれていれば False。"""
    return _publish(_answer_path(asks_dir, number), asdict(answer))


def submit_answer(
    asks_dir: Path,
    question: Question,
    *,
    selected: Sequence[int] = (),
    text: str = "",
    delegate: bool = False,
) -> Answer:
    """起動者の答えを置く。形の誤りは ValueError、答え済み・締め切り済みなら AskClosed。"""
    chosen = tuple(dict.fromkeys(selected))
    text = text.strip()
    if question.kind == "approval":
        _check_approval(chosen, text, delegate)
    if delegate and (chosen or text):
        raise ValueError("「任せる」は、選択肢や自由記述と一緒には使えません")
    if not delegate and not chosen and not text:
        raise ValueError("答えが空です")
    for number in chosen:
        if not 1 <= number <= len(question.options):
            raise ValueError(f"選択肢 {number} はありません（1〜{len(question.options)}）")
    if len(chosen) > 1 and not question.multi_select:
        raise ValueError("この質問で選べる選択肢は 1 つです")
    answer = Answer("delegated" if delegate else "answered", chosen, text, time.time())
    if not close_question(asks_dir, question.number, answer):
        current = read_answer(asks_dir, question.number)
        raise AskClosed(question, current or Answer("cancelled"))
    return answer


def _check_approval(chosen: Sequence[int], text: str, delegate: bool) -> None:
    """承認の答えの形を確かめる。誤りは ValueError。範囲外の番号と複数の番号は submit_answer が断る。"""
    if delegate:
        raise ValueError("承認は「任せる」では答えられません。選択肢の番号で答えてください")
    if not chosen:
        raise ValueError("承認には、選択肢の番号で答えてください（文章だけでは決められません）")
    if chosen == (1,) and text:  # 「承認。ただし…」の条件を落とさない
        raise ValueError("「承認」に文章は添えられません。直してほしいなら「直す」を選んでください")
    if chosen == (2,) and not text:
        raise ValueError("「直す」には、直す内容を文章で添えてください")


def approval_question(
    request: ApprovalRequest,
    number: int,
    *,
    iteration: int,
    component: str,
    asked_at: float,
    deadline: float,
) -> Question:
    """承認の依頼を、質問と同じ置き場に置く形にする。"""
    return Question(
        number=number,
        call_id="",
        iteration=iteration,
        component=component,
        question=request.question,
        context=request.context,
        options=tuple(option for _, option in APPROVAL_OPTIONS),
        multi_select=False,
        fallback="",
        asked_at=asked_at,
        deadline=deadline,
        kind="approval",
    )


def approval_answer(answer: Answer) -> ApprovalAnswer | None:
    """承認の答え。時間切れ・取り消しと、submit_answer() が作らない形は None（承認とみなさない）。"""
    if answer.outcome != "answered" or len(answer.selected) != 1:
        return None
    number = answer.selected[0]
    if not 1 <= number <= len(APPROVAL_OPTIONS):
        return None
    return ApprovalAnswer(APPROVAL_OPTIONS[number - 1][0], answer.text)


def is_call_closed(asks_dir: Path, call_id: str) -> bool:
    return _closed_path(asks_dir, call_id).exists()


def close_call(asks_dir: Path, call_id: str) -> None:
    """エージェントの呼び出しが終わったときに、残った質問を取り消す。

    先に印を置く。サーバーは質問を置いた後にこの印を確かめるので、入れ違いに置かれた質問も残らない。
    """
    _publish(_closed_path(asks_dir, call_id), {"closed_at": time.time()})
    for entry in read_asks(asks_dir):
        if entry.answer is None and entry.question.call_id == call_id:
            close_question(
                asks_dir, entry.question.number, Answer("cancelled", answered_at=time.time())
            )


# ---------------------------------------------------------------------------
# 実行が生きている印
# ---------------------------------------------------------------------------


def _try_lock(file: IO[bytes], *, shared: bool = False) -> bool:
    """待たずにロックを取る。shared は確かめるだけの側（Windows には無いので排他で取る）。"""
    try:
        if sys.platform == "win32":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


class RunLock:
    """実行が生きている間だけ持つファイルロック。プロセスが強制終了しても OS が放す。

    PID では確かめない（使い回されるうえ、Windows の os.kill(pid, 0) は相手を終わらせる）。
    """

    def __init__(self, asks_dir: Path):
        asks_dir.mkdir(parents=True, exist_ok=True)
        self._file = (asks_dir / LOCK_FILE).open("ab")
        if not _try_lock(self._file):
            self._file.close()
            raise RuntimeError(f"ほかのプロセスが使っている実行ディレクトリです: {asks_dir.parent}")

    def release(self) -> None:
        self._file.close()


def is_running(asks_dir: Path) -> bool:
    """この置き場を使う実行が生きているか。

    終わり方（meta.json）はロックを放す前に書かれる。異常に消えたと判定するのは、これが False になってから
    meta.json を読み直しても終わり方が無いときだけ。
    """
    try:
        file = (asks_dir / LOCK_FILE).open("rb+")
    except OSError:
        return False
    with file:
        return not _try_lock(file, shared=True)


# ---------------------------------------------------------------------------
# 1 回の呼び出しでの見張り（run_agent が使う）
# ---------------------------------------------------------------------------


class AskWatcher:
    """1 回の呼び出しの質問を見張り、質問と答えのイベントを流す。時計を止めるかは pending で決める。"""

    def __init__(self, channel: AskChannel, component: str, iteration: int | None):
        self._dir = (
            channel.asks_dir.resolve()
        )  # サーバーの cwd は作業フォルダなので、絶対パスで渡す
        self._hint = channel.hint
        self._call_id = secrets.token_hex(8)
        self._open: dict[int, Question] = {}
        self._seen: set[str] = set()  # 読んだ質問のファイル名
        seconds = channel.limits.timeout_minutes * 60
        args = {
            "--asks-dir": self._dir,
            "--call-id": self._call_id,
            "--component": component,
            "--iteration": iteration,
            "--timeout-seconds": seconds,
            "--max-questions": channel.limits.max_questions,
            "--run-deadline": channel.run_deadline,
        }
        self.tool = AskTool(
            server=SERVER_NAME,
            tool=TOOL_NAME,
            command=sys.executable,
            # -P: 作業フォルダを import の先頭に入れない（エージェントが書いた json.py などを実行しない）
            args=(
                *("-P", "-m", "agentflow.common.ask_mcp"),
                *(f"{name}={value}" for name, value in args.items() if value is not None),
            ),
            timeout_seconds=seconds + TOOL_MARGIN_SECONDS,
        )

    @property
    def pending(self) -> bool:
        """答えを待つ質問があるか（最後の poll の時点）。"""
        return bool(self._open)

    def poll(self, emit: Callable[[AgentEvent], None]) -> None:
        """置き場を見て、新しい質問と答えを流す。"""
        for path in sorted(self._dir.glob("*.question.json")):
            if path.name in self._seen:
                continue
            question = _read_question(path)
            self._seen.add(path.name)
            if question is None or question.call_id != self._call_id:
                continue
            self._open[question.number] = question
            hint = self._hint.replace("{number}", str(question.number))
            emit(AgentEvent("question", question.question, {"question": question, "hint": hint}))
        for number, question in list(self._open.items()):
            if time.time() > question.deadline + GRACE_SECONDS:
                close_question(self._dir, number, Answer("timeout", answered_at=time.time()))
            answer = read_answer(self._dir, number)
            if answer is not None:
                del self._open[number]
                text = describe_answer(question, answer)
                emit(AgentEvent("answer", text, {"question": question, "answer": answer}))

    def close(self, emit: Callable[[AgentEvent], None]) -> None:
        """呼び出しが終わったら呼ぶ。残った質問を取り消し、まだ流していない分を流す。"""
        close_call(self._dir, self._call_id)
        self.poll(emit)


# ---------------------------------------------------------------------------
# 文
# ---------------------------------------------------------------------------


def option_text(option: Option) -> str:
    return option.label + (f" — {option.description}" if option.description else "")


def describe_answer(question: Question, answer: Answer) -> str:
    """答えの中身（画面・記録・次の反復のプロンプトで共有する）。"""
    if answer.outcome == "cancelled":
        return "取り消し（待っていた側が終わった）"
    if question.kind == "approval" and answer.outcome != "answered":
        return "時間切れ（承認されていないので、先に進まない）"
    if answer.outcome != "answered":
        label = "任せる" if answer.outcome == "delegated" else "時間切れ"
        return f"{label}（答えが無いときの進め方で進む: {question.fallback}）"
    parts = [question.options[n - 1].label for n in answer.selected]
    return " / ".join([*parts, answer.text] if answer.text else parts)


def format_question(question: Question) -> str:
    """質問の全文。"""
    lines = [f"{question.label}: {question.question}"]
    if question.context:
        lines += ["", question.context, ""]
    lines += [f"  {i}. {option_text(o)}" for i, o in enumerate(question.options, 1)]
    if question.multi_select:
        lines.append("  （複数選べる）")
    without_answer = (
        "期限までに答えが無いとき: 先に進まず、承認待ちで実行を終える"
        if question.kind == "approval"
        else f"答えが無いときの進め方: {question.fallback}"
    )
    lines += [
        without_answer,
        f"期限: {datetime.fromtimestamp(question.deadline):%m-%d %H:%M:%S}",
    ]
    return "\n".join(lines)


def format_event(event: AgentEvent) -> str:
    """question・answer のイベントの、画面に出す文。"""
    question: Question = event.data["question"]
    if event.kind == "answer":
        return f"\n[答え] {question.label}: {event.text}"
    hint = event.data.get("hint")
    tag = "承認" if question.kind == "approval" else "質問"
    return f"\n[{tag}] {format_question(question)}" + (f"\n{hint}" if hint else "")


def ask_guidance(limits: AskLimits) -> str:
    """システムプロンプトの末尾に足す節。"""
    return "\n".join(
        [
            "",
            f"## 質問ツール（`{TOOL_NAME}`）",
            "",
            f"起動した人に質問し、答えを受け取って続けられる。使えるツールを限る指示があっても、"
            f"質問ツール（`{TOOL_NAME}`）は例外として使ってよい。",
            "- 目標やファイルから分かることは聞かない。答えによって成果物が変わるときだけ聞く。",
            "- 相手は作業の途中を見ていない。判断に要る背景を context に書く。",
            "- 答えが無いときの進め方を fallback に必ず書く。時間切れや「任せる」なら、それで進める。",
            f"- 1 回の呼び出しで聞くのは 1 つ。この実行で聞けるのは {limits.max_questions} 回まで。",
            "- 答えは次の実行にも「これまでの質問と答え」として渡る。"
            "後の作業にも効く決定は、引継ぎにも書く。",
        ]
    )


def history_prompt(entries: Sequence[AskEntry]) -> str | None:
    """この起動でのこれまでの質問と答え。プロンプトの末尾に足す。無ければ None。

    取り消した質問は、答えが無く、進め方も決まっていないので載せない。承認の答えは、使う側が要る分だけ
    プロンプトに入れるので載せない。
    """
    lines = []
    for entry in entries:
        if entry.question.kind == "approval":
            continue
        if entry.answer is not None and entry.answer.outcome != "cancelled":
            lines.append(f"- 質問: {entry.question.question}")
            lines.append(f"  答え: {describe_answer(entry.question, entry.answer)}")
    if not lines:
        return None
    return "\n".join(["これまでの質問と答え（同じことを聞き直さない）:", *lines])
