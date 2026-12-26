"""見送り・破棄の台帳。対象のコードが変わるまで、同じ候補を選ばないために使う。

対象は行の内容のハッシュで覚える。ほかの場所の変更で行番号がずれても、同じコードだと分かる。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path

from agentflow_workflows.auto_refactor.config import PROJECT_DIR
from agentflow_workflows.auto_refactor.state import write_atomic

SHARED = PROJECT_DIR / "decisions.jsonl"
MIN_OVERLAP = 0.5  # 根拠の半分以上が重なれば、同じ候補とみなす
Read = Callable[[str], str | None]


@dataclass(frozen=True)
class Anchor:
    """候補の根拠になるコードの範囲（1 始まり、両端を含む）。"""

    path: str
    start: int
    end: int
    digest: str

    def overlaps(self, other: Anchor) -> bool:
        return self.path == other.path and self.start <= other.end and other.start <= self.end


def _digest(lines: list[str]) -> str:
    text = "\n".join(line.rstrip() for line in lines)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def make_anchor(path: str, text: str, start: int, end: int) -> Anchor:
    return Anchor(path, start, end, _digest(text.splitlines()[start - 1 : end]))


def locate(anchor: Anchor, text: str | None) -> Anchor | None:
    """いまの内容の中での位置。無ければ、コードが変わったということ。"""
    lines = (text or "").splitlines()
    size = anchor.end - anchor.start + 1
    starts = [
        i + 1 for i in range(len(lines) - size + 1) if _digest(lines[i : i + size]) == anchor.digest
    ]
    if not starts:
        return None
    start = min(starts, key=lambda s: abs(s - anchor.start))
    return Anchor(anchor.path, start, start + size - 1, anchor.digest)


def locate_all(anchors: list[Anchor], read: Read) -> list[Anchor] | None:
    found = [locate(anchor, read(anchor.path)) for anchor in anchors]
    return None if None in found else found  # type: ignore[return-value]


def overlap(anchors: list[Anchor], others: list[Anchor]) -> float:
    """anchors のうち、others のどれかと重なるものの割合。"""
    hits = sum(any(anchor.overlaps(other) for other in others) for anchor in anchors)
    return hits / len(anchors) if anchors else 0.0


@dataclass(frozen=True)
class Decision:
    kind: str
    title: str
    outcome: str
    reason: str
    campaign: str
    cycle: int
    date: str
    anchors: tuple[Anchor, ...]
    # 引き継がないと決めた判断。候補を除くのには使わず、写し直しても有効にしないために残す。
    excluded: bool = False

    def covers(self, kind: str, anchors: list[Anchor], read: Read) -> bool:
        """この判断がいまも有効で、候補と同じものを指しているか。"""
        if self.excluded or kind != self.kind:
            return False
        live = locate_all(list(self.anchors), read)
        return live is not None and overlap(anchors, live) >= MIN_OVERLAP


def load(*paths: Path) -> list[Decision]:
    decisions = []
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                raw = json.loads(line)
                raw["anchors"] = tuple(Anchor(**anchor) for anchor in raw["anchors"])
                decisions.append(Decision(**raw))
    return decisions


def _line(decision: Decision) -> str:
    data = asdict(decision)
    if not decision.excluded:
        del data["excluded"]
    return json.dumps(data, ensure_ascii=False) + "\n"


def append(path: Path, decisions: list[Decision]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.writelines(_line(decision) for decision in decisions)


def decide(candidate: dict, outcome: str, reason: str, *, campaign: str, cycle: int) -> Decision:
    return Decision(
        kind=candidate["kind"],
        title=candidate["title"],
        outcome=outcome,
        reason=reason,
        campaign=campaign,
        cycle=cycle,
        date=date.today().isoformat(),
        anchors=tuple(Anchor(**anchor) for anchor in candidate["anchors"]),
    )


def share(source: Path, target: Path = SHARED, exclude: Collection[int] = ()) -> tuple[int, int]:
    """キャンペーンの台帳のうち、まだ無いものを、次のキャンペーンにも効く台帳へ写す。

    exclude のサイクルは「引き継がない」と記録する。すでに写したものも、引き継がないほうへ変える。
    足した数と、新しく外した数を返す。
    """
    decisions = load(source)
    if unknown := set(exclude) - {decision.cycle for decision in decisions}:
        numbers = ", ".join(map(str, sorted(unknown)))
        raise ValueError(f"見送り・破棄の記録が無いサイクルです: {numbers}")
    known = {replace(decision, excluded=False): decision.excluded for decision in load(target)}
    merged = dict(known)
    for decision in decisions:
        merged[decision] = decision.cycle in exclude or known.get(decision, False)
    if merged != known:
        lines = [_line(replace(decision, excluded=out)) for decision, out in merged.items()]
        write_atomic(target, "".join(lines))
    dropped = sum(out and not known.get(decision, False) for decision, out in merged.items())
    added = sum(decision not in known and not out for decision, out in merged.items())
    return added, dropped
