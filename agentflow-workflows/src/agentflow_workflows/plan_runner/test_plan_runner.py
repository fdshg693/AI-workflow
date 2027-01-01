"""依頼から完了までの流れ。エージェントと答える人は台本で置き換え、実 API は呼ばない。"""

import json
import sys
from dataclasses import replace
from functools import partial

import pytest

from agentflow.common.ask import AskLimits, AskOptions, read_asks, submit_answer
from agentflow.common.fake_core import FakeStep
from agentflow.common.interface import AgentResult
from agentflow.common.loop import run_loop
from agentflow.common.test_git_step import git, make_repo
from agentflow_workflows.command import PACKAGE_ROOT
from agentflow_workflows.plan_runner import git_state, plan_file, plan_runner

PLAN = "plans/foo.md"
APPROVE, STOP = {"selected": [1]}, {"selected": [3]}


def revise(text):
    return {"selected": [2], "text": text}


def plan_text(status, implement="todo", wrap="todo", body="本文"):
    return (
        f"---\ntype: Plan\nstatus: {status}\nsteps:\n  implement: {implement}\n"
        f"  wrap-up: {wrap}\n---\n\n{body}\n"
    )


def answer(outcome="done", **values):
    return {"outcome": outcome, "summary": f"{outcome} の要約", "impact": "", **values}


def report(outcome="done", plan=PLAN):
    return answer(outcome, plan=plan, decisions="決めたこと", gaps="差", risks="リスク")


def executed(outcome="done", commits=()):
    return answer(outcome, umbrella_commits=list(commits))


def findings(*texts):
    return answer(findings=[{"severity": "critical", "text": text} for text in texts])


def step(reply, *, commit=True, status="success", cost=0.5, **writes):
    """答えを返す 1 回。writes（/ は __ で書く）を書いてコミットする。"""

    def action(request):
        if commit and writes:
            git(request.workdir, "add", "-A")
            git(request.workdir, "commit", "-q", "--allow-empty", "-m", "work")

    return FakeStep(
        writes={(PLAN if name == "plan" else f"{name}.txt"): text for name, text in writes.items()},
        action=action,
        result=AgentResult(status=status, cost_usd=cost, answer=reply),
    )


DRAFT = step(report(), commit=False, plan=plan_text("planning-breakdown"))
WRITTEN = [DRAFT, step(findings()), step(report(), plan=plan_text("ready"))]


def implemented():
    return step(executed(), code="実装", plan=plan_text("implementing-in-progress", "done"))


def reported():
    text = plan_text("implementing-in-progress", "done", "paused", "完了記録")
    return step(answer(), plan=text)


@pytest.fixture
def launch(run_workflow, workdir, log_file, monkeypatch):
    """台本どおりに動かす。answers は承認の答えで、足りなくなったら時間切れにする。"""
    make_repo(workdir)
    now = [0.0]

    def invoke(steps, answers=(), *, request="依頼", **options):
        answers = list(answers)

        async def sleep(seconds):
            runs = max((log_file.parent / "runs").iterdir(), key=lambda p: p.stat().st_mtime_ns)
            waiting = [e.question for e in read_asks(runs / "asks") if e.answer is None]
            if answers:
                submit_answer(runs / "asks", waiting[0], **answers.pop(0))
            else:
                now[0] += seconds + 3600

        monkeypatch.setattr(
            plan_runner, "run_loop", partial(run_loop, clock=lambda: now[0], sleep=sleep)
        )
        options.setdefault("ask", AskOptions(AskLimits()))
        run = partial(plan_runner.run, request)
        code, requests = run_workflow("plan_runner", run, list(steps), **options)
        assert not answers, "使われなかった答え"
        return code, requests

    return invoke


@pytest.fixture
def record(log_file):
    def read():
        [file] = (log_file.parent / "plans").glob("*.json")
        return json.loads(file.read_text(encoding="utf-8"))

    return read


def components(requests):
    return [
        "read-only" if request.access == "read-only" else request.access for request in requests
    ]


