"""実行記録（result.json）の、コアごとに違う読み方。

セッションの全文の開き方（`TRANSCRIPT_CORES`）と、使用量・トークンの内訳・ツールの失敗のキー
（`CORE_VIEWS`）を持つ。コアを足すときはここに足し、表示は runs.py が行う。
SDK の無い環境でも記録を読めるよう、cores/ の実装は import しない。
"""

from __future__ import annotations

import shlex
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentflow.common.paths import AGENTFLOW_ROOT
from agentflow.common.run_record import IterationRecord

UMBRELLA_ROOT = AGENTFLOW_ROOT.parents[
    1
]  # agent-logs CLI のある uv プロジェクト（editable インストール前提）
FAILED_TOOL_WIDTH = 40


def cut(text: Any, width: int) -> str:
    s = "" if text is None else " ".join(str(text).split())
    return s if len(s) <= width else s[: width - 1] + "…"


# --- セッションの全文の開き方 ---
def transcript(result: dict[str, Any] | None, log_dir: Path) -> dict[str, Any] | None:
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


# --- コアごとの使用量・トークンの内訳・ツールの失敗 ---
@dataclass(frozen=True)
class TokenSplit:
    """usage を「新規の入力・キャッシュの読み取り・出力」に分けるためのキー。"""

    cache_read: str
    input_includes_cache: bool  # input_tokens がキャッシュの読み取りを含むか（含むなら引く）
    cache_write: str | None = None  # input_tokens と別に数える新規の入力


@dataclass(frozen=True)
class CoreView:
    """コアの記録（result.json）の読み方。SDK の無い環境でも読めるよう、Core ではなくここに置く。"""

    unit: str  # 上限が数えている単位
    limit: str | None  # limits のうち、その単位の上限のキー。None は値と並べない
    used: str | None = None  # 値のある extra のキー。None は num_turns
    tokens: TokenSplit | None = None  # None は内訳を出さない
    failures: str | None = None  # ツールの失敗のある extra のキー。None は記録しないコア


CORE_VIEWS: dict[str, CoreView] = {
    # num_turns は並列のツール呼び出しも数え、max_turns を超えうるので並べない
    "claude": CoreView(
        "turns",
        None,
        tokens=TokenSplit("cache_read_input_tokens", False, "cache_creation_input_tokens"),
    ),
    "codex": CoreView(
        "items", "max_items", used="items", tokens=TokenSplit("cached_input_tokens", True)
    ),
    # cursor・copilot は、入力にキャッシュの読み取りを含むかが未確認
    "cursor": CoreView("turns", "max_turns"),
    "copilot": CoreView("turns", "max_turns"),
    "copilot_cli": CoreView(
        "turns",
        "max_turns",
        tokens=TokenSplit("cache_read_tokens", True),
        failures="tool_failures",
    ),
    "cline": CoreView(
        "iterations",
        "max_iterations",
        tokens=TokenSplit("cache_read_tokens", True),
        failures="tool_errors",
    ),
    "agy": CoreView(
        "steps",
        "max_steps",
        used="steps",
        tokens=TokenSplit("cache_read_tokens", False),
        failures="tool_errors",
    ),
}
DEFAULT_VIEW = CoreView("turns", None)


def _view(result: dict[str, Any]) -> CoreView:
    return CORE_VIEWS.get(result.get("core") or "", DEFAULT_VIEW)


def used_cell(result: dict[str, Any]) -> str:
    """上限が数えている単位での使用量（`24/80 steps`）。上限の記録が無ければ値だけ、値が無ければ `-`。"""
    view = _view(result)
    value = (result.get("extra") or {}).get(view.used) if view.used else result.get("num_turns")
    if value is None:
        return "-"
    limit = (result.get("limits") or {}).get(view.limit) if view.limit else None
    return f"{value} {view.unit}" if limit is None else f"{value}/{limit} {view.unit}"


@dataclass(frozen=True)
class Tokens:
    """トークンの合計と内訳。split（新規の入力・キャッシュの読み取り・出力）は分からなければ None。"""

    total: int | None
    split: tuple[int, int, int] | None = None

    def text(self) -> str:
        if self.total is None:
            return "-"
        if self.split is None:
            return f"{self.total:,}"
        new, cached, output = self.split
        return f"{self.total:,}（新規の入力 {new:,}・キャッシュの読み取り {cached:,}・出力 {output:,}）"


def tokens(result: dict[str, Any]) -> Tokens:
    """1 反復のトークン。内訳が分かるコアの合計は内訳の和（0.2.30 以前の agy の記録もほかのコアと比べられる）。"""
    usage = result.get("usage") or {}
    total = usage.get("total_tokens")
    keys = _view(result).tokens
    if keys is None:
        return Tokens(total)
    needed = ["input_tokens", keys.cache_read, "output_tokens"]
    if keys.cache_write is not None:
        needed.append(keys.cache_write)
    if any(usage.get(k) is None for k in needed):
        return Tokens(total)  # 欠けたキーを 0 とみなすと、内訳が実際と違って見える
    new, cached, output = (usage[k] for k in needed[:3])
    if keys.input_includes_cache:
        new -= cached
    if keys.cache_write is not None:
        new += usage[keys.cache_write]
    if new < 0:
        return Tokens(total)
    return Tokens(new + cached + output, (new, cached, output))


def run_tokens(iterations: list[IterationRecord]) -> Tokens:
    """実行全体のトークン（やり直す前に失敗した呼び出しも足す）。内訳の分からないものが混じれば合計だけにする。

    meta.json の totals.usage は、コアが混在するとキーの意味が混ざるので使わない。
    """
    calls = [r for it in iterations for r in (*it.retries, it.result) if r is not None]
    parts = [tokens(r) for r in calls]
    totals = [p.total for p in parts if p.total is not None]
    if not totals:
        return Tokens(None)
    splits = [p.split for p in parts if p.split is not None]
    if len(splits) < len(parts):
        return Tokens(sum(totals))
    new, cached, output = (sum(column) for column in zip(*splits, strict=True))
    return Tokens(sum(totals), (new, cached, output))


def tool_failures(result: dict[str, Any]) -> tuple[int, str] | None:
    """ツールの失敗の（件数, ツールごとの内訳）。失敗を記録しないコアと timeout の回は None。"""
    key = _view(result).failures
    # timeout の結果は共通層が作り、コアが数えた失敗は入らない
    if key is None or result.get("status") == "timeout":
        return None
    recorded = (result.get("extra") or {}).get(key)
    if not recorded:
        return 0, ""  # 0 件のときコアはキーを書かない
    if isinstance(recorded, int):
        return recorded, ""  # copilot_cli は件数だけ
    names = Counter(cut(str(entry).partition(": ")[0], FAILED_TOOL_WIDTH) for entry in recorded)
    return len(recorded), "・".join(f"{name} {n}" for name, n in names.most_common())


def failures_text(count: int, names: str) -> str:
    return f"{count} 件（{names}）" if names else f"{count} 件"
