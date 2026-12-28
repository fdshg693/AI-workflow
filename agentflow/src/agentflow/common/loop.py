"""反復ワークフローの実行と中断条件を共通化する。"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Generic, Literal, NamedTuple, TypeVar

import anyio

from agentflow.common.ask import (
    WATCH_SECONDS,
    Answer,
    ApprovalAnswer,
    ApprovalRequest,
    AskChannel,
    AskOptions,
    Question,
    add_question,
    approval_answer,
    approval_question,
    ask_guidance,
    close_question,
    describe_answer,
    history_prompt,
    read_answer,
    read_asks,
)
from agentflow.common.budget import Budget
from agentflow.common.config import Config, Resolved
from agentflow.common.git_step import (
    DEFAULT_COMMIT_BRANCH_PREFIXES,
    GitStepError,
    build_message,
    check_commit_ready,
    commit_iteration,
)
from agentflow.common.interface import Access, AgentEvent, AgentResult
from agentflow.common.retry import REASON_LABELS, RetryDecision, RetryPolicy
from agentflow.common.run import print_event, run_agent
from agentflow.common.run_record import RunRecorder, StopReason
from agentflow.common.verify import VERIFY_TIMEOUT_SECONDS, VerifyResult, failure_prompt, run_verify

PostRun = TypeVar("PostRun")

# 待つときの 1 回の sleep の上限（秒）。端末が眠ると sleep も延びるので、刻んで時計を見直す。
WAIT_STEP_SECONDS = 60

# 承認の答えが無いまま終わったとき（awaiting_approval）の終了コード。完了（0）・中断（1）・引数の誤り（2）と分ける。
AWAITING_APPROVAL_EXIT_CODE = 3

# やり直しのプロンプトの末尾に足す文。作業フォルダは巻き戻さないので、途中の変更があることを伝える。
RETRY_NOTE = (
    "前の呼び出しは途中で失敗しました。途中の変更が残っているかもしれません。"
    "引継ぎや状態のファイルが更新されていれば、そちらを正としてください。"
)


@dataclass(frozen=True)
class IterationCall:
    """今回のエージェント呼び出しに必要な情報。"""

    resolved: Resolved
    prompt: str
    system_prompt: str | None
    access: Access
    protected_paths: tuple[Path, ...] = ()
    answer_schema: Mapping[str, Any] | None = None
    """最後の答えの形（JSON Schema）。答えは after_run に渡る AgentResult の answer / answer_error で受け取る。"""
    denied_commands: tuple[tuple[str, ...], ...] = ()
    """access="full" で、コアの決まりに加えて拒否するコマンド（run_agent の同名の引数）。"""


@dataclass(frozen=True)
class LoopOptions:
    """反復について、起動する人が選ぶもの。設定と合わせて作るときは resolve_loop_options() を使う。

    選択肢どうしの矛盾は作るときに ValueError で断る。recorder や LoopHooks が要る組み合わせは run_loop() が断る。
    """

    max_iterations: int
    """反復の上限。修正反復（fix_final_verify）も数える。"""

    max_stagnant: int
    """前進しない回がこの回数続いたら中断する。"""

    commit: bool = False
    """`--commit`。各反復の差分を common/git_step.py でコミットし、失敗したら stop_reason=commit_failed で中断する。

    recorder が要る。起動前に check_commit_ready で検査し（commit_branch_prefixes で始まるブランチ・state ファイル
    以外に差分なし）、満たさなければ記録を作らずに 1 を返す。
    """

    commit_branch_prefixes: tuple[str, ...] = DEFAULT_COMMIT_BRANCH_PREFIXES
    """commit を許すブランチ名の接頭辞。"""

    verify: tuple[str, ...] = ()
    """`--verify`。各反復で、コマンドを workdir で順に実行する（common/verify.py）。

    結果は verify.json / verify.log とトレーラ `Verify:` に残し、失敗したら出力の末尾を次の反復のプロンプトの末尾に
    足す。実行は止めず、前進判定にも使わない。最後の検証が失敗したまま全完了（all_done）になったら警告を出す。
    """

    verify_timeout: int = VERIFY_TIMEOUT_SECONDS
    """検証コマンド 1 つあたりの上限秒数。"""

    require_verify: bool = False
    """`--require-verify`。最後の検証が失敗したままの全完了を終了コード 1 にする（stop_reason は all_done のまま）。

    verify が要る。起動時点で全完了で、この起動でまだ検証していなければ、検証を 1 回走らせて終了コードを決める。
    """

    fix_final_verify: bool = False
    """`--fix-final-verify`。検証を通すことだけをする修正反復を、最後に 1 回だけ足す。

    verify と LoopHooks.fix_call が要る。反復の中で全完了（finished）になった時点でその回の検証が失敗していて、
    まだ max_iterations に余りがあれば、次の番号で回す。プロンプトの末尾には、通常の反復と同じく失敗の出力を足す。
    after_run・完了判定・前進判定はせず、その後の検証の結果だけで終了コードを決める（通れば 0、失敗なら
    verify・require_verify と同じ扱い）。記録には result.json の `fix_final_verify: true` と、commit なら
    トレーラ `Fix-Final-Verify: yes` が付く。起動時点で全完了（prepare が 0）の場合と、上限の回に全完了した場合は
    修正しない。max_total_cost_usd・max_total_minutes に当たるときも修正しない。
    """

    max_total_cost_usd: float | None = None
    """`--max-total-cost-usd`。実行全体の費用の上限（USD）。call_cost_cap_usd が要る。

    次の反復の記録を始める前に、使った額に 1 回の上限を足して超えるなら、stop_reason=max_cost で止める。
    額が分からない回（Ctrl+C で止めた回も）は、1 回の上限まで使ったと数える。
    """

    call_cost_cap_usd: float | None = None
    """1 回の呼び出しの費用の上限（USD）。使いうるコンポーネントの中で一番大きい値。

    次がどのコンポーネントかは prepare の前には分からないので、起動時に決める（Core.call_cost_cap()）。
    """

    spent_usd: float = 0.0
    """前の起動で使った額（USD）。max_total_cost_usd は、この額から数える。

    1 つの仕事を何度も起動し直して続けるとき、上限を 0 から数え直さないために渡す。
    """

    max_total_minutes: float | None = None
    """`--max-total-minutes`。実行全体の時間の上限（分）。

    次の反復の記録を始める前に、起動からの時間が達していれば、stop_reason=max_minutes で止める。
    動いている呼び出しは途中で止めない。時計の時刻で測るので、端末が眠っていた間も入る。
    承認（ApprovalRequest）の答えを待った時間は数えない。
    """

    wait: bool = False
    """`--wait`。エージェントが失敗したとき、直る見込みがあれば、待ってから同じ反復の中でやり直す。

    max_total_minutes が要る（利用上限の待ちには回数の上限が無い）。待つ長さと回数は common/retry.py が決める。
    やり直すと実行全体の上限に当たるなら、待たずに stop_reason=max_cost・max_minutes で止める。
    コアが例外を投げた回はやり直さない。
    """

    ask: AskOptions | None = None
    """`--ask`。エージェントが起動者に質問し、答えを受け取って同じセッションで続けられるようにする（docs/ask.md）。

    recorder が要る（質問は実行ディレクトリで受け渡す）。答えを待つ時間は 1 回の上限（timeout_seconds）に数えず、
    max_total_minutes には数える。質問ツールを渡せないコアの回は ValueError になる。
    prepare が承認を求める（ApprovalRequest を返す）ときも要る。
    """

    def __post_init__(self) -> None:
        if self.require_verify and not self.verify:
            raise ValueError("require_verify=True には verify が必要です")
        if self.fix_final_verify and not self.verify:
            raise ValueError("fix_final_verify=True には verify が必要です")
        if self.wait and self.max_total_minutes is None:
            raise ValueError("wait=True には max_total_minutes が必要です")
        if self.max_total_cost_usd is not None:
            if self.call_cost_cap_usd is None:
                raise ValueError("max_total_cost_usd には call_cost_cap_usd が必要です")
            if self.call_cost_cap_usd > self.max_total_cost_usd:
                raise ValueError("max_total_cost_usd が call_cost_cap_usd より小さいです")


@dataclass(frozen=True)
class LoopHooks(Generic[PostRun]):
    """反復について、ワークフローが渡す処理と文。"""

    prepare: Callable[[int], IterationCall | ApprovalRequest | Literal[0, 1]]
    """1 始まりの回数を受け取り、その回の IterationCall を返す。

    終了するときは、表示を済ませて 0（完了）か 1（中断）を返す。その回は stop.json に理由を残す。
    先に進む前に起動者の承認が要るときは ApprovalRequest を返す（LoopOptions.ask が要る）。答えを on_answer に
    渡した後、同じ回数でもう一度呼ぶ。時間切れなら、呼び直さずに stop_reason=awaiting_approval で終わる。
    """

    after_run: Callable[[AgentResult], PostRun]
    """エージェントが成功した回だけ呼ぶ。戻り値は made_progress に渡す。

    continue_after_limit なら、1 回の上限かタイムアウトで止まった回にも呼ぶ（result.status で見分ける）。
    """

    made_progress: Callable[[PostRun], bool]
    """その回に前進したか。"""

    stagnant_message: Callable[[int], str]
    """停滞で中断するときに出す文。前進しなかった連続回数を受け取る。"""

    finished: Callable[[], bool] | None = None
    """成功した回のコミットの後に呼び、真なら表示を済ませた扱いで全完了（all_done）にする。

    これで上限の回に最後のタスクを終えても max_iterations にならず、確かめるだけの反復も作らない。
    """

    planned_stop: Callable[[], str | None] | None = None
    """完了ではないが、予定の区切りまで進んだので正常に止まるなら、その説明を返す。続けるなら None。

    finished が偽の回に、停滞の判定の前に呼ぶ（上限の回に区切りまで終えても max_iterations にならない）。
    止まると stop_reason=max_steps・終了コード 0。検証の結果は見ないので、失敗している間は続けたいなら
    None を返す。
    """

    commit_titles: Callable[[Path, Path], Sequence[str]] | None = None
    """その回の state の写し before/ と after/ のディレクトリから、その回に終わったものの名前を返す。

    コミットの件名と本文に載せる。空か省略なら outcome を件名にする。
    """

    remaining_message: Callable[[], str | None] | None = None
    """上限（max_iterations・max_cost・max_minutes）・承認待ち（awaiting_approval）・予定の区切り（max_steps）で止まるときに呼ぶ。

    返した文（残りの量や再開の方法）を、止まった理由の次の行に出す。None なら理由だけにする。
    """

    fix_call: Callable[[int], IterationCall] | None = None
    """修正反復（LoopOptions.fix_final_verify）の番号を受け取り、その IterationCall を返す。

    この反復で書き換えさせないファイルは、返す IterationCall の protected_paths に入れておく。
    """

    before_retry: Callable[[], None] | None = None
    """やり直し（LoopOptions.wait）の呼び出しの直前に呼ぶ。prepare は呼び直さない。

    失敗した呼び出しが残した、やり直した呼び出しの結果と取り違えるファイルを片付ける。
    """

    continue_after_limit: bool = False
    """1 回の上限（limit_exceeded）かタイムアウト（timeout）で止まっても、前進していれば次の反復へ進む。

    1 回で終わらない長い作業を、続きから進められるワークフローで使う。前進が無ければ、今までどおり
    stop_reason=agent_failed で中断する（同じ上限に当たり続けて費用だけがかかるのを防ぐ）。修正反復には効かない。
    """

    next_cost_cap: Callable[[], float] | None = None
    """次の反復で呼ぶエージェントの、1 回の費用の上限（USD）を返す。max_total_cost_usd の判定に使う。

    次に何を呼ぶかを prepare の前に決められるワークフローが渡す。省略すると LoopOptions.call_cost_cap_usd
    （使いうる中で一番大きい値）で判定する。prepare の前に呼ぶので、状態を変えてはいけない。
    """

    on_spent: Callable[[float], None] | None = None
    """エージェントを呼ぶたびに（失敗した回も、止めた回も）、使った額の累計（LoopOptions.spent_usd を含む）を渡す。"""


def resolve_loop_options(config: Config, workflow: str, **chosen: Any) -> LoopOptions:
    """設定に、起動する人の指定（LoopOptions の項目）を重ねて LoopOptions を作る。

    上限と許すブランチは、指定が無ければ設定を使う。None は「指定なし」とみなす（上限は 0 も）。
    """
    settings = config.workflow(workflow).settings
    given = {name: value for name, value in chosen.items() if value is not None}
    for limit in ("max_iterations", "max_stagnant"):
        given[limit] = given.get(limit) or settings[limit]
    return LoopOptions(**{"commit_branch_prefixes": config.commit_branch_prefixes, **given})


async def run_loop(
    workdir: Path,
    options: LoopOptions,
    hooks: LoopHooks[PostRun],
    *,
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
    recorder: RunRecorder | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
) -> int:
    """各回の準備・実行・前進判定を順に行い、終了コードを返す（0 = 完了か予定の区切り、1 = 中断、3 = 承認待ち）。

    options（起動する人が選ぶもの）と hooks（ワークフローが渡す処理）の項目ごとの説明は、それぞれの定義にある。

    1 回の順序: state の写し（before/）→ prepare（承認が要れば答えを待って呼び直す）→ プロンプトの保存 → run_agent →
    結果の保存・写し（agent/）→ 成功（continue_after_limit なら上限も）なら after_run → 写し（after/）→ 検証（verify のとき）→
    コミット（commit のとき）→ 異常終了なら中断 → 完了判定（finished）→ 予定の区切りの判定（planned_stop）→ 前進判定。
    wait のときは、失敗した run_agent を、写し（agent/）の前に待ってやり直す。
    recorder を渡すと、起動から終了までを実行ディレクトリに記録する（common/run_record.py）。
    渡さなければ記録はせず、写しや保存の手順も飛ばす。
    clock（時計の時刻。Unix 秒）と sleep は、テストが実際に待たないための差し替え口。
    """
    if options.fix_final_verify and hooks.fix_call is None:
        raise ValueError("fix_final_verify=True には fix_call が必要です")
    if options.ask is not None and recorder is None:
        raise ValueError("ask には recorder が必要です")
    if options.commit:
        if recorder is None:
            raise ValueError("commit=True には recorder が必要です")
        reason = check_commit_ready(workdir, recorder.state_files, options.commit_branch_prefixes)
        if reason is not None:
            print(f"--commit で起動できません: {reason}", flush=True)
            return 1
    loop = _Loop(
        workdir,
        options,
        hooks,
        on_event=on_event if recorder is None else recorder.wrap_on_event(on_event),
        log_file=log_file,
        recorder=recorder,
        clock=clock,
        sleep=sleep,
    )
    if recorder is None:
        return (await loop.run()).code

    totals = {
        "max_total_cost_usd": options.max_total_cost_usd,
        "max_total_minutes": options.max_total_minutes,
    }
    recorder.start(
        ask=options.ask is not None,
        max_iterations=options.max_iterations,
        max_stagnant=options.max_stagnant,
        **{name: value for name, value in totals.items() if value is not None},
    )
    outcome: tuple[int | None, StopReason, str | None] = (None, "error", None)
    try:
        if options.ask is not None and options.ask.start_hint:
            print(options.ask.start_hint.replace("{run_id}", recorder.run_id), flush=True)
        code, reason = await loop.run()
        outcome = (code, reason, None)
        return code
    except (anyio.get_cancelled_exc_class(), KeyboardInterrupt):
        outcome = (None, "cancelled", None)
        raise
    except Exception as exc:
        outcome = (None, "error", f"{type(exc).__name__}: {exc}")
        raise
    finally:
        recorder.finish(*outcome)


class _End(NamedTuple):
    """反復の終わり方。"""

    code: int
    reason: StopReason


class _OverBudget(NamedTuple):
    """実行全体の上限に当たったこと。"""

    reason: Literal["max_cost", "max_minutes"]
    text: str
    """画面に出す説明。"""


@dataclass(frozen=True)
class _Turn(Generic[PostRun]):
    """最後まで進んだ 1 回分の結果。次へ進むかの判定に使う。"""

    post: PostRun | None
    """after_run の戻り値。修正反復では呼ばないので None。"""

    checked: VerifyResult | None
    """その回の検証の結果。verify が無ければ None。"""

    limited: str | None = None
    """1 回の上限で止まった回（continue_after_limit）なら、その説明。"""


class _Loop(Generic[PostRun]):
    """run_loop の本体。1 回の起動の間だけ使い、反復をまたぐ状態を持つ。

    組み合わせの検査と、記録の開始・終了は run_loop が受け持つ。
    """

    def __init__(
        self,
        workdir: Path,
        options: LoopOptions,
        hooks: LoopHooks[PostRun],
        *,
        on_event: Callable[[AgentEvent], None] | None,
        log_file: Path | None,
        recorder: RunRecorder | None,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self._workdir = workdir
        self._options = options
        self._hooks = hooks
        self._on_event = on_event
        self._log_file = log_file
        self._recorder = recorder
        self._clock = clock
        self._sleep = sleep
        self._stagnant = 0  # 前進しなかった連続回数
        self._last_failure: str | None = None  # 直前の検証の失敗（次のプロンプトに足す）
        self._last_checked: VerifyResult | None = None  # この起動で最後に走らせた検証
        self._budget = Budget(options.max_total_cost_usd, options.max_total_minutes)
        self._started = 0.0  # run() を始めた時刻。承認を待った分だけ後ろへずらす
        self._spent = (
            options.spent_usd
        )  # 使った額。前の起動の分から数える。分からない回は 1 回の上限で数える
        self._estimated = False  # _spent に、1 回の上限で数えた回があるか

    async def run(self) -> _End:
        """終わり方が決まるまで反復する。"""
        self._started = self._clock()
        for iteration in range(1, self._options.max_iterations + 1):
            # prepare は引継ぎを消すことがあるので、記録と準備を始める前に止める
            over = self._over_budget()
            if over is not None:
                return self._limit_reached(over.text, over.reason)
            end = await self._iterate(iteration)
            if end is not None:
                return end
        return self._limit_reached(
            f"イテレーション上限（{self._options.max_iterations} 回）に達しました", "max_iterations"
        )

    def _over_budget(self, wait: float = 0.0) -> _OverBudget | None:
        """次の呼び出しを（wait 秒待ってから）始めると実行全体の上限に当たるなら、その理由。"""
        cap = self._options.call_cost_cap_usd or 0.0
        if self._options.max_total_cost_usd is not None and self._hooks.next_cost_cap is not None:
            cap = self._hooks.next_cost_cap()
        seconds = self._clock() - self._started
        reason = self._budget.exceeded(
            cost_usd=self._spent, seconds=seconds, next_cost_usd=cap, wait_seconds=wait
        )
        if reason is None:
            return None
        if reason == "max_minutes":
            limit = f"{self._options.max_total_minutes:g} 分"
            text = f"実行全体の時間の上限（{limit}、経過 {seconds / 60:.1f} 分）に"
            reached = seconds / 60 >= self._options.max_total_minutes
            text += "達しました" if reached else f"、やり直しを {wait / 60:.1f} 分待つと達します"
        else:
            note = "。額が不明な回は 1 回の上限で計算" if self._estimated else ""
            text = (
                f"実行全体の費用の上限（${self._options.max_total_cost_usd:g}、"
                f"使った額 ${self._spent:.2f}{note}）まで、1 回の上限（${cap:g}）の余りがありません"
            )
        return _OverBudget(reason, text)

    def _count_cost(self, cost_usd: float | None) -> None:
        if cost_usd is None:
            self._spent += self._options.call_cost_cap_usd or 0.0
            self._estimated = True
        else:
            self._spent += cost_usd
        if self._hooks.on_spent is not None:
            self._hooks.on_spent(self._spent)

    def _continues(self, result: AgentResult, *, fix: bool) -> bool:
        """失敗ではなく、最後まで進んだ回として扱うか。"""
        if result.status == "success":
            return True
        limited = result.status in ("limit_exceeded", "timeout")
        return limited and self._hooks.continue_after_limit and not fix

    async def _iterate(self, iteration: int) -> _End | None:
        """通常の反復 1 回。続けるなら None。"""
        if self._recorder is not None:
            self._recorder.begin_iteration(iteration)
        call = self._hooks.prepare(iteration)
        while isinstance(call, ApprovalRequest):
            approval = await self._ask_approval(iteration, call)
            if approval is None:
                return self._awaiting_approval()
            call.on_answer(approval)
            call = self._hooks.prepare(iteration)
        if isinstance(call, int):
            return self._stopped_by_prepare(call)
        turn = await self._execute(iteration, call, fix=False)
        if isinstance(turn, _End):
            return turn
        # コミットの後（その回の差分を残す）、停滞判定の前（全部 done にした回を stagnant にしない）
        if self._hooks.finished is not None and self._hooks.finished():
            return await self._fix_and_finish(iteration, turn)
        planned = self._hooks.planned_stop() if self._hooks.planned_stop is not None else None
        if planned is not None:
            print(f"\n{planned}。予定どおり止まります。", flush=True)
            self._print_remaining()
            return _End(0, "max_steps")
        return self._check_progress(turn)

    async def _ask_approval(
        self, iteration: int, request: ApprovalRequest
    ) -> ApprovalAnswer | None:
        """承認の依頼を置き、答えを待つ。期限までに答えが無ければ None。"""
        ask, recorder = self._options.ask, self._recorder
        if ask is None or recorder is None:
            raise ValueError("承認の依頼（ApprovalRequest）には LoopOptions.ask が必要です")
        asked_at = self._clock()
        question = add_question(
            recorder.asks_dir,
            lambda number: approval_question(
                request,
                number,
                iteration=iteration,
                component=recorder.workflow,
                asked_at=asked_at,
                deadline=asked_at + ask.limits.timeout_minutes * 60,
            ),
        )
        hint = ask.question_hint.replace("{run_id}", recorder.run_id)
        hint = hint.replace("{number}", str(question.number))
        self._emit(AgentEvent("question", question.question, {"question": question, "hint": hint}))
        answer = Answer("cancelled")  # 待っている間に止められたとき
        try:
            answer = await self._wait_for_answer(recorder.asks_dir, question)
        finally:
            answer = replace(answer, answered_at=answer.answered_at or self._clock())
            if not close_question(recorder.asks_dir, question.number, answer):
                # 締め切るのと同時に答えが置かれたら、そちらを使う（答えた人には受け付けたと出ている）
                answer = read_answer(recorder.asks_dir, question.number) or answer
            text = describe_answer(question, answer)
            self._emit(AgentEvent("answer", text, {"question": question, "answer": answer}))
            # 人の返事の遅れで作業の時間を減らさない（_over_budget と、質問の期限の両方に効く）
            self._started += self._clock() - asked_at
        return approval_answer(answer)

    async def _wait_for_answer(self, asks_dir: Path, question: Question) -> Answer:
        """答えが置かれるまで待つ。期限が来たら、時間切れの答えを返す（置くのは呼び出し側）。"""
        while True:
            answer = read_answer(asks_dir, question.number)
            if answer is not None:
                return answer
            left = question.deadline - self._clock()
            if left <= 0:
                return Answer("timeout")
            await self._sleep(min(left, WATCH_SECONDS))

    def _emit(self, event: AgentEvent) -> None:
        if self._on_event is not None:
            self._on_event(event)

    async def _execute(
        self, iteration: int, call: IterationCall, *, fix: bool
    ) -> _Turn[PostRun] | _End:
        """1 回分の実行・検証・コミット。中断するなら _End。fix は修正反復。

        エージェントが失敗した回も（やり直しが終わってから）検証とコミットをして中断する。
        """
        if self._last_failure is not None:
            call = replace(call, prompt=f"{call.prompt.rstrip()}\n\n{self._last_failure}")
        result, over = await self._call_until_settled(call, fix=fix)
        post = self._finish_call(result, fix=fix)
        # after_run の後なので反映後の状態を検証する
        checked = self._verify() if self._options.verify else None
        try:
            self._commit(iteration, call, result, checked, fix=fix)
        except GitStepError as exc:
            print(f"\nコミットに失敗しました: {exc}。中断します。", flush=True)
            return _End(1, "commit_failed")
        if not self._continues(result, fix=fix):
            if over is not None:
                print(f"\n{_failure_text(result)}。", flush=True)
                return self._limit_reached(over.text, over.reason)
            print(f"\n{_failure_text(result)}。中断します。", flush=True)
            return _End(1, "agent_failed")
        limited = _failure_text(result) if result.status != "success" else None
        if limited is not None:
            print(f"\n{limited}。前進していれば続けます。", flush=True)
        return _Turn(post, checked, limited)

    async def _call_until_settled(
        self, call: IterationCall, *, fix: bool
    ) -> tuple[AgentResult, _OverBudget | None]:
        """エージェントを呼び、wait なら失敗を待ってやり直す。(最後の結果, やり直しを止めた上限) を返す。"""
        result = await self._call_agent(call, fix=fix)
        if not self._options.wait:
            return result, None
        policy = RetryPolicy()
        retry_call = replace(call, prompt=f"{call.prompt.rstrip()}\n\n{RETRY_NOTE}")
        while result.status != "success":
            failed_at = self._clock()
            decision = policy.decide(result, failed_at)
            if decision.wait is None:
                return result, None
            over = self._over_budget(decision.wait)
            if over is None:
                await self._wait(result, decision, failed_at + decision.wait)
                over = self._over_budget()  # 端末が眠って、予定より長く待つことがある
            if over is not None:
                return result, over
            if self._recorder is not None:
                self._recorder.save_retry(decision.reason, self._clock() - failed_at)
            if self._hooks.before_retry is not None:
                self._hooks.before_retry()
            print("同じ反復をやり直します。", flush=True)
            result = await self._call_agent(retry_call, fix=fix)
        return result, None

    async def _wait(self, result: AgentResult, decision: RetryDecision, until: float) -> None:
        """until（時計の時刻）まで待つ。待っている間は、記録に理由と予定の時刻を残す。"""
        print(
            f"\n{_failure_text(result)}。{REASON_LABELS[decision.reason]}のため、"
            f"{datetime.fromtimestamp(until):%m-%d %H:%M:%S} まで待ってやり直します。",
            flush=True,
        )
        if self._recorder is not None:
            self._recorder.start_waiting(decision.reason, until)
        while (left := until - self._clock()) > 0:
            await self._sleep(min(left, WAIT_STEP_SECONDS))
        if self._recorder is not None:
            self._recorder.stop_waiting()

    async def _call_agent(self, call: IterationCall, *, fix: bool) -> AgentResult:
        """エージェントを 1 回呼び、プロンプトと結果を記録する。"""
        recorder = self._recorder
        channel = None
        if self._options.ask is not None and recorder is not None:
            channel = self._ask_channel(self._options.ask, recorder)
            call = _with_ask_prompts(call, channel)
        if recorder is not None:
            recorder.save_call(
                prompt=call.prompt,
                system_prompt=call.system_prompt,
                component=call.resolved.component,
                alias=call.resolved.alias,
                core=call.resolved.core.name,
                fix_final_verify=fix,
                limits=call.resolved.limits,
            )
        try:
            result = await run_agent(
                call.resolved,
                prompt=call.prompt,
                system_prompt=call.system_prompt,
                workdir=self._workdir,
                access=call.access,
                protected_paths=call.protected_paths,
                on_event=self._on_event,
                log_file=self._log_file,
                run_context=recorder.context() if recorder is not None else None,
                ask=channel,
                answer_schema=call.answer_schema,
                denied_commands=call.denied_commands,
            )
        except (anyio.get_cancelled_exc_class(), KeyboardInterrupt):
            # 使った額は届かない。数えないと、起動し直したときの累計から漏れる
            self._count_cost(None)
            raise
        self._count_cost(result.cost_usd)
        if recorder is not None:
            recorder.save_result(result)
        return result

    def _ask_channel(self, ask: AskOptions, recorder: RunRecorder) -> AskChannel:
        minutes = self._options.max_total_minutes
        return AskChannel(
            recorder.asks_dir,
            ask.limits,
            run_deadline=self._started + minutes * 60 if minutes is not None else None,
            hint=ask.question_hint.replace("{run_id}", recorder.run_id),
        )

    def _finish_call(self, result: AgentResult, *, fix: bool) -> PostRun | None:
        """最後の呼び出しの後の写しと after_run。写しは古いファイルを消さないので、やり直す前には取らない。

        after_run は、最後まで進んだとみなす回（_continues）だけ呼ぶ。修正反復では呼ばない（None）。
        """
        recorder = self._recorder
        if recorder is not None:
            recorder.snapshot("agent")
        post = None
        if not fix and self._continues(result, fix=fix):
            post = self._hooks.after_run(result)
        if recorder is not None:
            recorder.snapshot("after")
        return post

    def _verify(self) -> VerifyResult:
        """検証を走らせ、表示と記録をして、結果を次の反復と終わり方の判定のために覚える。"""
        checked = run_verify(self._options.verify, self._workdir, self._options.verify_timeout)
        print(checked.summary(), flush=True)
        if self._recorder is not None:
            self._recorder.save_verify(checked)
        self._last_failure = failure_prompt(checked)
        self._last_checked = checked
        return checked

    def _commit(
        self,
        iteration: int,
        call: IterationCall,
        result: AgentResult,
        checked: VerifyResult | None,
        *,
        fix: bool,
    ) -> None:
        """commit のとき、その回の差分をコミットする。失敗したら GitStepError。"""
        recorder = self._recorder
        if not self._options.commit or recorder is None:
            return
        titles: Sequence[str] = ()
        if self._hooks.commit_titles is not None:
            directory = recorder.iteration_dir(iteration)
            titles = self._hooks.commit_titles(directory / "before", directory / "after")
        _commit_turn(
            self._workdir, recorder, iteration, call, result, checked, titles=titles, fix=fix
        )

    def _check_progress(self, turn: _Turn[PostRun]) -> _End | None:
        """前進したかを見て、停滞が上限に達したら中断する。続けるなら None。"""
        if self._hooks.made_progress(turn.post):  # type: ignore[arg-type]
            self._stagnant = 0
            return None
        if turn.limited is not None:
            print(f"\n{turn.limited}。前進が無いので中断します。", flush=True)
            return _End(1, "agent_failed")
        self._stagnant += 1
        if self._stagnant < self._options.max_stagnant:
            return None
        print(self._hooks.stagnant_message(self._stagnant), flush=True)
        return _End(1, "stagnant")

    def _stopped_by_prepare(self, code: Literal[0, 1]) -> _End:
        """prepare がエージェントを呼ばずに止めた回。stop.json は、起動時の検証より先に書く。"""
        reason: StopReason = "all_done" if code == 0 else "prepare_stopped"
        if self._recorder is not None:
            self._recorder.save_stop(reason)
        return self._all_done() if code == 0 else _End(code, reason)

    async def _fix_and_finish(self, iteration: int, turn: _Turn[PostRun]) -> _End:
        """全完了の後、その回の検証が失敗していれば修正反復を 1 回回してから終わり方を決める。"""
        if not self._options.fix_final_verify or turn.checked is None or turn.checked.ok:
            return self._all_done()
        if iteration >= self._options.max_iterations:
            print(
                "最後の検証が失敗していますが、"
                f"イテレーション上限（{self._options.max_iterations} 回）に達しているため"
                "修正の反復はしません。",
                flush=True,
            )
            return self._all_done()
        over = self._over_budget()
        if over is not None:
            print(f"最後の検証が失敗していますが、{over.text}。修正の反復はしません。", flush=True)
            return self._all_done()
        number = iteration + 1
        if self._recorder is not None:
            self._recorder.begin_iteration(number)
        print(f"\n=== イテレーション {number}（最後の検証の修正） ===", flush=True)
        assert self._hooks.fix_call is not None  # run_loop が起動前に確かめている
        fixed = await self._execute(number, self._hooks.fix_call(number), fix=True)
        return fixed if isinstance(fixed, _End) else self._all_done()

    def _all_done(self) -> _End:
        """全完了の終わり方。起動時点で全完了なら、require_verify のときだけ検証を 1 回走らせて決める。"""
        if self._options.require_verify and self._last_checked is None:
            self._verify()
        code = all_done_exit_code(self._last_checked, self._options.require_verify)
        return _End(code, "all_done")

    def _limit_reached(self, text: str, reason: StopReason) -> _End:
        """実行全体の上限（回数・費用・時間）に達したときの終わり方。text は何に達したかの説明。"""
        print(f"\n{text}。中断します。", flush=True)
        self._print_remaining()
        return _End(1, reason)

    def _awaiting_approval(self) -> _End:
        """承認の答えが無いまま期限が来たときの終わり方。エージェントは呼んでいない。"""
        print(
            "\n期限までに承認が無かったので、先に進まずに終わります。"
            "起動し直すと、同じ承認から始まります。",
            flush=True,
        )
        self._print_remaining()
        if self._recorder is not None:
            self._recorder.save_stop("awaiting_approval")
        return _End(AWAITING_APPROVAL_EXIT_CODE, "awaiting_approval")

    def _print_remaining(self) -> None:
        remaining = self._hooks.remaining_message() if self._hooks.remaining_message else None
        if remaining:
            print(remaining, flush=True)


def _with_ask_prompts(call: IterationCall, channel: AskChannel) -> IterationCall:
    """質問ツールの案内と、この起動でのこれまでの質問と答えを足す。

    セッションは毎回新しいので、答えは呼び出しのたびに渡し直す（同じ反復の中のやり直しも同じ）。
    """
    system_prompt = f"{(call.system_prompt or '').rstrip()}\n{ask_guidance(channel.limits)}\n"
    history = history_prompt(read_asks(channel.asks_dir))
    prompt = f"{call.prompt.rstrip()}\n\n{history}" if history else call.prompt
    return replace(call, prompt=prompt, system_prompt=system_prompt.lstrip())


def _failure_text(result: AgentResult) -> str:
    return (
        f"エージェントが異常終了しました（status={result.status} reason={result.terminal_reason}）"
    )


def all_done_exit_code(checked: VerifyResult | None, require_verify: bool) -> int:
    """全完了のときの終了コード。最後の検証が失敗していれば警告を出し、require_verify なら 1。"""
    if checked is None or checked.ok:
        return 0
    failed = checked.failed
    assert failed is not None
    message = f"警告: 最後の検証が失敗したまま全タスクが完了しました（{failed.command} — {failed.status_text()}）。"
    if require_verify:
        message += "--require-verify のため終了コードは 1 です。"
    print(message, flush=True)
    return 1 if require_verify else 0


def _commit_turn(
    workdir: Path,
    recorder: RunRecorder,
    iteration: int,
    call: IterationCall,
    result: AgentResult,
    checked: VerifyResult | None,
    *,
    titles: Sequence[str] = (),
    fix: bool = False,
) -> None:
    """今回の差分をコミットし、commit.json に残す。titles は件名と本文に載せる（無ければ outcome を件名に）。

    fix（最後の検証の修正反復）なら件名に「最後の検証の修正」と足し、トレーラ `Fix-Final-Verify: yes` を付ける。
    """
    outcome = "violation" if result.violations else result.status
    message = build_message(
        recorder.workflow,
        iteration,
        f"最後の検証の修正 {outcome}" if fix else outcome,
        {
            "Run-Id": recorder.run_id,
            "Iteration": iteration,
            "Component": call.resolved.component,
            "Model": result.model or call.resolved.alias,
            "Outcome": outcome,
            "Verify": checked.trailer() if checked is not None else None,
            "Fix-Final-Verify": "yes" if fix else None,
        },
        titles=titles,
    )
    info = commit_iteration(workdir, message, recorder.state_files)
    recorder.save_commit(info)
    if info is None:
        print("コミット: 差分なし", flush=True)
    else:
        print(f"コミット: {info['hash'][:8]} {info['subject']}", flush=True)