def test_from_request_to_deletion(launch, workdir, record, capsys):
    start = git(workdir, "rev-parse", "HEAD")
    code, requests = launch(
        [*WRITTEN, implemented(), step(findings()), reported(), step(answer(), plan=None)],
        [APPROVE, APPROVE],
    )

    assert code == 0
    assert components(requests) == ["full", "read-only", *["full"] * 2, "read-only", *["full"] * 2]
    draft, review, _, unit, diff, last, _ = requests
    assert "依頼" in draft.prompt and "undecided" in draft.prompt
    assert str(workdir / "plans" / "foo.md") in review.prompt
    assert "ステップ「implement」" in unit.prompt
    assert unit.denied_commands and review.denied_commands == ()
    # コミット済みの差分を渡す。プラン自体は載せない
    assert "+実装" in diff.prompt and "foo.md b/" not in diff.prompt
    assert "見ていない" not in last.prompt
    assert not (workdir / PLAN).exists()
    saved = record()
    assert saved["finished"] and saved["start_commit"] == start
    assert (saved["spent_usd"], len(saved["runs"])) == (3.5, 1)
    out = capsys.readouterr().out
    assert "stop_reason=all_done" in out
    assert "決めたこと" in out and "リスク" in out  # 承認の依頼に載る


def test_record_is_protected(launch, log_file):
    _, requests = launch([DRAFT, step(findings())], max_iterations=2)
    [file] = (log_file.parent / "plans").glob("*.json")
    assert all(file.resolve() in request.protected_paths for request in requests)


def test_undecided_request_goes_through_a_proposal(launch, record):
    proposal = answer(candidates=[], chosen="検索を速くする")
    _, requests = launch(
        [step(report("undecided", plan="")), step(proposal), DRAFT], max_iterations=3
    )
    assert "候補を 3 つ" in requests[1].prompt
    assert "検索を速くする" in requests[2].prompt and "undecided" not in requests[2].prompt
    assert record()["plan"] == PLAN


def test_findings_and_revision_reach_the_writer_and_need_a_new_approval(launch):
    code, requests = launch(
        [
            DRAFT,
            step(findings("テストが無い")),
            step(report(), plan=plan_text("ready")),
            step(report(), plan=plan_text("ready", body="狭めた")),
            implemented(),
        ],
        [revise("範囲を狭める"), APPROVE],
        max_iterations=5,
    )
    assert code == 1  # 反復の上限
    assert "テストが無い" in requests[2].prompt
    assert "範囲を狭める" in requests[3].prompt and "テストが無い" not in requests[3].prompt
    assert "範囲を狭める" not in requests[4].prompt


def test_unanswered_approval_resumes_from_the_same_place(launch, record, capsys):
    assert launch(WRITTEN)[0] == 3
    out = capsys.readouterr().out
    assert "続きから: agentflow-workflows plan_runner --plan plans/foo.md" in out

    # 同じ依頼でも、--plan でも、続きから始まる
    code, requests = launch([], [STOP])
    assert (code, requests) == (1, [])
    code, requests = launch([implemented()], [APPROVE], request="", plan=PLAN, max_iterations=1)
    assert len(requests) == 1 and "ステップ「implement」" in requests[0].prompt
    assert (record()["spent_usd"], len(record()["runs"])) == (2.0, 3)


def test_total_cost_continues_over_restarts_and_uses_the_next_role(launch, capsys):
    launch(WRITTEN)
    capsys.readouterr()
    # 使った額 1.5 に、このコアの 1 回の上限（分からないので 0）を足しても超える
    code, requests = launch([], max_total_cost_usd=1.0, call_cost_cap_usd=0.5)
    assert (code, requests) == (1, [])
    assert "stop_reason=max_cost" in capsys.readouterr().out


