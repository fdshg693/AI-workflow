"""``report.md``: 人も別のエージェントも、まずこれだけを読めば採否を確かめられるまとめ。"""

from __future__ import annotations

from agentflow_workflows.auto_refactor.state import (
    ADOPTED,
    COMBINE,
    COMBINED,
    DISCARDED,
    REVERTED,
    RUNNING,
    SKIPPED,
    Cycle,
    Focus,
    State,
    Store,
    write_atomic,
)
from agentflow_workflows.auto_refactor.workspace import Workspace

LABELS = {
    ADOPTED: "採用",
    SKIPPED: "見送り",
    DISCARDED: "破棄",
    REVERTED: "採用後に外した",
    RUNNING: "途中",
}
REASONS = {
    "": "実行中",
    "max_cycles": "サイクル数の上限",
    "max_cost": "費用の上限",
    "max_minutes": "経過時間の上限",
    "no_candidates": "候補切れ",
    "consecutive_discards": "連続した破棄",
    "environment": "クローンの環境の故障",
    "checkpoint_failed": "節目の検査の失敗が直らない",
    "auth": "認証の失敗",
    "overloaded": "過負荷が続いた",
    "agent_failed": "エージェントの失敗が続いた",
    "interrupted": "中断",
    "error": "エラー",
    COMBINED: "検査を通った",
}
EVIDENCE = {
    "claim": "主張した改善",
    "equivalence": "振る舞いが同じと言える前提",
    "tests": "レビューが挙げたテスト（変えた部分を全部守っているとは限らない）",
    "left_similar": "残した似た箇所",
    "docs": "確認した文書",
}
MAX_PROBLEMS = 10  # 途中の不合格 1 回に載せる理由の数。全部は cycles/NN/ にある
METRICS = {
    "findings": "指摘の件数",
    "excess": "しきい値を超えた分の複雑度",
    "cognitive": "認知的複雑度の合計",
    "functions": "関数の数",
    "nloc": "行数（空行・コメントを除く）",
}


def _cell(text: str, limit: int = 160) -> str:
    text = " ".join(str(text).split()).replace("|", "\\|")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _table(head: list[str], rows: list[list[str]]) -> list[str]:
    lines = [head, ["---"] * len(head), *rows]
    return [f"| {' | '.join(line)} |" for line in lines] + [""]


def _title(cycle: Cycle) -> str:
    return cycle.title or cycle.candidate["title"]


def _row(cycle: Cycle) -> list[str]:
    before, after = (cycle.metrics.get(key, {}).get("excess") for key in ("before", "after"))
    change = f"{before} → {after}" if before is not None else "—"
    commits = ", ".join(f"`{sha[:9]}`" for sha in cycle.commits) or "—"
    kind = {"metric": "指標", "design": "設計"}[cycle.candidate["kind"]]
    number = str(cycle.number)
    if cycle.source:
        number += f"（{cycle.source['campaign']} の {cycle.source['cycle']}）"
    cells = [number, kind, LABELS[cycle.outcome], cycle.repo, _cell(_title(cycle))]
    return [*cells, change, commits, f"${cycle.cost:.2f}", f"{cycle.seconds / 60:.1f} 分"]


def _target(focus: Focus) -> str:
    if focus.function:
        return f"関数 `{focus.function}`"
    if not focus.packages:
        return "指定なし（全体から選ぶ）"
    packages = ", ".join(f"`{package}`" for package in focus.packages)
    return f"パッケージ {packages}" + (
        f" の問題「{_cell(focus.problem, 400)}」" * bool(focus.problem)
    )


def _unit_cost(state: State) -> str:
    adopted = sum(cycle.outcome == ADOPTED for cycle in state.cycles)
    if not adopted:
        return "採用なし"
    return f"${state.cost / adopted:.2f}（候補探し・見送り・破棄を含む総費用 ÷ 採用 {adopted} 件）"


