"""プランの状態と記録から、次にすることを決める。ファイルもコマンドも触らない純粋な関数。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .plan_file import Plan
from .record import Record

Kind = Literal[
    "propose",  # 題材の候補を出して選んでもらう
    "draft",  # プランを書く
    "review_plan",
    "revise",  # プランの指摘や「直す」を反映する
    "approve_plan",
    "replan",  # 残りのステップを組み替える
    "unit",  # 作業単位を 1 つ進める
    "fix_verify",  # --verify の失敗を直す
    "ask_blocked",  # 止まったステップの進め方を聞く
    "review_diff",
    "fix_findings",  # 最後のレビューの指摘を直す
    "report",  # 報告事項の行き先を決め、完了記録を書く
    "approve_delete",
    "delete",
    "done",
    "missing",  # プランのファイルが無くなった
]

# エージェントを呼ぶ段階 → 役（config.toml のコンポーネント）
COMPONENTS: dict[Kind, str] = {
    "propose": "propose",
    "draft": "write",
    "review_plan": "review",
    "revise": "write",
    "replan": "write",
    "unit": "execute",
    "fix_verify": "execute",
    "review_diff": "review",
    "fix_findings": "execute",
    "report": "finish",
    "delete": "finish",
}
# 起動者に聞く段階 → 答えの後に呼びうる役（費用の上限の判定に使う）
AFTER_APPROVAL: dict[Kind, tuple[str, ...]] = {
    "approve_plan": ("execute", "write"),
    "ask_blocked": ("execute",),
    "approve_delete": ("finish",),
}


@dataclass(frozen=True)
class Stage:
    kind: Kind
    step: str = ""
    """進めるステップ（unit だけ）。"""

    @property
    def component(self) -> str | None:
        return COMPONENTS.get(self.kind)


def next_stage(plan: Plan | None, record: Record) -> Stage:
    if plan is None:
        if record.plan is not None:
            return Stage("done" if record.delete_approved else "missing")
        return Stage("propose" if record.undecided and not record.topic else "draft")
    if plan.finished:
        return Stage("done")
    if not plan.started:
        if "draft" not in record.done:
            return Stage("draft")
        if "review" not in record.done:
            return Stage("review_plan")
        if "revise" not in record.done or plan.status != "ready" or not plan.steps:
            return Stage("revise")
    if record.approved is None or (not plan.started and record.approved != plan.digest):
        return Stage("revise" if record.revision else "approve_plan")
    if record.replan:
        return Stage("replan")
    if record.verify_failed:
        return Stage("fix_verify")
    if plan.open_steps:
        step = _pick(plan, record)
        return Stage("unit", step) if step else Stage("ask_blocked")
    if "final_review" not in record.done:
        return Stage("review_diff")
    if record.findings:
        return Stage("fix_findings")
    if "report" not in record.done or record.revision:
        return Stage("report")
    return Stage("delete" if record.delete_approved else "approve_delete")


def _pick(plan: Plan, record: Record) -> str:
    """次に進めるステップ。始めたものを先に終わらせ、止まったものは飛ばす。無ければ空。"""
    steps = [name for name in plan.open_steps if name not in record.blocked]
    return next((s for s in steps if plan.steps[s] == "in-progress"), steps[0] if steps else "")