def test_interrupted_call_is_counted_and_resumed(launch, record, capsys):
    """Ctrl+C で止めた回は 1 回の上限で数え、起動し直した後の累計にも残る。"""
    limits = {"max_total_cost_usd": 50.0, "call_cost_cap_usd": 5.0}
    with pytest.raises(KeyboardInterrupt):
        launch([*WRITTEN, FakeStep(raise_exc=KeyboardInterrupt())], [APPROVE], **limits)

    assert (
        "続きから: agentflow-workflows plan_runner --plan plans/foo.md" in capsys.readouterr().out
    )
    assert record()["spent_usd"] == 6.5

    launch([implemented(), step(findings()), reported()], request="", plan=PLAN, **limits)
    assert "使った額の累計 $6.50" in capsys.readouterr().out
    assert record()["spent_usd"] == 8.0


@pytest.mark.parametrize(
    ("status", "first"),
    [("planning-breakdown", "full"), ("ready", None), ("implementing-started", None)],
)
def test_adopting_a_handwritten_plan_always_needs_approval(
    launch, workdir, record, status, first, capsys
):
    state = "in-progress" if status == "implementing-started" else "todo"
    (workdir / "plans").mkdir()
    (workdir / PLAN).write_text(plan_text(status, state, body="手書き"), encoding="utf-8")
    code, requests = launch(
        [DRAFT][: bool(first)], request="", plan="plans/foo.md", max_iterations=1
    )
    assert record()["adopted"]
    if first:
        assert components(requests) == [first]
    else:
        assert (code, requests) == (3, [])
        assert "手書き" in capsys.readouterr().out  # 報告が無いので、概要を載せる


@pytest.mark.parametrize("where", ["plans/foo.md", "plans/foo/00-overview.md", "00-overview.md"])
@pytest.mark.parametrize("sub", ["", "app[1]"])
def test_uncommitted_plan_is_not_told_as_someone_elses(launch, workdir, where, sub):
    """未コミットで渡したプランは一覧に出さず、ほかの人の変更は（作業フォルダの外のものも）残す。"""
    target = workdir / sub
    plan = target / where
    plan.parent.mkdir(parents=True, exist_ok=True)
    (workdir / "outside.txt").write_text("他人", encoding="utf-8")
    (target / "mine.txt").write_text("他人", encoding="utf-8")
    plan.write_text(plan_text("implementing-started", "in-progress"), encoding="utf-8")
    git(workdir, "add", "--intent-to-add", "-A")  # フォルダにまとめず、1 つずつ出させる
    prefix = f"{sub}/" if sub else ""
    files = git_state.changed_files(target, plan_file.load(plan).files(target))
    assert sorted(files) == sorted(["outside.txt", f"{prefix}mine.txt"])


def test_uncommitted_plan_and_folders_from_before_in_the_prompt(launch, workdir, record):
    _handwritten(workdir, plan_text("implementing-started", "in-progress"))
    (workdir / "plans" / "notes.md").write_text("他人", encoding="utf-8")

    def commit_plan(request):
        git(request.workdir, "add", PLAN)
        git(request.workdir, "commit", "-q", "-m", "plan")

    first = replace(step(executed()), action=commit_plan)
    _, requests = launch([first, implemented()], [APPROVE], request="", plan=PLAN, max_iterations=2)
    assert record()["preexisting"] == ["plans/"]  # Git がまとめて出すので、文で補う
    assert "進めているプランのファイルは" in requests[0].system_prompt
    # プランのコミットで個別に出るようになっても、始めた後に増えたとはみなさない
    assert "始めた後に増えた" not in requests[1].prompt


def test_uncommitted_plan_alone_is_left_out_of_the_prompt(launch, workdir, record):
    _handwritten(workdir, plan_text("implementing-started", "in-progress"))
    _, requests = launch([step(executed())], [APPROVE], request="", plan=PLAN, max_iterations=1)
    assert record()["preexisting"] == []
    assert "未コミットの変更（ほかの人のもの" not in requests[0].prompt
    assert "始めた後に増えた" not in requests[0].prompt


NO_STEPS = "---\ntype: Plan\nstatus: {}\n---\n\n手書き\n"


def _handwritten(workdir, text):
    (workdir / "plans").mkdir()
    (workdir / PLAN).write_text(text, encoding="utf-8")


