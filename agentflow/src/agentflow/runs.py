"""反復ワークフローの実行記録（logs/runs/<run_id>/ と agent.jsonl）を引く CLI。

    agentflow runs list [--limit N] [--workflow W]
    agentflow runs show <run_id|前方一致>
    agentflow runs show <run_id> --iteration N [--events] [--prompt]

CLI を入れずに起動するときは `python -m agentflow.runs ...`。

どのコマンドも --json で機械向けの出力（切り詰めなし）。読むログの場所はワークフローと同じ解決順
（--log-dir → AGENTFLOW_LOG_DIR → <project_root>/.agentflow/logs/。common/paths.py）で、--log-file で
agent.jsonl（とその親の runs/）を直接指定もできる。
セッションの全文は読み込まず、agent-logs CLI の開き方を案内する。
"""

from __future__ import annotations

import argparse
import difflib
import json
import shlex
import sys
from pathlib import Path
from collections.abc import Callable, Sequence
from typing import Any

from agentflow.common.cli import PROG
from agentflow.common.handoff import NEXT_FILE
from agentflow.common.paths import AGENTFLOW_ROOT, log_file_in, resolve_log_dir
from agentflow.common.run_record import (
    PROMPT_FILE,
    SNAPSHOTS,
    SYSTEM_PROMPT_FILE,
    VERIFY_LOG_FILE,
    IterationRecord,
    RunNotFound,
    agent_records,
    find_commits,
    list_run_dirs,
    read_events,
    read_iterations,
    read_meta,
    resolve_run_dir,
)
from agentflow.common.todo import load_todo_state, newly_done_titles

UMBRELLA_ROOT = AGENTFLOW_ROOT.parents[
    1
]  # agent-logs CLI のある uv プロジェクト（editable インストール前提）
GOAL_WIDTH = 40
VERIFY_SUMMARY_WIDTH = 48
FINAL_NEXT_LINES = 20


# --- 表示の小道具 ---
def _cut(text: Any, width: int) -> str:
    s = "" if text is None else " ".join(str(text).split())
    return s if len(s) <= width else s[: width - 1] + "…"


def _cost(value: float | None) -> str:
    return "-" if value is None else f"${value:.4f}"


def _table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [
        max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)
    ]
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=True)).rstrip()]
    lines += [
        "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() for row in rows
    ]
    return "\n".join(lines)


def _commit_cell(it: IterationRecord) -> str:
    if not it.has_commit_file:
        return "-"
    if it.commit is None:
        return "差分なし"
    cell = str(it.commit.get("hash") or "?")[:8]
    ins, dels = it.commit.get("insertions"), it.commit.get("deletions")
    if ins is not None or dels is not None:
        cell += f" +{ins or 0}/-{dels or 0}"
    return cell


def _command_status(c: dict[str, Any]) -> str:
    """verify.json の commands の 1 件の終わり方。"""
    if c.get("timed_out"):
        return "タイムアウト"
    if c.get("error"):
        return f"起動できません: {c['error']}"
    return f"終了コード {c.get('exit_code')}"


def _failed_command(verify: dict[str, Any]) -> dict[str, Any] | None:
    """verify.json の commands のうち失敗したもの（最初の失敗で止まるので最初の非 0）。"""
    return next(
        (
            c
            for c in verify.get("commands") or []
            if isinstance(c, dict) and c.get("exit_code") != 0
        ),
        None,
    )


def _verify_cell(it: IterationRecord) -> str:
    """pass / fail に要約を添える。

    失敗なら、失敗したコマンドと終わり方（verify.json の commands）。成功のときと commands の無い古い記録は、
    tail の最後の空でない行（pytest なら件数）。
    """
    if it.verify is None:
        return "-"
    ok = it.verify.get("ok")
    cell = "pass" if ok is True else "fail" if ok is False else "?"
    failed = _failed_command(it.verify) if ok is False else None
    if failed is not None:
        command = _cut(failed.get("command"), VERIFY_SUMMARY_WIDTH)
        return f"{cell} ({command} — {_command_status(failed)})"
    lines = [line for line in str(it.verify.get("tail") or "").splitlines() if line.strip()]
    summary = lines[-1].strip().strip("=").strip() if lines else ""
    return f"{cell} ({_cut(summary, VERIFY_SUMMARY_WIDTH)})" if summary else cell


