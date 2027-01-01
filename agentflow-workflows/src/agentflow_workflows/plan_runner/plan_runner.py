"""依頼から、プランの作成・レビュー・承認・実装・最後の報告までを、1 回の起動で進める。

段階を決めるのはアプリ（stage.py）で、エージェントは 1 回に 1 つの役だけをする。進み具合はプランのファイルから読み、
それだけでは分からないことはプランごとの記録（record.py）に持つ。

使い方:
    agentflow-workflows plan_runner "<依頼>"
    agentflow-workflows plan_runner --plan plans/<name>      # 続きから。手で書いたプランも同じ
    agentflow-workflows plan_runner --plan plans/<name> --max-steps 1   # 1 ステップだけ進めて止まる

`review` 以外の役は、シェルとスキルを使える権限 `full` で動く。本人が自分の作業ツリーで起動するときだけ使う。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import anyio

from agentflow.common.ask import ApprovalAnswer, ApprovalRequest
from agentflow.common.config import Config, Resolved
from agentflow.common.interface import AgentEvent, AgentResult
from agentflow.common.loop import IterationCall, LoopHooks, LoopOptions, run_loop
from agentflow.common.run import print_event
from agentflow.common.run_record import VERIFY_FILE, RunRecorder
from agentflow_workflows.command import (
    PROG,
    SHOW_PRINTERS,
    add_loop_args,
    add_model_arg,
    add_show_arg,
    apply_max_turns,
    check_args,
    check_core_dependencies,
    keep_awake,
    load_config_or_exit,
    loop_options,
    preparse_path_args,
    recorded_argv,
    shown_command,
    workflow_parser,
)

from . import git_state, plan_file, prompts, record as records
from .answers import SCHEMAS
from .plan_file import Plan, PlanError
from .record import Record
from .stage import AFTER_APPROVAL, Stage, next_stage

WORKFLOW = "plan_runner"
ROLES = ("propose", "write", "review", "execute", "finish")
READ_ONLY_ROLES = frozenset({"review"})
# エージェントに、自分の質問や承認に自分で答えさせない
DENIED_COMMANDS = ((PROG, "asks", "answer"), (PROG, "asks", "reply"))
MAX_NO_ANSWER = 2  # 書き込まない役の答えが得られないとき、1 回だけ聞き直す

_LABELS = {
    "propose": "題材の提案",
    "draft": "プランの作成",
    "review_plan": "プランのレビュー",
    "revise": "プランの修正",
    "replan": "残りの組み替え",
    "unit": "実装",
    "fix_verify": "検証の失敗の修正",
    "review_diff": "全体の差分のレビュー",
    "fix_findings": "レビューの指摘の修正",
    "report": "最後の報告",
    "delete": "プランの削除",
}


class _Runner:
    """1 回の起動。run_loop に渡す処理と、反復をまたぐ状態を持つ。"""

    def __init__(
        self,
        record: Record,
        workdir: Path,
        config: Config,
        recorder: RunRecorder,
        *,
        verify: tuple[str, ...],
        cli_model: str | None,
        max_turns: int | None,
        log_dir: Path | None,
        max_steps: int | None = None,
    ) -> None:
        self.record = record
        self.workdir = workdir
        self.config = config
        self.recorder = recorder
        self.verify = verify
        self.cli_model = cli_model
        self.max_turns = max_turns
        self.log_dir = log_dir
        self.max_steps = max_steps
        self.completed = 0  # この起動で、実装の役が done にしたステップの数
        self.iteration = 0
        self.stopped = False  # 承認で「やめる」と答えた
        self.no_answer = 0  # 書き込まない役の答えが、続けて得られなかった回数
        self.stage = Stage("draft")
        self.before: tuple[Any, ...] = ()
        self.steps_before: dict[str, str] = {}

    # --- 状態 ---
    def plan(self) -> Plan | None:
        """今のプラン。まだ無い・削除したなら None。読めなければ PlanError。"""
        if self.record.plan is None:
            return None
        path = self.workdir / self.record.plan
        return plan_file.load(path) if path.is_file() else None

    def signature(self) -> tuple[Any, ...]:
        """前進したかを見るための、プランとコミットの状態。"""
        try:
            plan = self.plan()
        except PlanError:
            plan = None
        return (plan.digest if plan else None, git_state.head(self.workdir))

    def read_verify(self) -> None:
        """この反復で検証が走っていれば、その結果を記録に移す。"""
        path = self.recorder.iteration_dir(self.iteration) / VERIFY_FILE
        if self.iteration and path.is_file():
            self.record.verify_failed = not json.loads(path.read_text(encoding="utf-8"))["ok"]
            self.record.save()

    def resolve(self, component: str) -> Resolved:
        resolved = self.config.resolve_component(WORKFLOW, component, cli_model=self.cli_model)
        return apply_max_turns(resolved, self.max_turns)

    def next_cost_cap(self) -> float:
        """次に呼ぶ役の、1 回の費用の上限。承認の後は、呼びうる役の大きいほう。"""
        self.read_verify()
        try:
            stage = next_stage(self.plan(), self.record)
        except PlanError:
            return 0.0  # 続く prepare が理由を出して止める
        names = AFTER_APPROVAL.get(stage.kind) or tuple(filter(None, [stage.component]))
        caps = [r.core.call_cost_cap(r.limits) or 0.0 for r in map(self.resolve, names)]
        return max(caps, default=0.0)

    def add_spent(self, total: float) -> None:
        self.record.spent_usd = total
        self.record.save()

    def announce_missing_shape(self) -> None:
        """引き取ったプランに足りない形を、起動した側に知らせる（直すのは次の役）。"""
        try:
            plan = self.plan()
        except PlanError:
            return  # 続く prepare が理由を出して止める
        if plan is None:
            return
        if not plan.steps:
            print(
                f"このプランには steps がありません。次の役が書き足し、承認を求めます。\n{plan_file.SHAPE}",
                flush=True,
            )
        elif (
            self.record.adopted
            and _untouched(self.record)  # 役が動いた後では、もう防げない
            and not plan.started
            and plan.status != "ready"
        ):
            doing = "作成とレビュー" if plan.status.startswith("planning-") else "プランの修正"
            print(
                f"status が ready ではない（{plan.status or '無し'}）ので、承認の前に{doing}の役を動かします。"
                "内容が固まっているなら、止めて ready に直すと、その分の費用がかかりません。",
                flush=True,
            )

    # --- 反復の準備 ---
    def prepare(self, iteration: int) -> IterationCall | ApprovalRequest | Literal[0, 1]:
        if iteration != self.iteration:
            self.read_verify()
            self.iteration = iteration
        if self.stopped:
            print(f"\n「やめる」と答えたので終わります。\n{self.remaining()}", flush=True)
            return 1
        if self.no_answer >= MAX_NO_ANSWER:
            print("\n聞き直しても、使える答えが得られませんでした。中断します。", flush=True)
            return 1
        try:
            plan = self.plan()
        except PlanError as exc:
            print(f"\n中断します: {exc}", flush=True)
            return 1
        stage = next_stage(plan, self.record)
        if stage.kind == "done":
            self.announce_done(plan)
            return 0
        if stage.kind == "missing":
            print(f"\n承認していないのに、プランが無くなりました: {self.record.plan}", flush=True)
            return 1
        if stage.kind in AFTER_APPROVAL:
            assert plan is not None
            return self.approval(stage, plan)
        return self.call(iteration, stage, plan)

    def approval(self, stage: Stage, plan: Plan) -> ApprovalRequest:
        record = self.record

        def answered(answer: ApprovalAnswer) -> None:
            if answer.decision == "stop":
                self.stopped = True
                return
            approved = answer.decision == "approve"
            if stage.kind == "ask_blocked":
                record.blocked.clear()
                record.guidance = answer.text
            elif not approved:
                record.revision = answer.text
            elif stage.kind == "approve_plan":
                # 答えを待つ間に変わっていれば、変わった内容で承認を取り直す
                record.approved = plan.digest
            else:
                record.delete_approved = True
            record.save()

        question, context = {
            "approve_plan": (
                "このプランで実装を始めてよいですか",
                lambda: prompts.plan_approval(plan, record),
            ),
            "ask_blocked": (
                "止まっているステップを、どう進めますか",
                lambda: prompts.blocked_context(record),
            ),
            "approve_delete": (
                "このプランを削除してよいですか",
                lambda: prompts.delete_context(plan, record),
            ),
        }[stage.kind]
        return ApprovalRequest(question, prompts.with_note(context(), record), answered)

    def call(self, iteration: int, stage: Stage, plan: Plan | None) -> IterationCall:
        record = self.record
        assert stage.component is not None
        resolved = self.resolve(stage.component)
        # 未追跡のフォルダは「plans/」のようにまとまって記録されるので、その中の名前も前からあったとみなす
        folders = tuple(name for name in record.preexisting if name.endswith("/"))
        dirty = [
            name
            for name in git_state.changed_files(
                self.workdir, plan.files(self.workdir) if plan is not None else None
            )
            if name not in record.preexisting and not name.startswith(folders)
        ]
        diff = ""
        if stage.kind == "review_diff":
            assert plan is not None
            diff = git_state.work_diff(
                self.workdir, record.start_commit, plan.files(self.workdir), record.umbrella_commits
            )
        target = f"（{stage.step}）" if stage.step else ""
        print(
            f"\n=== イテレーション {iteration}: {_LABELS[stage.kind]}{target} "
            f"component={stage.component} model={resolved.alias} ===",
            flush=True,
        )
        if plan is not None:
            print(plan.format_steps(), flush=True)
        self.stage = stage
        self.before = self.signature()
        self.steps_before = dict(plan.steps) if plan is not None else {}
        read_only = stage.component in READ_ONLY_ROLES
        return IterationCall(
            resolved,
            prompt=prompts.prompt(stage, record, plan, dirty=dirty, diff=diff),
            system_prompt=prompts.system_prompt(
                stage,
                self.workdir,
                resolved.core.capabilities.tool_guidance,
                self.verify,
                plan_file.nearby_rules(self.workdir, plan.path) if plan is not None else (),
            ),
            access="read-only" if read_only else "full",
            protected_paths=(record.file,),
            answer_schema=SCHEMAS[stage.kind],
            denied_commands=() if read_only else DENIED_COMMANDS,
        )

    # --- 結果の処理 ---
    def after_run(self, result: AgentResult) -> bool:
        """答えとプランの両方を見て記録を進め、前進したかを返す。"""
        if result.violations:
            print("プランの記録が書き換えられたので、元に戻しました。", flush=True)
        answer = result.answer if isinstance(result.answer, dict) else None
        if answer is None:
            print(
                f"答えが得られませんでした（{result.answer_error or result.status}）。", flush=True
            )
        else:
            print(f"結果: {answer['outcome']} — {answer['summary']}", flush=True)
        progress = self.apply(result, answer)
        if answer is not None and self.stage.component != "review":
            impact = f"\n\n{answer['impact']}" if answer["impact"] else ""
            self.record.handoff = f"{answer['summary']}{impact}"
        self.record.save()
        return progress

    def apply(self, result: AgentResult, answer: dict[str, Any] | None) -> bool:
        record, kind = self.record, self.stage.kind
        outcome = answer["outcome"] if answer is not None else None
        if kind in ("propose", "review_plan", "review_diff"):
            if answer is None or outcome != "done" or not answer.get("chosen", "-").strip():
                self.no_answer += 1
                return False
            self.no_answer = 0
            if kind == "propose":
                record.topic = answer["chosen"]
            else:
                record.findings = answer["findings"]
                record.mark("review" if kind == "review_plan" else "final_review")
                for finding in record.findings:
                    print(f"  - [{finding['severity']}] {finding['text']}", flush=True)
            return True

        if kind == "draft" and record.plan is None:
            if outcome == "undecided":
                record.undecided = True
                return True
            record.plan = self.written_plan(answer)
        changed = self.signature() != self.before
        # 書き込む役は聞き直さない。答えが無くても、終わっていて変化があれば、したものとみなす
        complete = outcome == "done" or (answer is None and result.status == "success" and changed)
        try:
            plan = self.plan()
        except PlanError as exc:
            print(f"{exc}", flush=True)
            return False
        if kind == "delete":
            return plan is None
        if plan is None:
            return False
        if kind == "revise" and not plan.steps and result.status == "success":
            # 本文だけを変えて「前進」とすると、revise を上限まで繰り返す
            print("プランに steps がまだありません。", flush=True)
            return False
        if kind in ("draft", "revise", "replan"):
            return self.apply_write(plan, answer, complete=complete) or changed
        if kind == "report":
            if complete and plan.steps.get(plan.last_step) in ("paused", "done"):
                record.mark("report")
                record.revision = ""
                record.final_report = (
                    answer["summary"] if answer else "（報告は得られませんでした）"
                )
                return True
            return changed
        return self.apply_execute(plan, answer, complete=complete) or changed

    def apply_write(self, plan: Plan, answer: dict[str, Any] | None, *, complete: bool) -> bool:
        record, kind = self.record, self.stage.kind
        if not complete:
            return False
        if kind == "revise" and (not plan.steps or (not plan.started and plan.status != "ready")):
            return False
        if answer is not None:
            record.plan_report = {name: answer[name] for name in ("decisions", "gaps", "risks")}
        if kind == "replan":
            record.replan = ""
        elif kind == "revise":
            record.findings, record.revision = [], ""
        if kind != "replan":
            record.mark(kind)
        return True

    def apply_execute(self, plan: Plan, answer: dict[str, Any] | None, *, complete: bool) -> bool:
        """進んだかは、答えではなく、プランとコミットの変化で見る（呼び出し側）。ここでは行き先だけを決める。"""
        record, step = self.record, self.stage.step
        if self.stage.kind == "unit":
            self.completed += sum(
                plan.steps.get(name) == "done" and state != "done"
                for name, state in self.steps_before.items()
            )
        if answer is not None:
            known = record.umbrella_commits
            known += [c for c in answer["umbrella_commits"] if c not in known]
        if self.stage.kind == "fix_findings" and complete:
            record.findings = []
            return True
        if self.stage.kind != "unit" or answer is None or plan.steps.get(step) == "done":
            return False
        if answer["outcome"] == "replan":
            record.replan = f"{step}: {answer['summary']}"
            return True
        if answer["outcome"] == "blocked":
            record.blocked[step] = answer["summary"]
            return True
        return False

    def written_plan(self, answer: dict[str, Any] | None) -> str | None:
        """書かれたプランのパス。答えに無ければ、新しくできたプランが 1 つだけのときにそれとみなす。"""
        if answer is not None and answer["plan"].strip():
            try:
                path = plan_file.locate(self.workdir, answer["plan"].strip())
                return path.relative_to(self.workdir).as_posix()
            except (PlanError, OSError) as exc:
                print(f"{exc}", flush=True)
        new = plan_file.find_plans(self.workdir) - set(self.record.known_plans)
        return new.pop() if len(new) == 1 else None

    # --- 終わり方 ---
    def finished(self) -> bool:
        self.read_verify()
        try:
            plan = self.plan()
        except PlanError:
            return False
        if next_stage(plan, self.record).kind != "done":
            return False
        self.announce_done(plan)
        return True

    def planned_stop(self) -> str | None:
        """--max-steps のステップを終えていれば、その説明。検証が失敗している間は、直すまで止まらない。"""
        self.read_verify()
        if self.max_steps is None or self.completed < self.max_steps or self.record.verify_failed:
            return None
        return f"{self.completed} ステップを終えました（--max-steps {self.max_steps}）"

    def announce_done(self, plan: Plan | None) -> None:
        where = f"プランは残っています: {plan.location}" if plan else "プランは削除しました。"
        print(f"\nプランが完了しました。{where}", flush=True)
        if self.record.final_report:
            print(f"\n{self.record.final_report}", flush=True)
        self.record.finished = True
        self.record.save()

    def remaining(self) -> str:
        if self.record.plan is None:
            return "同じ依頼で起動し直すと、続きから進みます。"
        location = Path(self.record.plan)
        shown = location.parent if location.name == plan_file.OVERVIEW else location
        steps = [] if self.max_steps is None else ["--max-steps", str(self.max_steps)]
        command = shown_command(WORKFLOW, "--plan", shown.as_posix(), *steps, log_dir=self.log_dir)
        return f"続きから: {command}"


def open_record(
    directory: Path, workdir: Path, run_id: str, start: str, request: str, plan: str | Path | None
) -> Record:
    """続ける記録を探し、無ければ作る。指定されたプランが無ければ PlanError。"""
    relative = None
    if plan is not None:
        relative = plan_file.locate(workdir, plan).relative_to(workdir).as_posix()
    found = records.find(directory, workdir, request=request, plan=relative)
    adopted = plan_file.load(workdir / relative) if relative is not None else None
    if found is not None:
        if adopted is not None and not found.done and _untouched(found):
            found.done = _done_by_status(adopted)  # 起動時の案内を見て、status を直したかもしれない
        return found
    record = Record(
        file=directory / f"{run_id}.json",
        workdir=str(workdir),
        request=request,
        start_commit=start,
        adopted=relative is not None,
        plan=relative,
        preexisting=git_state.changed_files(workdir, adopted.files(workdir) if adopted else None),
        known_plans=sorted(plan_file.find_plans(workdir)),
    )
    if adopted is not None:
        record.done = _done_by_status(adopted)
    return record


def _done_by_status(plan: Plan) -> list[str]:
    """引き取ったプランの、済んだ段階。レビューしたかは記録に無いので status で決める。承認はどの状態でも取る。"""
    return [] if plan.status.startswith("planning-") else ["draft", "review", "revise"]


def _untouched(record: Record) -> bool:
    """引き取ってから、まだどの役も結果を残していないか。"""
    started = record.handoff or record.plan_report or record.findings or record.approved
    return record.adopted and not started


async def run(
    request: str,
    workdir: Path,
    config: Config,
    *,
    options: LoopOptions,
    plan: str | Path | None = None,
    cli_model: str | None = None,
    max_turns: int | None = None,
    on_event: Callable[[AgentEvent], None] | None = print_event,
    log_file: Path | None = None,
    argv: Sequence[str] | None = None,
    log_dir: Path | None = None,
    max_steps: int | None = None,
    note: str | None = None,
) -> int:
    """request（依頼）か plan（続けるプラン）のどちらかを渡す。

    max_steps を渡すと、この起動でその数のステップを終えたところで、正常に止まる。
    note（plan に添える補足）は記録に残り、続きの起動でも効く。None なら前のまま、空文字なら消す。
    承認を取るので、最後まで進めるには options.ask が要る。log_dir は、--log-dir を付けて動かしているときだけ渡す
    （再開の案内に載せる）。
    """
    workdir = workdir.resolve()
    start = git_state.head(workdir)
    if start is None:
        print(f"コミットのある Git リポジトリの中で起動してください: {workdir}", flush=True)
        return 1
    recorder = RunRecorder(
        WORKFLOW,
        goal=request or f"プランを続ける: {plan}",
        workdir=workdir,
        state_files=(),
        config_path=config.path,
        argv=argv,
        log_file=log_file,
    )
    directory = recorder.run_dir.parent.parent / records.RECORDS_DIR
    try:
        record = open_record(directory, workdir, recorder.run_id, start, request, plan)
    except ValueError as exc:
        print(f"始められません: {exc}", flush=True)
        return 1
    print(f"作業ディレクトリ: {workdir}", flush=True)
    if record.runs:
        print(
            f"続き: {record.runs[-1]}（使った額の累計 ${record.spent_usd:.2f}）\n記録: {record.file}",
            flush=True,
        )
    if note is not None:
        record.note = note.strip()
    if record.note:
        print(f"補足（--note）: {record.note}", flush=True)
    record.runs.append(recorder.run_id)
    if not options.verify:
        record.verify_failed = False  # 検証を外して起動し直したら、直ったかを確かめられない
    record.save()
    runner = _Runner(
        record,
        workdir,
        config,
        recorder,
        verify=options.verify,
        cli_model=cli_model,
        max_turns=max_turns,
        log_dir=log_dir,
        max_steps=max_steps,
    )
    runner.announce_missing_shape()
    try:
        return await run_loop(
            workdir,
            replace(options, spent_usd=record.spent_usd),
            LoopHooks(
                prepare=runner.prepare,
                after_run=runner.after_run,
                made_progress=bool,
                stagnant_message=lambda count: (
                    f"\n{count} 回連続で前進しませんでした。中断します。\n{runner.remaining()}"
                ),
                finished=runner.finished,
                planned_stop=runner.planned_stop,
                remaining_message=runner.remaining,
                continue_after_limit=True,
                next_cost_cap=runner.next_cost_cap,
                on_spent=runner.add_spent,
            ),
            on_event=on_event,
            log_file=log_file,
            recorder=recorder,
        )
    except (anyio.get_cancelled_exc_class(), KeyboardInterrupt):
        print(f"\n{runner.remaining()}", flush=True)
        raise
    finally:
        runner.read_verify()


def unsupported_roles(config: Config, cli_model: str | None) -> list[str]:
    """役に要る能力（シェルとスキルの権限、構造化した答え）が無いコアを使う役の説明。"""
    found = []
    for role in ROLES:
        resolved = config.resolve_component(WORKFLOW, role, cli_model=cli_model)
        able = resolved.core.capabilities
        if not able.answer_schema or (role not in READ_ONLY_ROLES and not able.full_access):
            found.append(f"{role}: {resolved.alias}（コア {resolved.core.name}）")
    return found


def _step_count(text: str) -> int:
    """argparse の type。0 や負数を「無制限」と読ませると、書き間違いで最後まで進むので断る。"""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"1 以上の整数が必要です: {text}")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    paths = preparse_path_args(argv)
    config = load_config_or_exit(paths.config, workflow=WORKFLOW)
    parser = workflow_parser(
        WORKFLOW,
        "依頼からプランを作り、承認を取って、実装の完了まで進める。エージェントはシェルとスキルを使い、"
        "今のブランチにコミットする（push はしない）。質問と承認は `asks` コマンドで答える",
    )
    parser.add_argument(
        "request", nargs="?", default="", help="作りたいもの。--plan とは併用できない"
    )
    parser.add_argument(
        "--plan",
        default=None,
        metavar="PATH",
        help="続けるプラン（フォルダか .md。相対パスは --workdir から）。手で書いたプランも渡せる",
    )
    parser.add_argument(
        "--note",
        default=None,
        metavar="TEXT",
        help="--plan に添える補足。全部の役と承認の依頼に載せる。続きの起動でも効き、渡し直すと置き換え、空文字で消す",
    )
    parser.add_argument(
        "--max-steps",
        type=_step_count,
        default=None,
        metavar="N",
        help="この起動で N 個のステップを終えたら、続きのコマンドを出して終了コード 0 で止まる（既定: 最後まで進む）",
    )
    add_model_arg(parser, config, "全部の役で使うモデル")
    add_loop_args(
        parser,
        config,
        WORKFLOW,
        workdir_default=".",
        workdir_help="作業するリポジトリ。この下の plans/ にプランを置く（既定: 今いるディレクトリ）",
    )
    add_show_arg(parser)
    args = parser.parse_args(argv)
    if bool(args.request.strip()) == (args.plan is not None):
        parser.error("依頼か --plan のどちらか一方を渡してください")
    if args.note is not None and args.plan is None:
        parser.error(
            "--note は --plan と一緒に使ってください（依頼から始めるなら、依頼の文に書く）"
        )
    args.ask = True  # 承認を取るので、いつも有効
    check_args(parser, args, config)
    try:
        unsupported = unsupported_roles(config, args.model)
    except ValueError as exc:
        parser.error(str(exc))
    if unsupported:
        parser.error(
            "スキルとシェルを使える権限と、構造化した答えに対応したコア（今は claude）だけで使えます。"
            f"対応していない役: {', '.join(unsupported)}"
        )
    options = loop_options(
        parser, config, WORKFLOW, args, task_models=False, require_verify=bool(args.verify)
    )
    check_core_dependencies(config, WORKFLOW, args.model)
    print(paths.describe(), flush=True)
    if args.wait:
        keep_awake()
    return anyio.run(
        lambda: run(
            args.request.strip(),
            Path(args.workdir),
            config,
            options=options,
            plan=args.plan,
            cli_model=args.model,
            max_turns=args.max_turns,
            on_event=SHOW_PRINTERS[args.show],
            log_file=paths.log_file,
            argv=recorded_argv(WORKFLOW, argv),
            log_dir=paths.log_dir if args.log_dir is not None else None,
            max_steps=args.max_steps,
            note=args.note,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