@pytest.mark.parametrize("status", ["ready", "planning-breakdown"])
def test_missing_steps_are_told_to_the_user_and_the_writer(launch, workdir, status, capsys):
    _handwritten(workdir, NO_STEPS.format(status))
    _, requests = launch([step(report())], request="", plan=PLAN, max_iterations=1)
    assert "プランに足りないもの" in requests[0].prompt
    out = capsys.readouterr().out
    assert "steps がありません" in out and "99-wrap-up: todo" in out and "status: ready" in out


@pytest.mark.parametrize(
    ("status", "state", "told"),
    [
        ("ready", "todo", ""),
        ("implementing-started", "in-progress", ""),
        ("draft", "todo", "プランの修正の役"),
        ("planning-breakdown", "todo", "作成とレビューの役"),
    ],
)
def test_status_that_costs_an_extra_role_is_told(launch, workdir, status, state, told, capsys):
    _handwritten(workdir, plan_text(status, state))
    launch([step(report())] if told else [], request="", plan=PLAN, max_iterations=1)
    out = capsys.readouterr().out
    assert ("status が ready ではない" in out) == bool(told) and told in out


@pytest.mark.parametrize("status", ["draft", "planning-breakdown"])
def test_fixing_the_status_before_any_role_finishes_goes_straight_to_approval(
    launch, workdir, status
):
    """案内を見て止め、ready に直して起動し直せば、役を動かさずに承認になる。"""

    def interrupt(request):
        raise KeyboardInterrupt

    _handwritten(workdir, plan_text(status))
    with pytest.raises(KeyboardInterrupt):
        launch([FakeStep(action=interrupt)], request="", plan=PLAN)
    (workdir / PLAN).write_text(plan_text("ready"), encoding="utf-8")
    assert launch([], request="", plan=PLAN) == (3, [])


def test_progress_written_by_the_reviser_still_needs_approval(launch, workdir):
    _handwritten(workdir, NO_STEPS.format("implementing-in-progress"))
    text = plan_text("implementing-started", "in-progress")
    written = [step(report(), plan=text)]
    assert launch(written, request="", plan=PLAN)[0] == 3  # 承認待ちの時間切れ
    _, requests = launch([implemented()], [APPROVE], request="", plan=PLAN, max_iterations=1)
    assert "ステップ「implement」" in requests[0].prompt


def test_reviser_that_never_adds_steps_is_stagnation(launch, workdir, capsys):
    """本文を変えてコミットしても、steps が無いままなら前進とみなさない。"""
    _handwritten(workdir, NO_STEPS.format("ready"))
    idle = [step(report(), plan=NO_STEPS.format("ready") + str(n)) for n in range(2)]
    code, requests = launch(idle, request="", plan=PLAN, max_iterations=9, max_stagnant=2)
    assert (code, len(requests)) == (1, 2)
    assert "stop_reason=stagnant" in capsys.readouterr().out


@pytest.mark.parametrize("last", ["wrap-up", "form"])
def test_approval_warns_that_the_last_step_is_not_implemented(launch, workdir, last, capsys):
    _handwritten(workdir, plan_text("ready").replace("wrap-up", last))
    assert launch([], request="", plan=PLAN) == (3, [])
    warned = "最後のステップ「form」は、締め" in capsys.readouterr().out
    assert warned == (last == "form")


def test_rules_near_the_plan_and_the_contract_are_told(launch, workdir):
    (workdir / "docs" / "plans").mkdir(parents=True)
    (workdir / "docs" / "AGENTS.md").write_text("ルール", encoding="utf-8")
    plan = "docs/plans/foo.md"
    (workdir / plan).write_text(plan_text("planning-breakdown"), encoding="utf-8")
    _, requests = launch(
        [step(report(plan=plan)), step(findings())], request="", plan=plan, max_iterations=2
    )
    write, review = (request.system_prompt for request in requests)
    for text in (write, review):
        assert "docs/AGENTS.md" in text and "plans/AGENTS.md" not in text
        assert "todo / in-progress / paused / done" in text
    # 書けないときの頼み方は、書き込む役にだけ伝える
    assert ".claude/" in write and ".claude/" not in review