def _model_mismatches(
    meta: dict[str, Any], iterations: list[IterationRecord]
) -> list[dict[str, Any]]:
    """meta.json の configured_models と、反復で実際に使ったエイリアスが違うもの。

    コンポーネントと使ったエイリアスごとに 1 件（反復の番号のリスト付き）。configured_models の無い記録
    （--model で上書きした実行・古い記録・todo_runner）は空。
    """
    configured = meta.get("configured_models") or {}
    found: dict[tuple[str, str], list[int]] = {}
    for it in iterations:
        r = it.result or {}
        component, alias = r.get("component"), r.get("alias")
        expected = configured.get(component)
        if expected and alias and alias != expected:
            found.setdefault((component, alias), []).append(it.number)
    return [
        {"component": c, "configured": configured[c], "used": a, "iterations": numbers}
        for (c, a), numbers in found.items()
    ]


def _last_verify_failed(iterations: list[IterationRecord]) -> IterationRecord | None:
    """最後に検証した反復の検証が失敗していれば、その反復。"""
    last = next((it for it in reversed(iterations) if it.verify is not None), None)
    if last is not None and last.verify is not None and last.verify.get("ok") is False:
        return last
    return None


def _newly_done(it: IterationRecord) -> list[str] | None:
    """before/ と after/ の todo.json から新しく done になったタスク。数えられない回は None。"""
    after = load_todo_state(it.path / "after")
    if after is None or after["parse_error"]:
        return None
    return newly_done_titles(load_todo_state(it.path / "before"), after)


def _done_cell(titles: list[str] | None) -> str:
    return "-" if titles is None else f"+{len(titles)}"


def _final_next(iterations: list[IterationRecord]) -> str | None:
    """after/ を持つ最後の反復の after/NEXT.md（空なら None）。"""
    last = next((it for it in reversed(iterations) if (it.path / "after").is_dir()), None)
    if last is None:
        return None
    path = last.path / "after" / NEXT_FILE
    text = path.read_text(encoding="utf-8", errors="replace").strip() if path.is_file() else ""
    return text or None


def _outcome_cell(it: IterationRecord) -> str:
    """result.json の status（最後の検証の修正反復なら `（修正）` を添える）。無い回は stop.json の理由
    （prepare で止まった回）、それも無ければ none。"""
    if it.result is not None:
        status = it.result.get("status") or "-"
        return f"{status}（修正）" if it.result.get("fix_final_verify") else status
    if it.stop is not None:
        return f"stop: {it.stop.get('reason') or '?'}"
    return "none"


def _transcript(result: dict[str, Any] | None, log_dir: Path) -> dict[str, Any] | None:
    """session_id ごとの全文の開き方。session_id が無ければ None。

    log_dir はコアの専用 home が result に記録されていないときの既定の置き場（実行記録のログディレクトリ）。
    """
    if not result or not result.get("session_id"):
        return None
    session_id, core = result["session_id"], result.get("core")
    opener = TRANSCRIPT_CORES.get(core or "")
    how = opener(result, log_dir) if opener else {}
    return {
        "session_id": session_id,
        "core": core,
        "command": how.get("command"),
        "path": how.get("path"),
    }


def _claude_transcript(result: dict[str, Any], log_dir: Path) -> dict[str, str]:
    del log_dir
    return {
        "command": f"uv run --project {UMBRELLA_ROOT} agent-logs show claude:{result['session_id']}"
    }


def _copilot_cli_transcript(result: dict[str, Any], log_dir: Path) -> dict[str, str]:
    home = (result.get("extra") or {}).get("copilot_home") or log_dir / "copilot_cli_home"
    return {"path": str(Path(home) / "session-state" / result["session_id"] / "events.jsonl")}


def _agy_transcript(result: dict[str, Any], log_dir: Path) -> dict[str, str]:
    return {
        "command": f"uv run --project {UMBRELLA_ROOT} agent-logs show antigravity:{result['session_id']}"
    }


