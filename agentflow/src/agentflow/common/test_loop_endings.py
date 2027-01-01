"""run_loop() の終わり方ごとに、画面・終了コード・記録・呼び出し回数をまとめて固定する。

`loop.py` の整理で振る舞いが変わっていないことを確かめるためのテスト。期待値が変わるなら、振る舞いの変更として扱う。
1 つの性質だけを見るテストは test_loop.py に置く。
"""

import asyncio
import json
import re
import shlex
import sys
from dataclasses import dataclass, replace

import pytest

from agentflow.common import loop as loop_module
from agentflow.common.ask import (
    ApprovalAnswer,
    ApprovalRequest,
    AskOptions,
    read_asks,
    submit_answer,
)
from agentflow.common.fake_core import FakeStep
from agentflow.common.interface import AgentResult
from agentflow.common.loop import RETRY_NOTE
from agentflow.common.run import print_event
from agentflow.common.run_record import read_events
from agentflow.common.test_git_step import git
from agentflow.common.test_loop import (
    ALWAYS_FAIL,
    ALWAYS_PASS,
    FAIL_UNLESS_FIXED,
    _py,
    fix_setup,
    loop_setup,  # noqa: F401  # フィクスチャ
    make_commit_setup,
    read_meta,
    run_commit_loop,
    run_test_loop,
)

# --- 記録のファイル（state.json は写し、空のディレクトリは末尾に / を付ける） ---
BEFORE = {"before/state.json"}
CALLED = BEFORE | {"prompt.md", "system_prompt.md"}
RETURNED = CALLED | {"result.json", "agent/state.json"}
RAN = RETURNED | {"after/state.json"}
VERIFY = {"verify.json", "verify.log"}
COMMIT = {"commit.json"}
STOP = {"stop.json"}

# --- 画面に出る検証の行 ---
UNFIXED = (
    "検証: fail（<python> -c 'import os, sys; ok = os.path.exists('\"'\"'fixed.txt'\"'\"');"
    " print('\"'\"'ok'\"'\"' if ok else '\"'\"'boom'\"'\"'); sys.exit(0 if ok else 1)'"
    " — 終了コード 1）\n"
)
LINT_COMMAND = "<python> -c 'import sys; print('\"'\"'lint error'\"'\"'); sys.exit(3)'"
LINT_ERROR = f"検証: fail（{LINT_COMMAND} — 終了コード 3）\n"
LINT_WARNING = (
    f"警告: 最後の検証が失敗したまま全タスクが完了しました（{LINT_COMMAND} — 終了コード 3）。"
)
PASS = "検証: pass（1 コマンド、<秒> 秒）\n"


@dataclass(frozen=True)
class Ending:
    out: str
    code: int | type[BaseException]
    meta: dict
    files: dict[str, set[str]]  # 反復の番号 → できたファイル
    calls: int  # エージェントを呼んだ回数


def ending(out, code, stop_reason, *, files, calls, error=None, limits=(5, 2), totals=None):
    """期待値。最初と最後の「実行 ID」の行は、ここで足す。"""
    exit_code = code if isinstance(code, int) else None
    return Ending(
        out="実行 ID: <run_id>（記録: <run_dir>）\n"
        + out
        + f"実行 ID: <run_id> 終了（exit_code={exit_code} stop_reason={stop_reason}）\n",
        code=code,
        meta={
            "exit_code": exit_code,
            "stop_reason": stop_reason,
            "error": error,
            "limits": {"max_iterations": limits[0], "max_stagnant": limits[1], **(totals or {})},
        },
        files=files,
        calls=calls,
    )


def mask(text, recorder):
    """実行のたびに変わる 5 つ（パス・実行 ID・Python のパス・秒数・ハッシュ）だけを置き換える。"""
    text = text.replace(str(recorder.run_dir), "<run_dir>").replace(recorder.run_id, "<run_id>")
    # 検証のコマンドは shlex.join で作る。Windows のパスは \ を含むので、引用符が付く
    text = text.replace(shlex.quote(sys.executable), "<python>")
    text = re.sub(r"(?<= コマンド、)\d+\.\d(?= 秒）)", "<秒>", text)
    return re.sub(r"(?m)^コミット: [0-9a-f]{8} ", "コミット: <hash> ", text)


def recorded_files(recorder):
    found = {}
    for directory in (recorder.run_dir / "iterations").iterdir():
        found[directory.name] = {
            path.relative_to(directory).as_posix() + ("/" if path.is_dir() else "")
            for path in directory.rglob("*")
            if path.is_file() or not any(path.iterdir())
        }
    return found


def say(name, value=None):
    """呼ばれたことを画面に出して value を返す（例外なら投げる）コールバック。"""

    def callback(*_):
        print(name)
        if isinstance(value, BaseException):
            raise value
        return value

    return callback


def step(name="agent", **options):
    """進捗を 1 行出し、コミットする差分を作る手順。"""
    return FakeStep(writes={f"{name}.txt": name}, events=[("text", name)], **options)