def test_default_rules_without_a_nearby_file(launch):
    _, requests = launch([DRAFT, step(findings())], max_iterations=2)
    assert all("plans/AGENTS.md" in request.system_prompt for request in requests)


def test_missing_plan_is_refused(launch, log_file):
    assert launch([], request="", plan="plans/none.md") == (1, [])
    assert not (log_file.parent / "plans").exists()


def test_plan_is_found_without_an_answer(launch, record):
    launch([step(None, commit=False, plan=plan_text("planning-breakdown"))], max_iterations=1)
    assert (record()["plan"], record()["done"]) == (PLAN, ["draft"])


def test_review_is_asked_again_only_once(launch, capsys):
    code, requests = launch([DRAFT, step(None), step(None)], max_iterations=9, max_stagnant=5)
    assert (code, len(requests)) == (1, 3)
    assert "聞き直しても" in capsys.readouterr().out


def test_call_limit_continues_only_with_progress(launch, capsys):
    started = plan_text("implementing-started", "in-progress")
    code, requests = launch(
        [
            *WRITTEN,
            step(None, status="limit_exceeded", part="途中", plan=started),
            step(None, status="limit_exceeded"),
        ],
        [APPROVE],
    )
    assert (code, len(requests)) == (1, 5)
    assert "stop_reason=agent_failed" in capsys.readouterr().out


def test_claimed_progress_without_a_change_is_stagnation(launch, capsys):
    idle = [step(executed()), step(executed())]
    code, _ = launch([*WRITTEN, *idle], [APPROVE], max_stagnant=2)
    assert code == 1
    assert "stop_reason=stagnant" in capsys.readouterr().out


def test_oversized_step_is_replanned_without_asking(launch, record):
    paused = plan_text("implementing-started", "paused")
    code, requests = launch(
        [
            *WRITTEN,
            step(executed("replan"), plan=paused),
            step(report(), plan=plan_text("implementing-started", "in-progress")),
            implemented(),
        ],
        [APPROVE],
        max_iterations=6,
    )
    assert "組み替えてください" in requests[4].prompt and "replan の要約" in requests[4].prompt
    assert "ステップ「implement」" in requests[5].prompt
    assert record()["replan"] == ""


def test_blocked_step_is_asked_at_the_end(launch, record):
    paused = plan_text("implementing-started", "paused")
    _, requests = launch(
        [*WRITTEN, step(executed("blocked"), plan=paused), implemented()],
        [APPROVE, revise("鍵を置いた")],
        max_iterations=5,
    )
    assert "鍵を置いた" in requests[4].prompt
    assert record()["blocked"] == {}


def test_failed_verify_is_fixed_before_the_final_review(launch, record):
    check = f"\"{sys.executable}\" -c \"import os,sys; sys.exit(os.path.exists('code.txt') and not os.path.exists('fixed.txt'))\""
    if sys.platform == "win32":
        check = check.replace("\\", "/")
    _, requests = launch(
        [*WRITTEN, implemented(), step(executed(), fixed="直した"), step(findings())],
        [APPROVE],
        max_iterations=6,
        verify=(check,),
    )
    assert "検証が失敗しています" in requests[4].prompt
    assert "前回の検証結果（失敗）" in requests[4].prompt
    assert requests[5].access == "read-only"
    assert record()["verify_failed"] is False


def test_final_findings_are_fixed_once(launch):
    _, requests = launch(
        [*WRITTEN, implemented(), step(findings("漏れ")), step(executed(), fix="x"), reported()],
        [APPROVE],
        max_iterations=7,
    )
    assert "漏れ" in requests[5].prompt
    assert "報告事項の全項目" in requests[6].prompt and "漏れ" not in requests[6].prompt


def test_keeping_the_plan(launch, workdir):
    kept = plan_text("implementing-done", "done", "done", "残す")
    code, requests = launch(
        [*WRITTEN, implemented(), step(findings()), reported(), step(answer(), plan=kept)],
        [APPROVE, revise("残す")],
    )
    assert code == 0 and "残す" in requests[-1].prompt
    assert (workdir / PLAN).exists()