def _failures(state: State) -> list[str]:
    """途中の不合格。採用したものにも載せる（先の回の指摘が直ったかを、監査で確かめるため）。"""
    lines = []
    for cycle in state.cycles:
        if not cycle.failures:
            continue
        lines.append(f"- {cycle.number}（{LABELS[cycle.outcome]}）{_cell(_title(cycle))}")
        for failure in cycle.failures:
            problems = failure["problems"]
            lines.append(f"  - {failure['step']} {failure['attempt']} 回目")
            lines += [f"    - {_cell(problem, 500)}" for problem in problems[:MAX_PROBLEMS]]
            if (rest := len(problems) - MAX_PROBLEMS) > 0:
                lines.append(f"    - ほか {rest} 件")
            if failure["answer"]:
                lines.append(f"    - 何も変えなかった役の答え: {_cell(failure['answer'], 1000)}")
    return ["## 途中の不合格", "", *lines, ""] if lines else []


def _dropped(state: State) -> list[str]:
    """候補が少ない・無い理由。指定した問題がなぜ扱われなかったかは、ここで分かる。"""
    if not state.dropped:
        return []
    lines = [
        f"- {_cell(item['title']) or item['package']}: {_cell(item['reason'], 500)}"
        for item in state.dropped
    ]
    return ["## 候補にしなかったもの", "", *lines, ""]


def _checked(state: State) -> str:
    """節目の検査をどこまで通したか。取り込んでよいのは、combine を通ったものだけ。"""
    adopted = any(cycle.outcome == ADOPTED for cycle in state.cycles)
    if state.kind == COMBINE:
        if not state.passed:
            return "**まだ通っていない。取り込まない**"
        return "未確認の採用なし" if adopted else "採用がすべて外れた。取り込むものは無い"
    if not adopted:
        return "採用なし"
    unchecked = ", ".join(str(cycle.number) for cycle in state.unchecked())
    return (
        (f"サイクル {unchecked} の採用はまだ通していない。" if unchecked else "")
        + "**取り込む前に combine が要る**（監査のあとに"
        f" `just auto-refactor combine <新しい ID> {state.id}`）"
    )


def _summary(state: State) -> list[str]:
    """run だけにあるもの: 対象と、AI にかかった費用。"""
    if state.kind == COMBINE:
        runs = dict.fromkeys(cycle.source["campaign"] for cycle in state.cycles)
        joined = sum(
            len(cycle.metrics.get("joined", []))
            for cycle in state.cycles
            if cycle.outcome == ADOPTED
        )
        extra = "あり（一緒に確かめる）" if state.has_extra_commits() else "なし"
        return [
            f"- 集めた run: {', '.join(f'`{run}`' for run in runs)}",
            f"- 人が足したコミット: {extra}",
            f"- 数えていない重複（変えていない行だけのもの）: {joined} 件。"
            "取り込み先が進んでいると、この件数までは新しい指摘を見逃しうる",
        ]
    estimated = any(c.get("estimated") for c in [*state.scout_calls, *_calls(state)])
    return [
        f"- 対象: {_target(state.focus)}",
        f"- 費用: ${state.cost:.2f}（うち候補探し ${sum(c['cost_usd'] for c in state.scout_calls):.2f}）"
        + ("。費用が分からない呼び出しは上限の額で数えた" if estimated else ""),
        f"- 採用 1 件あたり: {_unit_cost(state)}",
    ]


def _how_to_check(ws: Workspace, store: Store, state: State) -> list[str]:
    lines = ["## 確かめ方", "", f"- 差分: `git -C {ws.root}/<リポジトリ> show <コミット>`"]
    if state.kind == COMBINE:
        return [*lines, f"- 仕様・ゲート・レビュー: `{store.home.parent}/<元の run>/report.md`"]
    return [
        *lines,
        f"- 仕様・ゲート・レビュー: `{store.home}/cycles/<番号>/`",
        f"- エージェントの記録: `agentflow-workflows runs show <run_id> --log-dir {store.log_file.parent}`"
        f"（run_id: {', '.join(state.runs) or 'なし'}。サイクルとの対応は `result.json` の `calls`）",
    ]