class Loop:
    """state.json のある一時リポジトリで run_loop() を動かし、終わり方を集める。"""

    def __init__(self, tmp_path, capsys, setup):
        self.core, self.call, self._fix_call, _ = fix_setup(tmp_path, setup)
        self.workdir, self.recorder = make_commit_setup(tmp_path)
        self.state = self.workdir / "state.json"
        self.state.write_text("0", encoding="utf-8")
        self.capsys = capsys
        self.now = 1000.0  # 進めた分だけ過ぎる時計
        self.naps = []  # sleep した秒数。sleep は、眠らずに時計だけを進める

    async def sleep(self, seconds):
        self.naps.append(seconds)
        self.now += seconds

    def prepare(self, iteration):
        print(f"prepare {iteration}")
        return self.call

    def prepare_then(self, code):
        """2 回目の prepare で code を返して止める。"""

        def prepare(iteration):
            call = self.prepare(iteration)
            return call if iteration == 1 else code

        return prepare

    def fix_call(self, number):
        print(f"fix_call {number}")
        return self._fix_call(number)

    def run(self, *steps, prepare=None, commit=False, **overrides):
        self.core.steps.extend(steps)
        options = {
            "after_run": say("after_run"),
            "made_progress": say("made_progress", True),
            "on_event": print_event,
            "clock": lambda: self.now,
            "sleep": self.sleep,
            **overrides,
        }
        prepare = prepare or self.prepare
        try:
            if commit:
                code = run_commit_loop(self.workdir, self.recorder, prepare, **options)
            else:
                log_file = self.recorder.run_dir.parent.parent / "agent.jsonl"
                code = run_test_loop(
                    self.workdir, prepare, recorder=self.recorder, log_file=log_file, **options
                )
        except (Exception, KeyboardInterrupt, asyncio.CancelledError) as exc:
            code = type(exc)
        meta = read_meta(self.recorder)
        return Ending(
            out=mask(self.capsys.readouterr().out, self.recorder),
            code=code,
            meta={key: meta[key] for key in ("exit_code", "stop_reason", "error", "limits")},
            files=recorded_files(self.recorder),
            calls=len(self.core.requests),
        )

    def break_commits(self):
        git(self.workdir, "config", "commit.gpgsign", "true")
        git(self.workdir, "config", "gpg.program", "false")


@pytest.fixture
def loop(tmp_path, capsys, loop_setup):  # noqa: F811
    return Loop(tmp_path, capsys, loop_setup)


# --- all_done ---


def test_all_done_with_verify_commit_and_fix(loop):
    actual = loop.run(
        step(),
        step("fixed"),
        commit=True,
        finished=say("finished", True),
        verify=(FAIL_UNLESS_FIXED,),
        require_verify=True,
        fix_final_verify=loop.fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + UNFIXED + "コミット: <hash> dogfood(test_loop): iter 1 success\n"
        "finished\n"
        "\n=== イテレーション 2（最後の検証の修正） ===\n"
        "fix_call 2\n"
        "  agent: fixed\n"
        + PASS
        + "コミット: <hash> dogfood(test_loop): iter 2 最後の検証の修正 success\n",
        0,
        "all_done",
        files={"01": RAN | VERIFY | COMMIT, "02": RAN | VERIFY | COMMIT},
        calls=2,
    )


def test_all_done_on_last_iteration_skips_fix(loop):
    actual = loop.run(
        step(),
        max_iterations=1,
        commit=True,
        finished=say("finished", True),
        verify=(ALWAYS_FAIL,),
        require_verify=True,
        fix_final_verify=loop.fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "コミット: <hash> dogfood(test_loop): iter 1 success\n"
        "finished\n"
        "最後の検証が失敗していますが、イテレーション上限（1 回）に達しているため"
        "修正の反復はしません。\n"
        + LINT_WARNING
        + "--require-verify のため終了コードは 1 です。\n",
        1,
        "all_done",
        files={"01": RAN | VERIFY | COMMIT},
        calls=1,
        limits=(1, 2),
    )


def test_all_done_at_start_writes_stop_before_verify(loop):
    """検証コマンドの側で stop.json があるかを見る。検証の結果は反復 1 に残る。"""
    stop_file = str(loop.recorder.iteration_dir(1) / "stop.json")
    actual = loop.run(
        prepare=say("prepare", 0),
        verify=(_py(f"import os, sys; sys.exit(0 if os.path.exists({stop_file!r}) else 1)"),),
        require_verify=True,
    )

    assert actual == ending(
        "prepare\n" + PASS,
        0,
        "all_done",
        files={"01": BEFORE | STOP | VERIFY},
        calls=0,
    )


def test_all_done_in_second_prepare_reuses_last_verify(loop):
    """この起動で検証していれば、prepare が 0 を返しても検証し直さず、修正反復もしない。"""
    actual = loop.run(
        step(),
        prepare=loop.prepare_then(0),
        verify=(ALWAYS_FAIL,),
        require_verify=True,
        fix_final_verify=loop.fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "made_progress\n"
        "prepare 2\n" + LINT_WARNING + "--require-verify のため終了コードは 1 です。\n",
        1,
        "all_done",
        files={"01": RAN | VERIFY, "02": BEFORE | STOP},
        calls=1,
    )


