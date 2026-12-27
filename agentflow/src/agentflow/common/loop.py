"""反復ワークフローの実行と中断条件を共通化する。"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Generic, Literal, NamedTuple, TypeVar

import anyio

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
from agentflow.common.run import print_event, run_agent
from agentflow.common.run_record import RunRecorder, StopReason
from agentflow.common.verify import VERIFY_TIMEOUT_SECONDS, VerifyResult, failure_prompt, run_verify

PostRun = TypeVar("PostRun")


@dataclass(frozen=True)
class IterationCall:
    """今回のエージェント呼び出しに必要な情報。"""

    resolved: Resolved
    prompt: str
    system_prompt: str | None
    access: Access
    protected_paths: tuple[Path, ...] = ()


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
    額が分からない回は、1 回の上限まで使ったと数える。
    """

    call_cost_cap_usd: float | None = None
    """1 回の呼び出しの費用の上限（USD）。使いうるコンポーネントの中で一番大きい値。

    次がどのコンポーネントかは prepare の前には分からないので、起動時に決める（Core.call_cost_cap()）。
    """

    max_total_minutes: float | None = None
    """`--max-total-minutes`。実行全体の時間の上限（分）。

    次の反復の記録を始める前に、起動からの時間が達していれば、stop_reason=max_minutes で止める。
    動いている呼び出しは途中で止めない。時計の時刻で測るので、端末が眠っていた間も入る。
    """

    def __post_init__(self) -> None:
        if self.require_verify and not self.verify:
            raise ValueError("require_verify=True には verify が必要です")
        if self.fix_final_verify and not self.verify:
            raise ValueError("fix_final_verify=True には verify が必要です")
        if self.max_total_cost_usd is not None:
            if self.call_cost_cap_usd is None:
                raise ValueError("max_total_cost_usd には call_cost_cap_usd が必要です")
            if self.call_cost_cap_usd > self.max_total_cost_usd:
                raise ValueError("max_total_cost_usd が call_cost_cap_usd より小さいです")


@dataclass(frozen=True)
class LoopHooks(Generic[PostRun]):
    """反復について、ワークフローが渡す処理と文。"""

    prepare: Callable[[int], IterationCall | Literal[0, 1]]
    """1 始まりの回数を受け取り、その回の IterationCall を返す。

    終了するときは、表示を済ませて 0（完了）か 1（中断）を返す。その回は stop.json に理由を残す。
    """

    after_run: Callable[[AgentResult], PostRun]
    """エージェントが成功した回だけ呼ぶ。戻り値は made_progress に渡す。"""

    made_progress: Callable[[PostRun], bool]
    """その回に前進したか。"""

    stagnant_message: Callable[[int], str]
    """停滞で中断するときに出す文。前進しなかった連続回数を受け取る。"""

    finished: Callable[[], bool] | None = None
    """成功した回のコミットの後に呼び、真なら表示を済ませた扱いで全完了（all_done）にする。

    これで上限の回に最後のタスクを終えても max_iterations にならず、確かめるだけの反復も作らない。
    """

    commit_titles: Callable[[Path, Path], Sequence[str]] | None = None
    """その回の state の写し before/ と after/ のディレクトリから、その回に終わったものの名前を返す。

    コミットの件名と本文に載せる。空か省略なら outcome を件名にする。
    """

    remaining_message: Callable[[], str | None] | None = None
    """上限（max_iterations・max_cost・max_minutes）で止まるときに呼ぶ。

    返した文（残りの量や再開の方法）を、上限の表示の次の行に出す。None なら上限の表示だけにする。
    """

    fix_call: Callable[[int], IterationCall] | None = None
    """修正反復（LoopOptions.fix_final_verify）の番号を受け取り、その IterationCall を返す。

    この反復で書き換えさせないファイルは、返す IterationCall の protected_paths に入れておく。
    """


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
) -> int:
    """各回の準備・実行・前進判定を順に行い、終了コードを返す（0 = 完了、1 = 中断）。

    options（起動する人が選ぶもの）と hooks（ワークフローが渡す処理）の項目ごとの説明は、それぞれの定義にある。

    1 回の順序: state の写し（before/）→ prepare → プロンプトの保存 → run_agent →
    結果の保存・写し（agent/）→ 成功なら after_run → 写し（after/）→ 検証（verify のとき）→
    コミット（commit のとき）→ 異常終了なら中断 → 完了判定（finished）→ 前進判定。
    recorder を渡すと、起動から終了までを実行ディレクトリに記録する（common/run_record.py）。
    渡さなければ記録はせず、写しや保存の手順も飛ばす。
    """
    if options.fix_final_verify and hooks.fix_call is None:
        raise ValueError("fix_final_verify=True には fix_call が必要です")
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
    )
    if recorder is None:
        return (await loop.run()).code

    totals = {
        "max_total_cost_usd": options.max_total_cost_usd,
        "max_total_minutes": options.max_total_minutes,
    }
    recorder.start(
        max_iterations=options.max_iterations,
        max_stagnant=options.max_stagnant,
        **{name: value for name, value in totals.items() if value is not None},
    )
    outcome: tuple[int | None, StopReason, str | None] = (None, "error", None)
    try:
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