def _codex_transcript(result: dict[str, Any], log_dir: Path) -> dict[str, str]:
    home = (result.get("extra") or {}).get("codex_home") or log_dir / "codex_home"
    return {
        "command": f"AGENT_LOGS_CODEX_DIR={shlex.quote(str(home))} uv run --project {shlex.quote(str(UMBRELLA_ROOT))} agent-logs show {shlex.quote('codex:' + result['session_id'])}"
    }


def _cline_transcript(result: dict[str, Any], log_dir: Path) -> dict[str, str]:
    home = (result.get("extra") or {}).get("cline_home") or log_dir / "cline_home"
    return {"path": str(Path(home) / f"{result['session_id']}.jsonl")}


TRANSCRIPT_CORES: dict[str, Callable[[dict[str, Any], Path], dict[str, str]]] = {
    "claude": _claude_transcript,
    "codex": _codex_transcript,
    "cline": _cline_transcript,
    "copilot_cli": _copilot_cli_transcript,
    "agy": _agy_transcript,
}


def _summary(run_dir: Path) -> dict[str, Any]:
    meta = read_meta(run_dir)
    return {
        "run_id": meta.get("run_id", run_dir.name),
        "workflow": meta.get("workflow"),
        "started_at": meta.get("started_at"),
        "finished_at": meta.get("finished_at"),
        "iterations": len(read_iterations(run_dir)),
        "exit_code": meta.get("exit_code"),
        "stop_reason": meta.get("stop_reason"),
        "cost_usd": (meta.get("totals") or {}).get("cost_usd"),
        "goal": meta.get("goal"),
        "run_dir": str(run_dir),
    }


# --- list ---
def cmd_list(args: argparse.Namespace) -> None:
    summaries = [_summary(d) for d in list_run_dirs(args.log_file)]
    if args.workflow:
        summaries = [s for s in summaries if s["workflow"] == args.workflow]
    summaries = summaries[: args.limit]
    if args.json:
        print(json.dumps(summaries, ensure_ascii=False, indent=2))
        return
    if not summaries:
        print("実行記録がありません。")
        return
    rows = [
        [
            s["run_id"],
            s["workflow"] or "?",
            s["started_at"] or "?",
            str(s["iterations"]),
            s["stop_reason"] or ("実行中/中断" if s["finished_at"] is None else "?"),
            _cost(s["cost_usd"]),
            _cut(s["goal"], GOAL_WIDTH),
        ]
        for s in summaries
    ]
    print(_table(["RUN_ID", "WORKFLOW", "STARTED", "ITER", "STOP", "COST", "GOAL"], rows))


# --- show ---
def _print_run_header(run_id: str, run_dir: Path, meta: dict[str, Any]) -> None:
    """実行の見出し（実行 ID から上限まで）を出す。"""
    totals = meta.get("totals") or {}
    git = meta.get("git") or {}
    print(f"実行 ID: {run_id}")
    print(f"記録: {run_dir}")
    print(f"ワークフロー: {meta.get('workflow')}  workdir: {meta.get('workdir')}")
    print(f"目標: {_cut(meta.get('goal'), 200)}")
    print(f"開始: {meta.get('started_at')}  終了: {meta.get('finished_at') or '（未記録）'}")
    if meta.get("resumed_from"):
        print(
            f"続き: {meta['resumed_from']}（この実行は、その実行の todo.json の続きから始まった）"
        )
    print(
        f"exit_code: {meta.get('exit_code')}  stop_reason: {meta.get('stop_reason')}"
        + (f"  error: {_cut(meta.get('error'), 120)}" if meta.get("error") else "")
    )
    print(
        f"合計: 反復 {totals.get('iterations', 0)}  コスト {_cost(totals.get('cost_usd'))}"
        f"  トークン {(totals.get('usage') or {}).get('total_tokens', '-')}"
    )
    if git:
        print(f"Git: branch={git.get('branch')} head={str(git.get('head') or '')[:12]}")
    if meta.get("limits"):
        print("上限: " + " ".join(f"{k}={v}" for k, v in meta["limits"].items()))