# --- prepare_stopped ---


def test_prepare_stopped_in_second_iteration_does_not_verify(loop):
    actual = loop.run(
        step(), prepare=loop.prepare_then(1), verify=(ALWAYS_PASS,), require_verify=True
    )

    assert actual == ending(
        "prepare 1\n  agent: agent\nafter_run\n" + PASS + "made_progress\nprepare 2\n",
        1,
        "prepare_stopped",
        files={"01": RAN | VERIFY, "02": BEFORE | STOP},
        calls=1,
    )


def test_prepare_stopped_at_start_does_not_verify(loop):
    actual = loop.run(prepare=say("prepare", 1), verify=(ALWAYS_FAIL,), require_verify=True)

    assert actual == ending("prepare\n", 1, "prepare_stopped", files={"01": BEFORE | STOP}, calls=0)


# --- agent_failed ---

FAILED = AgentResult(status="failed", terminal_reason="error")


def test_agent_failed_after_verify_and_commit(loop):
    actual = loop.run(
        step(result=FAILED),
        commit=True,
        finished=say("finished", True),
        verify=(ALWAYS_FAIL,),
        require_verify=True,
        fix_final_verify=loop.fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n" + LINT_ERROR + "コミット: <hash> dogfood(test_loop): iter 1 failed\n"
        "\nエージェントが異常終了しました（status=failed reason=error）。中断します。\n",
        1,
        "agent_failed",
        files={"01": RAN | VERIFY | COMMIT},
        calls=1,
    )


def test_agent_failed_in_fix_iteration(loop):
    actual = loop.run(
        step(),
        step("fix", result=FAILED),
        commit=True,
        finished=say("finished", True),
        verify=(ALWAYS_FAIL,),
        require_verify=True,
        fix_final_verify=loop.fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "コミット: <hash> dogfood(test_loop): iter 1 success\n"
        "finished\n"
        "\n=== イテレーション 2（最後の検証の修正） ===\n"
        "fix_call 2\n"
        "  agent: fix\n"
        + LINT_ERROR
        + "コミット: <hash> dogfood(test_loop): iter 2 最後の検証の修正 failed\n"
        "\nエージェントが異常終了しました（status=failed reason=error）。中断します。\n",
        1,
        "agent_failed",
        files={"01": RAN | VERIFY | COMMIT, "02": RAN | VERIFY | COMMIT},
        calls=2,
    )


# --- stagnant / max_iterations ---


def test_stagnant_while_verify_keeps_failing(loop):
    actual = loop.run(
        step(),
        step(),
        made_progress=say("made_progress", False),
        finished=say("finished", False),
        verify=(ALWAYS_FAIL,),
        require_verify=True,
        fix_final_verify=loop.fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "finished\n"
        "made_progress\n"
        "prepare 2\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "finished\n"
        "made_progress\n"
        "\n2 回連続で停滞しました。\n",
        1,
        "stagnant",
        files={"01": RAN | VERIFY, "02": RAN | VERIFY},
        calls=2,
    )


def test_max_iterations_with_failed_verify_has_no_warning(loop):
    actual = loop.run(
        step(),
        step(),
        max_iterations=2,
        finished=say("finished", False),
        verify=(ALWAYS_FAIL,),
        require_verify=True,
        fix_final_verify=loop.fix_call,
        remaining_message=say("remaining_message", "残り 1 件"),
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "finished\n"
        "made_progress\n"
        "prepare 2\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "finished\n"
        "made_progress\n"
        "\nイテレーション上限（2 回）に達しました。中断します。\n"
        "remaining_message\n"
        "残り 1 件\n",
        1,
        "max_iterations",
        files={"01": RAN | VERIFY, "02": RAN | VERIFY},
        calls=2,
        limits=(2, 2),
    )


# --- max_steps（予定の区切り） ---


def test_planned_stop_on_the_last_iteration_is_a_normal_end(loop):
    """上限の回・停滞の上限の回でも、完了ではない正常な終わりになる。"""
    actual = loop.run(
        step(),
        max_iterations=1,
        max_stagnant=1,
        commit=True,
        finished=say("finished", False),
        planned_stop=say("planned_stop", "1 件を終えました"),
        made_progress=say("made_progress", False),
        remaining_message=say("remaining_message", "続きから: x"),
        verify=(ALWAYS_PASS,),
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + PASS + "コミット: <hash> dogfood(test_loop): iter 1 success\n"
        "finished\n"
        "planned_stop\n"
        "\n1 件を終えました。予定どおり止まります。\n"
        "remaining_message\n"
        "続きから: x\n",
        0,
        "max_steps",
        files={"01": RAN | VERIFY | COMMIT},
        calls=1,
        limits=(1, 1),
    )