def _clock() -> float:
    """時計の時刻（秒）。"""
    return time.time()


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
    ) -> None:
        self._workdir = workdir
        self._options = options
        self._hooks = hooks
        self._on_event = on_event
        self._log_file = log_file
        self._recorder = recorder
        self._stagnant = 0  # 前進しなかった連続回数
        self._last_failure: str | None = None  # 直前の検証の失敗（次のプロンプトに足す）
        self._last_checked: VerifyResult | None = None  # この起動で最後に走らせた検証
        self._budget = Budget(options.max_total_cost_usd, options.max_total_minutes)
        self._started = 0.0  # run() を始めた時刻
        self._spent = 0.0  # 使った額。分からない回は 1 回の上限で数える
        self._estimated = False  # _spent に、1 回の上限で数えた回があるか

    async def run(self) -> _End:
        """終わり方が決まるまで反復する。"""
        self._started = _clock()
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

    def _over_budget(self) -> _OverBudget | None:
        """次の呼び出しを始めると実行全体の上限に当たるなら、その理由。"""
        cap = self._options.call_cost_cap_usd or 0.0
        seconds = _clock() - self._started
        reason = self._budget.exceeded(cost_usd=self._spent, seconds=seconds, next_cost_usd=cap)
        if reason is None:
            return None
        if reason == "max_minutes":
            limit = f"{self._options.max_total_minutes:g} 分"
            text = f"実行全体の時間の上限（{limit}、経過 {seconds / 60:.1f} 分）に達しました"
        else:
            note = "。額が不明な回は 1 回の上限で計算" if self._estimated else ""
            text = (
                f"実行全体の費用の上限（${self._options.max_total_cost_usd:g}、"
                f"使った額 ${self._spent:.2f}{note}）まで、1 回の上限（${cap:g}）の余りがありません"
            )
        return _OverBudget(reason, text)

    def _count_cost(self, result: AgentResult) -> None:
        if result.cost_usd is None:
            self._spent += self._options.call_cost_cap_usd or 0.0
            self._estimated = True
        else:
            self._spent += result.cost_usd

    async def _iterate(self, iteration: int) -> _End | None:
        """通常の反復 1 回。続けるなら None。"""
        if self._recorder is not None:
            self._recorder.begin_iteration(iteration)
        call = self._hooks.prepare(iteration)
        if isinstance(call, int):
            return self._stopped_by_prepare(call)
        turn = await self._execute(iteration, call, fix=False)
        if isinstance(turn, _End):
            return turn
        # コミットの後（その回の差分を残す）、停滞判定の前（全部 done にした回を stagnant にしない）
        if self._hooks.finished is not None and self._hooks.finished():
            return await self._fix_and_finish(iteration, turn)
        return self._check_progress(turn)

    async def _execute(
        self, iteration: int, call: IterationCall, *, fix: bool
    ) -> _Turn[PostRun] | _End:
        """1 回分の実行・検証・コミット。中断するなら _End。fix は修正反復。

        エージェントが失敗した回も、検証とコミットをしてから中断する。
        """
        if self._last_failure is not None:
            call = replace(call, prompt=f"{call.prompt.rstrip()}\n\n{self._last_failure}")
        result, post = await self._call_agent(call, fix=fix)
        # after_run の後なので反映後の状態を検証する
        checked = self._verify() if self._options.verify else None
        try:
            self._commit(iteration, call, result, checked, fix=fix)
        except GitStepError as exc:
            print(f"\nコミットに失敗しました: {exc}。中断します。", flush=True)
            return _End(1, "commit_failed")
        if result.status != "success":
            print(
                f"\nエージェントが異常終了しました（status={result.status} "
                f"reason={result.terminal_reason}）。中断します。",
                flush=True,
            )
            return _End(1, "agent_failed")
        return _Turn(post, checked)

    async def _call_agent(
        self, call: IterationCall, *, fix: bool
    ) -> tuple[AgentResult, PostRun | None]:
        """エージェントを呼んで記録する。(結果, after_run の戻り値) を返す。

        after_run は成功した回だけ呼ぶ。修正反復では呼ばない（None）。
        """
        recorder = self._recorder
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
        )
        self._count_cost(result)
        if recorder is not None:
            recorder.save_result(result)
            recorder.snapshot("agent")
        post = self._hooks.after_run(result) if result.status == "success" and not fix else None
        if recorder is not None:
            recorder.snapshot("after")
        return result, post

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
        remaining = self._hooks.remaining_message() if self._hooks.remaining_message else None
        if remaining:
            print(remaining, flush=True)
        return _End(1, reason)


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