def _print_model_mismatches(mismatches: list[dict[str, Any]]) -> None:
    """設定と実際のモデルが違う旨の注意を出す。"""
    for m in mismatches:
        numbers = "・".join(f"{n:02d}" for n in m["iterations"])
        print(
            f"注意: components.{m['component']}.model={m['configured']} だが、"
            f"反復 {numbers} は {m['used']} で実行された（タスクの model が設定より優先される）"
        )


def _iteration_row(it: IterationRecord, titles: list[str] | None) -> list[str]:
    """反復の表の 1 行分のセルを返す。"""
    r = it.result or {}
    return [
        f"{it.number:02d}",
        r.get("component") or "-",
        _cut(r.get("model") or r.get("alias"), 28) or "-",
        _outcome_cell(it),
        _done_cell(titles),
        str(r.get("num_turns") if r.get("num_turns") is not None else "-"),
        _cost(r.get("cost_usd")),
        str(r.get("session_id") or "-")[:8],
        _commit_cell(it),
        _verify_cell(it),
    ]


def _print_iterations(
    iterations: list[IterationRecord], newly_done: dict[int, list[str] | None]
) -> None:
    """反復の表を出す。"""
    rows = [_iteration_row(it, newly_done[it.number]) for it in iterations]
    print(
        _table(
            [
                "#",
                "COMPONENT",
                "MODEL",
                "OUTCOME",
                "DONE",
                "TURNS",
                "COST",
                "SESSION",
                "COMMIT",
                "VERIFY",
            ],
            rows,
        )
    )


def _print_iteration_warnings(
    meta: dict[str, Any],
    iterations: list[IterationRecord],
    newly_done: dict[int, list[str] | None],
) -> None:
    """反復の表の下に出す警告（まとめて done・最後の検証失敗）。"""
    for number, titles in newly_done.items():
        if titles and len(titles) >= 2:
            print(f"警告: 反復 {number:02d} で {len(titles)} 件まとめて done")
    failed_last = _last_verify_failed(iterations)
    if meta.get("stop_reason") == "all_done" and failed_last is not None:
        print(
            f"警告: 最後の検証（反復 {failed_last.number:02d}）が失敗したまま全タスクが完了しました"
            f"（{_verify_cell(failed_last)}）"
        )


def _iteration_data(it: IterationRecord, titles: list[str] | None) -> dict[str, Any]:
    """--json の iterations の 1 件分の dict を返す。"""
    return {
        "number": it.number,
        "result": it.result,
        "commit": it.commit,
        "has_commit_file": it.has_commit_file,
        "verify": it.verify,
        "stop": it.stop,
        "newly_done": titles,
    }


def _print_commits(commits: list[dict[str, Any]]) -> None:
    """コミットの節を出す。空なら何も出さない。"""
    if commits:
        print("\nコミット:")
        for c in commits:
            label = "取り込み" if c["kind"] == "merged" else "反復"
            print(f"  {c['hash'][:10]} [{label}] {_cut(c['subject'], 80)}")


def _print_transcripts(transcripts: list[dict[str, Any]]) -> None:
    """セッションの全文の節を出す。空なら何も出さない。"""
    if transcripts:
        print("\nセッションの全文:")
        for t in transcripts:
            how = t["command"] or t["path"] or "なし（--iteration N --events を見る）"
            print(f"  {t['session_id'][:8]} ({t['core']}): {how}")


def _print_final_next(final_next: str | None) -> None:
    """最後の NEXT.md の節を出す。無ければ何も出さない。"""
    if final_next:
        lines = final_next.splitlines()
        print("\n最後の NEXT.md:")
        print("\n".join("  " + line for line in lines[:FINAL_NEXT_LINES]))
        if len(lines) > FINAL_NEXT_LINES:
            print(f"  …（残り {len(lines) - FINAL_NEXT_LINES} 行。--json で全文）")