def test_planned_stop_is_not_asked_when_all_done(loop):
    actual = loop.run(
        step(), step(), finished=iter([False, True]).__next__, planned_stop=say("planned_stop")
    )
    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (0, "all_done", 2)
    assert actual.out.count("planned_stop") == 1


# --- max_cost / max_minutes ---


def paid(cost, name="agent"):
    return step(name, result=AgentResult(status="success", cost_usd=cost))


@pytest.fixture
def clock(loop):
    """advance(分) は、時計を進める関数（手順の action に渡す）を返す。"""

    def advance(minutes):
        def action(_):
            loop.now += minutes * 60

        return action

    return advance


COST = {"max_total_cost_usd": 10.0, "call_cost_cap_usd": 5.0}


def test_max_cost_stops_before_the_next_iteration(loop):
    """ちょうど上限になる回は始め、超えうる回は記録も prepare もしない。"""
    actual = loop.run(
        paid(5.0),
        paid(0.5),
        finished=say("finished", False),
        remaining_message=say("remaining_message", "残り 1 件"),
        **COST,
    )

    turn = "  agent: agent\nafter_run\nfinished\nmade_progress\n"
    assert actual == ending(
        "prepare 1\n"
        + turn
        + "prepare 2\n"
        + turn
        + "\n実行全体の費用の上限（$10、使った額 $5.50）"
        "まで、1 回の上限（$5）の余りがありません。中断します。\n"
        "remaining_message\n"
        "残り 1 件\n",
        1,
        "max_cost",
        files={"01": RAN, "02": RAN},
        calls=2,
        totals={"max_total_cost_usd": 10.0},
    )


def test_unknown_cost_counts_as_the_cap(loop):
    actual = loop.run(paid(None), paid(None), **COST)

    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (1, "max_cost", 2)
    assert "使った額 $10.00。額が不明な回は 1 回の上限で計算）" in actual.out


def test_max_minutes_stops_before_the_next_iteration(loop, clock):
    actual = loop.run(
        step(action=clock(29)),
        step(action=clock(1)),
        max_total_minutes=30,
        remaining_message=say("remaining_message", "残り 1 件"),
    )

    turn = "  agent: agent\nafter_run\nmade_progress\n"
    assert actual == ending(
        "prepare 1\n"
        + turn
        + "prepare 2\n"
        + turn
        + "\n実行全体の時間の上限（30 分、経過 30.0 分）"
        "に達しました。中断します。\n"
        "remaining_message\n"
        "残り 1 件\n",
        1,
        "max_minutes",
        files={"01": RAN, "02": RAN},
        calls=2,
        totals={"max_total_minutes": 30},
    )


def test_all_done_wins_over_the_totals(loop, clock):
    """最後のタスクで上限に達しても、全完了なら all_done。"""
    actual = loop.run(
        step(result=AgentResult(status="success", cost_usd=9.0), action=clock(60)),
        finished=say("finished", True),
        max_total_minutes=30,
        **COST,
    )

    assert (actual.code, actual.meta["stop_reason"]) == (0, "all_done")
    assert "上限" not in actual.out


@pytest.mark.parametrize(
    ("minutes", "cost", "why"),
    [
        (
            0,
            6.0,
            "実行全体の費用の上限（$10、使った額 $6.00）まで、1 回の上限（$5）の余りがありません",
        ),
        (30, 1.0, "実行全体の時間の上限（30 分、経過 30.0 分）に達しました"),
    ],
    ids=["cost", "minutes"],
)
def test_totals_skip_the_fix_iteration(loop, clock, minutes, cost, why):
    actual = loop.run(
        step(result=AgentResult(status="success", cost_usd=cost), action=clock(minutes)),
        finished=say("finished", True),
        verify=(ALWAYS_FAIL,),
        fix_final_verify=loop.fix_call,
        max_total_minutes=30,
        **COST,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "finished\n"
        f"最後の検証が失敗していますが、{why}。修正の反復はしません。\n" + LINT_WARNING + "\n",
        0,
        "all_done",
        files={"01": RAN | VERIFY},
        calls=1,
        totals={"max_total_cost_usd": 10.0, "max_total_minutes": 30},
    )


# --- commit_failed ---


def hide_git_error(actual):
    """Git の版で変わるエラーの文だけを置き換える。"""
    out = re.sub(r"(?s)(\nコミットに失敗しました: ).+?(。中断します。\n)", r"\1<git>\2", actual.out)
    return replace(actual, out=out)


def test_commit_failed(loop):
    loop.break_commits()
    actual = loop.run(
        step(),
        commit=True,
        commit_titles=say("commit_titles", ()),
        finished=say("finished", True),
        verify=(ALWAYS_PASS,),
    )

    assert hide_git_error(actual) == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + PASS + "commit_titles\n"
        "\nコミットに失敗しました: <git>。中断します。\n",
        1,
        "commit_failed",
        files={"01": RAN | VERIFY},
        calls=1,
    )


