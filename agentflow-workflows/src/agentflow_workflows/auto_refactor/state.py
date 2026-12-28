"""キャンペーンの状態と証跡の置き場所。

``<evidence>/<id>/`` に次を置く。クローンの外にあるので、クローンを消しても残る。

- ``state.json`` — 再開に使う状態。別名で書いてから置き換えるので、途中で落ちても壊れない
- ``baseline.json`` — 変更前の解析とテストの結果。節目で要るようになった分を、測るたびに足す
- ``decisions.jsonl`` — 見送り・破棄の台帳
- ``cycles/NN/``・``scouts/`` — 仕様・差分・ゲート・レビュー
- ``agents/`` — agentflow の記録（``agentflow-workflows runs show --log-dir`` で読める）
- ``report.md`` — まとめ
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentflow_workflows.auto_refactor.workspace import WorkspaceError

ADOPTED, SKIPPED, DISCARDED, REVERTED, RUNNING = (
    "adopted",
    "skipped",
    "discarded",
    "reverted",
    "running",
)
RUN, COMBINE = "run", "combine"  # 状態の種類
COMBINED = "combined"  # combine が検査を通った


@dataclass
class Cycle:
    """候補 1 件の処理。"""

    number: int
    candidate: dict
    outcome: str = RUNNING
    reason: str = ""
    title: str = ""
    calls: list[dict] = field(default_factory=list)
    commits: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    attention: list[str] = field(default_factory=list)  # 人にとくに見てほしいこと
    evidence: dict[str, list[str]] = field(default_factory=dict)  # 採用してよいと言える根拠
    checks: list[dict] = field(
        default_factory=list
    )  # 確認事項の文（note）と、レビューの答え（why）
    notes: list[str] = field(default_factory=list)
    # 途中の不合格を起きた順に。step・attempt・problems・answer（何も変えなかったときの、その役の答え）
    failures: list[dict] = field(default_factory=list)
    seconds: float = 0.0
    source: dict = field(default_factory=dict)  # combine が集めた元の run（campaign・cycle）

    @property
    def repo(self) -> str:
        return self.candidate["repo"]

    @property
    def cost(self) -> float:
        return sum(call["cost_usd"] for call in self.calls)


@dataclass(frozen=True)
class Focus:
    """直す場所の指定。空なら全体から選ぶ。選ぶ範囲だけを変え、判定の基準は変えない。"""

    packages: tuple[str, ...] = ()
    function: str = ""  # ``パス::関数``（メソッドは ``パス::クラス.メソッド``）
    problem: str = ""  # 直したい問題の説明文。packages の 1 つと組で使う

    def __bool__(self) -> bool:
        return bool(self.packages or self.function)

    @classmethod
    def from_dict(cls, data: dict) -> Focus:
        return cls(**{**data, "packages": tuple(data.get("packages", ()))})


ANYWHERE = Focus()


@dataclass
class State:
    id: str
    base: dict[str, str]  # 開始時の各リポジトリのコミット
    heads: dict[str, str]  # 最後に採用した時点
    good: dict[str, str]  # 最後に節目の検査を通った時点
    cycles: list[Cycle] = field(default_factory=list)
    pool: list[dict] = field(default_factory=list)  # まだ使っていない設計の候補
    scouted: dict[str, str] = field(default_factory=dict)  # パッケージ → 読んだときの内容
    scout_calls: list[dict] = field(default_factory=list)
    bugs: list[dict] = field(default_factory=list)  # リファクタとして扱わない、不具合らしいもの
    dropped: list[dict] = field(default_factory=list)  # 候補にしなかった scout の答えと理由
    runs: list[str] = field(default_factory=list)  # agentflow の run_id
    seconds: float = 0.0
    inflight: dict | None = None  # 呼び出し中のエージェント
    stop_reason: str = ""
    stop_detail: str = ""
    totals: dict = field(default_factory=dict)  # 全体の指標の前後
    uncompared: list[str] = field(default_factory=list)  # 節目で比べないもの
    focus: Focus = ANYWHERE  # 開始時に決め、再開では変えない
    kind: str = RUN

    @property
    def cost(self) -> float:
        calls = [*self.scout_calls, *(c for cycle in self.cycles for c in cycle.calls)]
        return sum(call["cost_usd"] for call in calls)

    @property
    def finished(self) -> list[Cycle]:
        return [cycle for cycle in self.cycles if cycle.outcome != RUNNING]

    @property
    def current(self) -> Cycle | None:
        return next((cycle for cycle in self.cycles if cycle.outcome == RUNNING), None)

    def unchecked(self) -> list[Cycle]:
        """最後の節目より後に採用したもの。"""
        if self.good == self.heads:
            return []  # 最後が採用ではなく、人が足したコミットのこともある
        adopted = [cycle for cycle in self.cycles if cycle.outcome == ADOPTED]
        checked = set(self.good.values())
        last = max((i for i, c in enumerate(adopted) if c.commits[-1] in checked), default=-1)
        return adopted[last + 1 :]

    @property
    def passed(self) -> bool:
        """combine の検査を通ったか。"""
        return self.stop_reason == COMBINED

    def has_extra_commits(self) -> bool:
        """採用のほかに、人が足したコミットがあるか。"""
        adopted = {c.repo: c.commits[-1] for c in self.cycles if c.outcome == ADOPTED}
        return self.heads != {**self.base, **adopted}

    @classmethod
    def from_dict(cls, data: dict) -> State:
        cycles = [Cycle(**cycle) for cycle in data.pop("cycles")]
        focus = Focus.from_dict(data.pop("focus", {}))  # 指定ができる前の状態には無い
        return cls(cycles=cycles, focus=focus, **data)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def write_json(path: Path, data: Any) -> None:
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@dataclass(frozen=True)
class Store:
    """1 キャンペーンの証跡のフォルダ。"""

    home: Path

    @property
    def log_file(self) -> Path:
        return self.home / "agents" / "agent.jsonl"

    @property
    def decisions(self) -> Path:
        return self.home / "decisions.jsonl"

    def cycle_dir(self, number: int) -> Path:
        return self.home / "cycles" / f"{number:02d}"

    def exists(self) -> bool:
        return (self.home / "state.json").is_file()

    def save(self, state: State) -> None:
        write_json(self.home / "state.json", dataclasses.asdict(state))

    def load(self) -> State:
        path = self.home / "state.json"
        try:
            return State.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise WorkspaceError(f"キャンペーンの状態を読めません: {path}: {exc}") from exc

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """同じキャンペーンの二重起動を止める。プロセスが落ちれば OS が外す。"""
        import fcntl  # Windows には無い。先頭で読むと、--help も出せない

        self.home.mkdir(parents=True, exist_ok=True)
        with (self.home / "lock").open("w") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise WorkspaceError(f"ほかのプロセスが実行中です: {self.home.name}") from exc
            yield