def cmd_show(args: argparse.Namespace) -> None:
    run_dir = resolve_run_dir(args.run_id, args.log_file)
    if args.iteration is not None:
        show_iteration(run_dir, args)
        return
    meta = read_meta(run_dir)
    run_id = meta.get("run_id", run_dir.name)
    iterations = read_iterations(run_dir)
    git = meta.get("git") or {}
    commits = find_commits(run_id, git.get("common_dir"))
    transcripts = [t for it in iterations if (t := _transcript(it.result, args.log_file.parent))]
    newly_done = {it.number: _newly_done(it) for it in iterations}
    final_next = _final_next(iterations)
    mismatches = _model_mismatches(meta, iterations)

    if args.json:
        data = {
            "meta": meta,
            "run_dir": str(run_dir),
            "iterations": [_iteration_data(it, newly_done[it.number]) for it in iterations],
            "final_next": final_next,
            "model_mismatches": mismatches,
            "agent_records": agent_records(run_id, args.log_file),
            "commits": commits,
            "transcripts": transcripts,
        }
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return

    _print_run_header(run_id, run_dir, meta)
    _print_model_mismatches(mismatches)
    print()

    if iterations:
        _print_iterations(iterations, newly_done)
        _print_iteration_warnings(meta, iterations, newly_done)
    else:
        print("（反復の記録なし）")

    _print_commits(commits)
    _print_transcripts(transcripts)
    _print_final_next(final_next)
    print(f"\n反復の詳細: {PROG} runs show {run_id} --iteration N [--events] [--prompt]")


def _state_diffs(it_dir: Path, state_files: list[str]) -> list[dict[str, str]]:
    """state ファイルごとに before→agent（エージェント）と agent→after（after_run）の差分。"""
    diffs = []
    for rel in state_files:
        texts = {}
        for snap in SNAPSHOTS:
            path = it_dir / snap / rel
            texts[snap] = (
                path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
            )
        for a, b, label in (("before", "agent", "エージェント"), ("agent", "after", "after_run")):
            if texts[b] is None and not (it_dir / b).is_dir():
                continue  # その写しが無い回（prepare で止まった・例外）
            if texts[a] == texts[b]:
                continue
            diff = "".join(
                difflib.unified_diff(
                    (texts[a] or "").splitlines(keepends=True),
                    (texts[b] or "").splitlines(keepends=True),
                    fromfile=f"{a}/{rel}" if texts[a] is not None else "/dev/null",
                    tofile=f"{b}/{rel}" if texts[b] is not None else "/dev/null",
                )
            )
            diffs.append({"file": rel, "step": label, "from": a, "to": b, "diff": diff})
    return diffs