def test_commit_failed_in_fix_iteration(loop):
    def fix_call(number):
        loop.break_commits()
        return loop.fix_call(number)

    actual = loop.run(
        step(),
        step("fixed"),
        commit=True,
        finished=say("finished", True),
        verify=(FAIL_UNLESS_FIXED,),
        fix_final_verify=fix_call,
    )

    assert hide_git_error(actual) == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + UNFIXED + "コミット: <hash> dogfood(test_loop): iter 1 success\n"
        "finished\n"
        "\n=== イテレーション 2（最後の検証の修正） ===\n"
        "fix_call 2\n"
        "  agent: fixed\n" + PASS + "\nコミットに失敗しました: <git>。中断します。\n",
        1,
        "commit_failed",
        files={"01": RAN | VERIFY | COMMIT, "02": RAN | VERIFY},
        calls=2,
    )


# --- cancelled ---


def cancel_task(_):
    """外からのキャンセルの代わりに、実行中のタスクを取り消す（次の await で届く）。"""
    asyncio.current_task().cancel()


INTERRUPTIONS = pytest.mark.parametrize(
    ("interruption", "exc_type"),
    [
        ({"action": cancel_task, "delay": 60}, asyncio.CancelledError),
        ({"raise_exc": KeyboardInterrupt()}, KeyboardInterrupt),
    ],
    ids=["cancel", "ctrl-c"],
)


@INTERRUPTIONS
def test_cancelled(loop, interruption, exc_type):
    actual = loop.run(step(**interruption), commit=True, verify=(ALWAYS_PASS,))

    assert actual == ending(
        "prepare 1\n  agent: agent\n",
        exc_type,
        "cancelled",
        files={"01": CALLED},
        calls=1,
    )


@INTERRUPTIONS
@pytest.mark.parametrize(("limits", "spent"), [(COST, [0.5, 5.5]), ({}, [0.5, 0.5])])
def test_cancelled_call_counts_as_the_cap(loop, interruption, exc_type, limits, spent):
    """止めた回の額は届かないので、上限があれば 1 回の上限で数えて、次の起動に渡す。"""
    seen = []
    actual = loop.run(paid(0.5), step(**interruption), on_spent=seen.append, **limits)

    assert (actual.code, actual.meta["stop_reason"]) == (exc_type, "cancelled")
    assert seen == spent


@INTERRUPTIONS
def test_cancelled_in_fix_iteration(loop, interruption, exc_type):
    actual = loop.run(
        step(),
        step("fix", **interruption),
        finished=say("finished", True),
        verify=(ALWAYS_FAIL,),
        fix_final_verify=loop.fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + LINT_ERROR + "finished\n"
        "\n=== イテレーション 2（最後の検証の修正） ===\n"
        "fix_call 2\n"
        "  agent: fix\n",
        exc_type,
        "cancelled",
        files={"01": RAN | VERIFY, "02": CALLED},
        calls=2,
    )


# --- error ---

COMMITTED = PASS + "コミット: <hash> dogfood(test_loop): iter 1 success\n"


@pytest.mark.parametrize(
    ("callback", "out", "files", "calls"),
    [
        ("prepare", "prepare\n", BEFORE, 0),
        ("after_run", "prepare 1\n  agent: agent\nafter_run\n", RETURNED, 1),
        (
            "finished",
            "prepare 1\n  agent: agent\nafter_run\n" + COMMITTED + "finished\n",
            RAN | VERIFY | COMMIT,
            1,
        ),
    ],
    ids=["prepare", "after_run", "finished"],
)
def test_error_in_callback(loop, callback, out, files, calls):
    actual = loop.run(
        step(),
        commit=True,
        verify=(ALWAYS_PASS,),
        **{callback: say(callback, RuntimeError("boom"))},
    )

    assert actual == ending(
        out,
        RuntimeError,
        "error",
        files={"01": files},
        calls=calls,
        error="RuntimeError: boom",
    )


# --- 順番 ---


def test_callback_order(tmp_path, loop):
    """検証は別プロセスなので、全員が同じファイルに書いて順番を記録する。"""
    order = tmp_path / "order.txt"

    def note(name, value=None):
        def callback(*_):
            with order.open("a", encoding="utf-8") as f:
                f.write(f"{name}\n")
            return value() if callable(value) else value

        return callback

    finishes = iter([False, True])
    actual = loop.run(
        step(action=note("agent")),
        step(action=note("agent")),
        prepare=note("prepare", loop.call),
        commit=True,
        after_run=note("after_run"),
        verify=(_py(f"open({str(order)!r}, 'a').write('verify\\n')"),),
        commit_titles=note("commit_titles", ()),
        finished=note("finished", lambda: next(finishes)),
        made_progress=note("made_progress", True),
    )

    assert (actual.code, actual.meta["stop_reason"]) == (0, "all_done")
    once = ["prepare", "agent", "after_run", "verify", "commit_titles", "finished"]
    assert order.read_text(encoding="utf-8").split() == [*once, "made_progress", *once]