# --- --max-steps ---


def two_steps(first="todo", second="todo", status="implementing-in-progress"):
    return (
        f"---\ntype: Plan\nstatus: {status}\nsteps:\n  first: {first}\n  second: {second}\n"
        "  wrap-up: todo\n---\n\n本文\n"
    )


def did(first, second="todo", name="code"):
    return step(executed(), plan=two_steps(first, second), **{name: f"{first} {second}"})


def test_max_steps_stops_normally_and_continues(launch, workdir, record, capsys):
    _handwritten(workdir, two_steps(status="ready"))
    options = {"request": "", "plan": PLAN, "max_steps": 1}
    # 上限の回にちょうど終えても、max_iterations にならない
    code, requests = launch(
        [did("in-progress"), did("done")], [APPROVE], max_iterations=2, **options
    )
    assert (code, len(requests)) == (0, 2)
    out = capsys.readouterr().out
    assert "stop_reason=max_steps" in out
    assert "続きから: agentflow-workflows plan_runner --plan plans/foo.md --max-steps 1" in out
    assert not record()["finished"]

    # 前の起動で終えた分は数えない。最後の実装ステップでも、レビューの前に止まる
    code, requests = launch([did("done", "done")], **options)
    assert code == 0 and "ステップ「second」" in requests[0].prompt
    assert "stop_reason=max_steps" in capsys.readouterr().out
    _, requests = launch([step(findings())], max_iterations=1, **options)
    assert requests[0].access == "read-only"


def test_max_steps_does_not_count_steps_filled_in_by_the_reviser(launch, workdir):
    _handwritten(workdir, NO_STEPS.format("implementing-in-progress"))
    filled = step(report(), plan=two_steps("done"))
    code, requests = launch(
        [filled, did("done", "done")], [APPROVE], request="", plan=PLAN, max_steps=1
    )
    assert (code, len(requests)) == (0, 2)


def test_max_steps_waits_until_the_verify_failure_is_fixed(launch, workdir, capsys):
    _handwritten(workdir, two_steps(status="ready"))
    check = f'"{sys.executable}" -c "import os,sys; sys.exit(not os.path.exists(\'fixed.txt\'))"'
    if sys.platform == "win32":
        check = check.replace("\\", "/")
    code, requests = launch(
        [did("done"), step(executed(), fixed="直した")],
        [APPROVE],
        request="",
        plan=PLAN,
        max_steps=1,
        verify=(check,),
    )
    assert (code, len(requests)) == (0, 2)
    assert "検証が失敗しています" in requests[1].prompt
    assert "stop_reason=max_steps" in capsys.readouterr().out


def test_max_steps_keeps_the_exit_code_of_an_unanswered_approval(launch, workdir):
    _handwritten(workdir, two_steps(status="ready"))
    assert launch([], request="", plan=PLAN, max_steps=1) == (3, [])


# --- --note ---


def test_note_reaches_every_role_and_approval_and_survives_restarts(
    launch, workdir, record, capsys
):
    _handwritten(workdir, plan_text("planning-breakdown"))
    options = {"request": "", "plan": PLAN}
    _, requests = launch(WRITTEN, note=" main へは入れない ", **options)
    out = capsys.readouterr().out
    assert "起動した側からの補足（--note）" in out  # 承認の依頼

    # 渡さなければ前のまま。承認も取り直さない
    _, more = launch(
        [implemented(), step(findings()), reported(), step(answer(), plan=None)],
        [APPROVE, APPROVE],
        **options,
    )
    assert len(requests + more) == 7
    assert all("main へは入れない" in request.prompt for request in requests + more)
    assert record()["note"] == "main へは入れない"