def render(ws: Workspace, store: Store, state: State) -> str:
    counts = {k: sum(c.outcome == k for c in state.cycles) for k in LABELS}
    summary = "、".join(f"{LABELS[k]} {n}" for k, n in counts.items() if n) or "なし"
    detail = f"（{_cell(state.stop_detail, 400)}）" if state.stop_detail else ""
    lines = [
        f"# {'取り込みの前の検査' if state.kind == COMBINE else '自動リファクタ'}の結果: {state.id}",
        "",
        f"- 終わった理由: {REASONS.get(state.stop_reason, state.stop_reason)}{detail}",
        f"- サイクル: {summary}",
        *_summary(state),
        f"- 時間: {state.seconds / 60:.0f} 分",
        f"- 節目の検査（全テスト・全解析）: {_checked(state)}",
        f"- クローン: `{ws.root}`（各リポジトリのブランチ `{ws.branch}`）",
        "",
        "## サイクル",
        "",
        *_table(
            [
                "#",
                "種類",
                "結果",
                "リポジトリ",
                "内容",
                "超過分の複雑度",
                "コミット",
                "費用",
                "時間",
            ],
            [_row(cycle) for cycle in state.cycles],
        ),
    ]
    before, after = state.totals.get("before"), state.totals.get("after")
    if before and after:
        rows = [[name, str(before[k]), str(after[k])] for k, name in METRICS.items()]
        lines += ["## 全体の指標", "", *_table(["指標", "開始時", "終了時"], rows)]
    lines += _evidence(state)
    lines += _adopted(state)
    rejected = [c for c in state.cycles if c.outcome in (SKIPPED, DISCARDED, REVERTED)]
    if rejected:
        lines += ["## 採用しなかった理由", ""]
        lines += [
            f"- {c.number}（{LABELS[c.outcome]}）{_cell(c.candidate['title'])}: {_cell(c.reason, 500)}"
            for c in rejected
        ] + [""]
    lines += _failures(state)
    lines += _dropped(state)
    if state.uncompared:
        lines += ["## 節目で比べていないもの", ""]
        lines += [f"- {_cell(item, 500)}" for item in state.uncompared] + [""]
    notes = [f"- {c.number}: {note}" for c in state.cycles for note in c.notes]
    if notes:
        lines += ["## 実行中の注意", "", *notes, ""]
    if state.bugs:
        lines += ["## 不具合らしいもの（直していない）", ""]
        lines += [f"- {_cell(b['title'])}: {_cell(b['problem'], 400)}" for b in state.bugs] + [""]
    lines += _how_to_check(ws, store, state)
    return "\n".join(lines) + "\n"


def _calls(state: State) -> list[dict]:
    return [call for cycle in state.cycles for call in cycle.calls]


def _evidence(state: State) -> list[str]:
    """差分と合わせて読めば採否を判断できるように、レビューが確かめたことを載せる。"""
    lines = []
    for cycle in state.cycles:
        if cycle.outcome != ADOPTED or not cycle.evidence:
            continue
        lines += [f"### {cycle.number} {_cell(cycle.title)}", ""]
        for key, name in EVIDENCE.items():
            items = [_cell(item, 500) for item in cycle.evidence.get(key, [])] or ["なし"]
            lines += [f"- {name}", *(f"  - {item}" for item in items)]
        if cycle.checks:
            lines.append("- 機械で決められなかった点と、レビューの答え")
            lines += [
                f"  - {_cell(c['note'], 300)} — 答え: {_cell(c['why'], 500)}" for c in cycle.checks
            ]
        lines.append("")
    return ["## 採用した変更の根拠", "", *lines] if lines else []


def _adopted(state: State) -> list[str]:
    lines = []
    for cycle in state.cycles:
        if cycle.outcome == ADOPTED and cycle.attention:
            lines.append(f"- {cycle.number} {_cell(cycle.title)}")
            lines += [f"  - {_cell(item, 400)}" for item in cycle.attention]
    return ["## とくに見てほしい変更", "", *lines, ""] if lines else []


def write_report(ws: Workspace, store: Store, state: State) -> None:
    write_atomic(store.home / "report.md", render(ws, store, state))