def test_fix_call_runs_after_snapshot_and_heading(loop):
    """fix_call が state を消しても before/ には残り、画面では見出しの次に出る。"""

    def fix_call(number):
        loop.state.unlink()
        return loop.fix_call(number)

    actual = loop.run(
        step(),
        step("fixed"),
        finished=say("finished", True),
        verify=(FAIL_UNLESS_FIXED,),
        fix_final_verify=fix_call,
    )

    assert actual == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "after_run\n" + UNFIXED + "finished\n"
        "\n=== イテレーション 2（最後の検証の修正） ===\n"
        "fix_call 2\n"
        "  agent: fixed\n" + PASS,
        0,
        "all_done",
        files={"01": RAN | VERIFY, "02": CALLED | VERIFY | {"result.json", "agent/", "after/"}},
        calls=2,
    )


def test_fix_prompt_is_recorded_with_verify_failure(loop):
    loop.run(
        step(),
        step("fix"),
        finished=say("finished", True),
        verify=(ALWAYS_FAIL,),
        fix_final_verify=loop.fix_call,
    )

    directory = loop.recorder.iteration_dir(2)
    recorded = (directory / "prompt.md").read_text(encoding="utf-8")
    assert mask(recorded, loop.recorder) == (
        "fix\n\n"
        "前回の検証結果（失敗）:\n"
        "前回の実行の後で、アプリが次の検証コマンドを実行して失敗しました。"
        "原因が作業ディレクトリ内のファイルにあるなら、今回の作業で直してください。\n"
        f"コマンド: {LINT_COMMAND}（終了コード 3）\n"
        "出力の末尾:\n"
        "---\n"
        "lint error\n"
        "---"
    )
    assert loop.core.requests[1].prompt == recorded
    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    assert result["fix_final_verify"] is True


# --- やり直し（wait） ---

WAITING = {"wait": True, "max_total_minutes": 300}
RETRIED = {"retries.jsonl"}


def failure(kind=None, *, status="failed", cost=0.0, retry_at=None, name="agent", **options):
    result = AgentResult(
        status=status, terminal_reason="why", error_kind=kind, retry_at=retry_at, cost_usd=cost
    )
    return step(name, result=result, **options)


def retries(loop, number=1):
    path = loop.recorder.iteration_dir(number) / "retries.jsonl"
    if not path.is_file():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [(row["retry_reason"], row["wait_seconds"]) for row in rows]


def mask_time(actual):
    out = re.sub(r"\d\d-\d\d \d\d:\d\d:\d\d まで", "<時刻> まで", actual.out)
    return replace(actual, out=out)


def test_wait_retries_in_the_same_iteration(loop):
    """prepare は呼び直さず、検証とコミットは最後の呼び出しの後に 1 回だけする。"""
    actual = loop.run(
        failure("usage_limit", retry_at=1000 + 540),
        step(),
        commit=True,
        finished=say("finished", True),
        verify=(ALWAYS_PASS,),
        before_retry=say("before_retry"),
        **WAITING,
    )

    assert mask_time(actual) == ending(
        "prepare 1\n"
        "  agent: agent\n"
        "\nエージェントが異常終了しました（status=failed reason=why）。"
        "利用上限のため、<時刻> まで待ってやり直します。\n"
        "before_retry\n"
        "同じ反復をやり直します。\n"
        "  agent: agent\n"
        "after_run\n" + PASS + "コミット: <hash> dogfood(test_loop): iter 1 success\n"
        "finished\n",
        0,
        "all_done",
        files={"01": RAN | VERIFY | COMMIT | RETRIED},
        calls=2,
        totals={"max_total_minutes": 300},
    )
    assert retries(loop) == [("usage_limit", 600)]  # 解ける時刻の 1 分後
    assert loop.naps == [60] * 10
    assert "waiting" not in read_meta(loop.recorder)
    first, second = (request.prompt for request in loop.core.requests)
    assert second == f"{first}\n\n{RETRY_NOTE}"
    prompt = loop.recorder.iteration_dir(1) / "prompt.md"
    assert prompt.read_text(encoding="utf-8") == second


@pytest.mark.parametrize(
    ("kind", "status", "waits"),
    [
        ("usage_limit", "failed", [900] * 19),  # 時刻が分からない。300 分の手前まで
        ("overloaded", "failed", [30, 60, 120, 300, 600]),
        (None, "failed", [30]),
        ("auth", "failed", []),
        (None, "limit_exceeded", []),
        (None, "timeout", []),
    ],
)
def test_wait_until_giving_up(loop, kind, status, waits):
    calls = len(waits) + 1
    actual = loop.run(*(failure(kind, status=status) for _ in range(calls)), **WAITING)

    reason = "max_minutes" if kind == "usage_limit" else "agent_failed"
    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (1, reason, calls)
    assert [seconds for _, seconds in retries(loop)] == waits
    assert actual.files == {"01": RAN | (RETRIED if waits else set())}
    assert read_meta(loop.recorder)["totals"]["iterations"] == 1