def _read_text(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _print_result(it: IterationRecord) -> None:
    """反復の結果を表示する。"""
    if it.result is None and it.stop is not None:
        reason = it.stop.get("reason")
        why = "起動時点で全タスクが完了" if reason == "all_done" else "prepare が中断を返した"
        print(f"結果: なし（stop: {reason}。{why}ため、エージェントを呼ばずに止まった回）")
    elif it.result is None:
        print("結果: なし（prepare で止まったか、コアが例外を投げた回）")
    else:
        r = it.result or {}
        print(
            f"結果: {r.get('status')} ({r.get('terminal_reason')})  component={r.get('component')}"
            f"  alias={r.get('alias')}  core={r.get('core')}  model={r.get('model')}"
        )
        print(
            f"ターン: {r.get('num_turns')}  コスト: {_cost(r.get('cost_usd'))}"
            f"  トークン: {(r.get('usage') or {}).get('total_tokens', '-')}"
        )
        if r.get("violations"):
            print(f"違反: {', '.join(map(str, r['violations']))}")


def _print_commit(it: IterationRecord) -> None:
    """反復のコミットを表示する。"""
    print(f"コミット: {_commit_cell(it)}")
    if it.commit and it.commit.get("subject"):
        print(f"  {it.commit['subject']}")


def _print_verify(it: IterationRecord) -> None:
    """反復の検証結果を表示する。"""
    print(f"検証: {_verify_cell(it)}")
    if it.verify is not None:
        for c in it.verify.get("commands") or []:
            print(f"  $ {c.get('command')}  （{_command_status(c)}、{c.get('duration_s')} 秒）")
        print(f"  全出力: {it.path / VERIFY_LOG_FILE}")
        tail = it.verify.get("tail")
        if tail:
            print("  出力の末尾:")
            print("\n".join("    " + line for line in str(tail).splitlines()))


def _print_state_diffs(diffs: list[dict[str, str]]) -> None:
    """state の変化を表示する。"""
    print("\nstate の変化:" if diffs else "\nstate の変化: なし")
    for d in diffs:
        print(f"--- {d['file']}（{d['step']}）")
        print(d["diff"].rstrip("\n"))


def _print_events(events: list[dict[str, Any]]) -> None:
    """イベントを表示する。"""
    print(f"\nイベント（{len(events)} 件）:")
    for e in events:
        print(f"  {e.get('ts')} [{e.get('kind')}] {e.get('text')}")


def _print_prompts(system_prompt: str | None, prompt: str | None) -> None:
    """プロンプトを表示する。"""
    if system_prompt is not None:
        print("\n=== system_prompt.md ===")
        print(system_prompt.rstrip("\n"))
    print("\n=== prompt.md ===")
    print((prompt or "（なし）").rstrip("\n"))


def show_iteration(run_dir: Path, args: argparse.Namespace) -> None:
    meta = read_meta(run_dir)
    it = next((i for i in read_iterations(run_dir) if i.number == args.iteration), None)
    if it is None:
        raise RunNotFound(f"反復 {args.iteration} の記録がありません: {run_dir}")
    diffs = _state_diffs(it.path, list(meta.get("state_files") or []))
    events = read_events(run_dir, it.number) if args.events or args.json else None
    prompt = _read_text(it.path / PROMPT_FILE) if args.prompt or args.json else None
    system_prompt = _read_text(it.path / SYSTEM_PROMPT_FILE) if args.prompt or args.json else None
    transcript = _transcript(it.result, args.log_file.parent)

    if args.json:
        data = {
            "run_id": meta.get("run_id", run_dir.name),
            "number": it.number,
            "path": str(it.path),
            "result": it.result,
            "commit": it.commit,
            "has_commit_file": it.has_commit_file,
            "verify": it.verify,
            "stop": it.stop,
            "state_diffs": diffs,
            "events": events,
            "prompt": prompt,
            "system_prompt": system_prompt,
            "transcript": transcript,
        }
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return

    print(f"実行 ID: {meta.get('run_id', run_dir.name)}  反復 {it.number:02d}")
    print(f"記録: {it.path}")
    _print_result(it)
    _print_commit(it)
    _print_verify(it)
    if transcript:
        print(
            f"セッションの全文: {transcript['command'] or transcript['path'] or 'なし（--events を見る）'}"
        )

    _print_state_diffs(diffs)

    if args.events:
        _print_events(events or [])
    if args.prompt:
        _print_prompts(system_prompt, prompt)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"{PROG} runs", description="反復ワークフローの実行記録を引く"
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "agent.jsonl と runs/ のあるディレクトリ"
            "（既定: AGENTFLOW_LOG_DIR、無ければ <作業先の Git ルート>/.agentflow/logs）"
        ),
    )
    common.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="agent.jsonl のパス。実行ディレクトリはその親の runs/（--log-dir より優先）",
    )
    common.add_argument(
        "--json", action="store_true", help="機械向けの JSON で出す（切り詰めなし）"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", parents=[common], help="実行を新しい順に一覧する")
    p_list.add_argument("--limit", type=int, default=20, help="表示する件数（既定: 20）")
    p_list.add_argument("--workflow", help="ワークフロー名で絞る")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", parents=[common], help="1 回の実行を表示する")
    p_show.add_argument("run_id", help="run_id かその前方一致")
    p_show.add_argument("--iteration", "-i", type=int, help="この反復の詳細を出す")
    p_show.add_argument("--events", action="store_true", help="（--iteration と）イベントを出す")
    p_show.add_argument(
        "--prompt", action="store_true", help="（--iteration と）渡したプロンプトを出す"
    )
    p_show.set_defaults(func=cmd_show)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(None if argv is None else list(argv))
    if args.log_file is None:
        args.log_file = log_file_in(resolve_log_dir(args.log_dir))
    if args.command == "show" and (args.events or args.prompt) and args.iteration is None:
        parser.error("--events / --prompt は --iteration と一緒に使います")
    try:
        args.func(args)
    except RunNotFound as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