def test_note_can_be_replaced_and_removed_without_a_new_approval(launch, workdir, record):
    _handwritten(workdir, two_steps(status="ready"))
    options = {"request": "", "plan": PLAN, "max_iterations": 1}
    launch([did("in-progress")], [APPROVE], note="古い注意", **options)
    _, [replaced] = launch([did("done")], note="新しい注意", **options)
    assert "新しい注意" in replaced.prompt and "古い注意" not in replaced.prompt
    _, [removed] = launch([did("done", "done")], note="", **options)
    assert "起動した側からの補足" not in removed.prompt and record()["note"] == ""


def test_other_peoples_changes_are_told_apart(launch, workdir):
    (workdir / "theirs.txt").write_text("x", encoding="utf-8")
    ready = plan_text("ready")
    launch([DRAFT, step(findings())], max_iterations=2)
    (workdir / "later.txt").write_text("x", encoding="utf-8")
    _, requests = launch([step(report(), plan=ready)], max_iterations=1)
    before, _, after = requests[0].prompt.partition("始めた後に増えた")
    assert "theirs.txt" in before and "later.txt" in after and "theirs.txt" not in after


def test_deleted_plan_without_approval_stops(launch, capsys):
    code, _ = launch([*WRITTEN, step(executed(), plan=None)], [APPROVE])
    assert code == 1
    assert "承認していないのに" in capsys.readouterr().out


def test_needs_a_repository_with_a_commit(run_workflow, capsys):
    assert run_workflow("plan_runner", partial(plan_runner.run, "依頼"), []) == (1, [])
    assert "Git リポジトリ" in capsys.readouterr().out


# --- コマンドライン ---


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(
        (PACKAGE_ROOT / "config.example.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(plan_runner, "check_core_dependencies", lambda *_: None)
    return path


@pytest.mark.parametrize("argv", [[], ["依頼", "--plan", "plans/foo"], ["  "]])
def test_needs_either_a_request_or_a_plan(config_file, argv, capsys):
    with pytest.raises(SystemExit) as exc:
        plan_runner.main([*argv, "--config", str(config_file)])
    assert exc.value.code == 2
    assert "どちらか一方" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "-1", "x"])
def test_max_steps_must_be_positive(config_file, value, capsys):
    with pytest.raises(SystemExit) as exc:
        plan_runner.main(["依頼", "--max-steps", value, "--config", str(config_file)])
    assert exc.value.code == 2
    assert "1 以上の整数" in capsys.readouterr().err


def test_note_needs_a_plan(config_file, capsys):
    with pytest.raises(SystemExit) as exc:
        plan_runner.main(["依頼", "--note", "x", "--config", str(config_file)])
    assert exc.value.code == 2
    assert "--plan と一緒に" in capsys.readouterr().err


def test_main_passes_the_step_limit_and_the_note(config_file, monkeypatch):
    seen = {}

    async def run(request, workdir, config, **options):
        seen.update(options)
        return 0

    monkeypatch.setattr(plan_runner, "run", run)
    argv = ["--plan", "plans/foo", "--max-steps", "2", "--note", "", "--config", str(config_file)]
    assert plan_runner.main(argv) == 0
    assert (seen["max_steps"], seen["note"]) == (2, "")


def test_core_without_full_access_is_refused_at_start(config_file, monkeypatch, capsys):
    from agentflow.cores.claude import CORE

    limited = replace(CORE.capabilities, full_access=False)
    monkeypatch.setattr(CORE, "capabilities", limited)
    with pytest.raises(SystemExit) as exc:
        plan_runner.main(["依頼", "--config", str(config_file)])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "execute: sonnet（コア claude）" in err and "review:" not in err


def test_main_always_enables_asking(config_file, tmp_path, monkeypatch):
    seen = {}

    async def run(request, workdir, config, **options):
        seen.update(options, request=request)
        return 0

    monkeypatch.setattr(plan_runner, "run", run)
    argv = ["依頼", "--config", str(config_file), "--verify", "true", "--max-total-cost-usd", "20"]
    assert plan_runner.main(argv) == 0
    options = seen["options"]
    assert options.ask is not None and options.require_verify
    assert (options.max_total_cost_usd, options.call_cost_cap_usd) == (20.0, 6.0)