@pytest.mark.parametrize(
    ("options", "minutes", "cost", "reason", "why"),
    [
        (
            {},
            290,
            0.0,
            "max_minutes",
            "実行全体の時間の上限（300 分、経過 290.0 分）に、やり直しを 15.0 分待つと達します",
        ),
        (
            {},
            301,
            0.0,
            "max_minutes",
            "実行全体の時間の上限（300 分、経過 301.0 分）に達しました",
        ),
        (
            COST,
            0,
            5.5,
            "max_cost",
            "実行全体の費用の上限（$10、使った額 $5.50）まで、1 回の上限（$5）の余りがありません",
        ),
    ],
    ids=["minutes", "minutes-reached", "cost"],
)
def test_wait_stops_at_the_totals_without_waiting(loop, clock, options, minutes, cost, reason, why):
    """待たずに止める。失敗で終わるときと同じく、検証とコミットはする。"""
    actual = loop.run(
        failure("usage_limit", cost=cost, action=clock(minutes)),
        commit=True,
        verify=(ALWAYS_PASS,),
        remaining_message=say("remaining_message", "残り 1 件"),
        **WAITING,
        **options,
    )

    limits = {"max_total_minutes": 300}
    if options:
        limits["max_total_cost_usd"] = 10.0
    assert actual == ending(
        "prepare 1\n  agent: agent\n"
        + PASS
        + "コミット: <hash> dogfood(test_loop): iter 1 failed\n"
        "\nエージェントが異常終了しました（status=failed reason=why）。\n"
        f"\n{why}。中断します。\n"
        "remaining_message\n"
        "残り 1 件\n",
        1,
        reason,
        files={"01": RAN | VERIFY | COMMIT},
        calls=1,
        totals=limits,
    )
    assert loop.naps == []


def test_wait_checks_the_time_again_after_a_long_sleep(loop):
    """蓋を閉じて端末が眠ると、予定より長く待つ。上限を過ぎていたらやり直さない。"""

    async def oversleep(_):
        loop.now += 400 * 60

    actual = loop.run(failure("overloaded"), sleep=oversleep, **WAITING)

    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (1, "max_minutes", 1)
    assert actual.files == {"01": RAN}


def test_wait_in_the_fix_iteration(loop):
    actual = loop.run(
        step(),
        failure("overloaded"),
        step("fixed"),
        finished=say("finished", True),
        verify=(FAIL_UNLESS_FIXED,),
        fix_final_verify=loop.fix_call,
        **WAITING,
    )

    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (0, "all_done", 3)
    assert actual.files == {"01": RAN | VERIFY, "02": RAN | VERIFY | RETRIED}
    assert actual.out.count("fix_call") == 1


def test_wait_in_the_fix_iteration_stops_at_the_totals(loop, clock):
    actual = loop.run(
        step(),
        failure("usage_limit", action=clock(299)),
        finished=say("finished", True),
        verify=(ALWAYS_FAIL,),
        fix_final_verify=loop.fix_call,
        **WAITING,
    )

    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (1, "max_minutes", 2)


def test_only_violations_of_the_last_call_reach_after_run(loop):
    protected = loop.workdir / "state.json"
    loop.call = replace(loop.call, protected_paths=(protected,))
    broken = failure("overloaded")
    broken.writes["state.json"] = "broken"
    seen = []
    loop.run(
        broken,
        step(),
        after_run=lambda result: seen.append(result.violations),
        finished=say("finished", True),
        **WAITING,
    )

    assert seen == [()]
    line = (loop.recorder.iteration_dir(1) / "retries.jsonl").read_text(encoding="utf-8")
    assert json.loads(line)["violations"] == [str(protected)]


def test_cancelled_while_waiting(loop):
    """失敗した呼び出しの結果と費用は残り、waiting は消える。"""
    seen = []

    async def interrupt(_):
        seen.append(read_meta(loop.recorder)["waiting"]["reason"])
        raise KeyboardInterrupt

    actual = loop.run(failure("usage_limit", cost=0.5), sleep=interrupt, **WAITING)

    assert (actual.code, actual.meta["stop_reason"]) == (KeyboardInterrupt, "cancelled")
    assert actual.files == {"01": CALLED | {"result.json"}}
    assert seen == ["usage_limit"]
    meta = read_meta(loop.recorder)
    assert "waiting" not in meta
    assert meta["totals"]["cost_usd"] == 0.5


def test_exception_is_not_retried(loop):
    actual = loop.run(step(raise_exc=RuntimeError("boom")), **WAITING)

    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (RuntimeError, "error", 1)


# --- 承認（ApprovalRequest） ---


class Approval:
    """答えが記録されるまで承認を求める prepare と、待っている間に答える人。"""

    def __init__(self, loop, *answers, after=600.0):
        self.loop = loop
        self.answers = list(answers)  # submit_answer の引数。尽きたら答えない
        self.after = after  # 承認を求めてから答えるまでの秒数
        self.seen = []
        self.asked = None

    def prepare(self, iteration):
        print(f"prepare {iteration}")
        if self.seen and self.seen[-1].decision == "stop":
            return 1
        if self.seen and self.seen[-1].decision == "approve":
            return self.loop.call
        self.asked = self.loop.now
        return ApprovalRequest("進めてよいですか", "背景", self.seen.append)

    async def sleep(self, seconds):
        self.loop.now += max(seconds, 60)  # 期限までの 30 分を、少ない回数で進める
        if self.answers and self.loop.now - self.asked >= self.after:
            asks_dir = self.loop.recorder.asks_dir
            submit_answer(asks_dir, read_asks(asks_dir)[-1].question, **self.answers.pop(0))

    def run(self, *steps, **options):
        hints = AskOptions(question_hint="answer {run_id} {number}")
        options = {"ask": hints, "sleep": self.sleep, "max_iterations": 1, **options}
        return self.loop.run(*steps, prepare=self.prepare, **options)


def test_approval_timeout_ends_the_run_without_calling_the_agent(loop):
    approval = Approval(loop)
    actual = approval.run(step(), remaining_message=lambda: "再開: --plan x")

    assert (actual.code, actual.meta["exit_code"]) == (3, 3)
    assert (actual.meta["stop_reason"], actual.calls) == ("awaiting_approval", 0)
    assert actual.files == {"01": BEFORE | STOP}
    assert approval.seen == []
    assert "[承認] 承認 1: 進めてよいですか" in actual.out
    assert "answer <run_id> 1\n" in actual.out
    assert "期限までに承認が無かった" in actual.out and "再開: --plan x\n" in actual.out
    [entry] = read_asks(loop.recorder.asks_dir)
    assert entry.answer.outcome == "timeout"
    stop = json.loads((loop.recorder.iteration_dir(1) / "stop.json").read_text(encoding="utf-8"))
    assert stop == {"reason": "awaiting_approval"}


def test_approval_answers_reach_prepare_in_the_same_iteration(loop):
    """「直す」の後にもう一度求められ、承認されたら、反復を使わずにエージェントを呼ぶ。"""
    approval = Approval(loop, {"selected": [2], "text": "狭める"}, {"selected": [1]})
    actual = approval.run(step())

    assert (actual.meta["stop_reason"], actual.calls) == ("max_iterations", 1)
    assert actual.files == {"01": RAN}
    assert approval.seen == [ApprovalAnswer("revise", "狭める"), ApprovalAnswer("approve")]
    assert actual.out.count("prepare 1\n") == 3
    assert "これまでの質問と答え" not in loop.core.requests[0].prompt
    events = [e for e in read_events(loop.recorder.run_dir) if e["kind"] in ("question", "answer")]
    assert [(e["kind"], e["ask"]) for e in events] == [
        *(("question", 1), ("answer", 1)),
        *(("question", 2), ("answer", 2)),
    ]


def test_approval_can_stop_the_run(loop):
    actual = Approval(loop, {"selected": [3]}).run(step())
    assert (actual.code, actual.meta["stop_reason"], actual.calls) == (1, "prepare_stopped", 0)


def test_time_waiting_for_an_approval_is_not_counted(loop):
    """合計 10 分の上限で 20 分待っても止まらず、その後の質問の期限も 10 分残っている。"""
    approval = Approval(loop, {"selected": [1]}, after=1200)
    actual = approval.run(step(), step(), max_iterations=2, max_total_minutes=10)

    assert (actual.meta["stop_reason"], actual.calls) == ("max_iterations", 2)
    assert loop.now - 1000 >= 1200
    assert loop.core.requests[0].ask is not None
    deadline = next(a for a in loop.core.requests[0].ask.args if a.startswith("--run-deadline="))
    assert float(deadline.split("=")[1]) == pytest.approx(loop.now + 600)


def test_answer_placed_at_the_deadline_wins(loop, monkeypatch):
    """時間切れを置く直前に答えが置かれたら、答えを使う。"""
    approval = Approval(loop)
    real = loop_module.close_question

    def close_late(asks_dir, number, answer):
        if answer.outcome == "timeout":
            submit_answer(asks_dir, read_asks(asks_dir)[-1].question, selected=[1])
        return real(asks_dir, number, answer)

    monkeypatch.setattr(loop_module, "close_question", close_late)
    actual = approval.run(step())
    assert approval.seen == [ApprovalAnswer("approve")] and actual.calls == 1


def test_cancelled_while_waiting_for_an_approval(loop):
    async def interrupt(_):
        raise KeyboardInterrupt

    actual = Approval(loop).run(sleep=interrupt)
    assert (actual.code, actual.meta["stop_reason"]) == (KeyboardInterrupt, "cancelled")
    [entry] = read_asks(loop.recorder.asks_dir)
    assert entry.answer.outcome == "cancelled"


def test_approval_needs_ask(loop):
    actual = Approval(loop).run(ask=None)
    assert (actual.code, actual.meta["stop_reason"]) == (ValueError, "error")
    assert "LoopOptions.ask" in actual.meta["error"]
