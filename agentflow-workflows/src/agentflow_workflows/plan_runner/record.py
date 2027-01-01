"""プランごとの記録。プランのファイルだけでは分からないこと（承認、レビューの済み・未済など）を、起動をまたいで持つ。

`<ログディレクトリ>/plans/<最初の run_id>.json`。書くのはアプリだけで、エージェントには書き換えさせない
（`protected_paths`）。シェルからは事前に止められないので、安全の境界ではない。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

RECORDS_DIR = "plans"


@dataclass
class Record:
    file: Path
    """この記録のファイル。中身には入れない。"""

    workdir: str
    request: str
    """元の依頼。引き取ったプランでは空。"""

    start_commit: str
    """最初の起動（引き取りなら、引き取った時点）の HEAD。最後のレビューは、ここからの差分を見る。"""

    adopted: bool = False
    """手で書いた・途中まで進んだプランを引き取ったか。"""

    plan: str | None = None
    """プランのパス（workdir から）。まだ書いていなければ None。"""

    preexisting: list[str] = field(default_factory=list)
    """最初の起動の時点で、作業ツリーに既にあった変更。利用者のものとして触らせない。引き取ったプラン自身は除く。"""

    known_plans: list[str] = field(default_factory=list)
    """最初の起動の時点であったプラン。答えが得られなくても、新しくできたプランを見分ける。"""

    undecided: bool = False
    topic: str = ""
    """題材の決まっていない依頼で、選んだ題材。"""

    done: list[str] = field(default_factory=list)
    """済んだ段階（draft / review / revise / final_review / report）。"""

    findings: list[dict[str, str]] = field(default_factory=list)
    """直していないレビューの指摘。"""

    revision: str = ""
    """承認で「直す」と答えた内容。反映したら空にする。"""

    replan: str = ""
    """残りの組み替えが要る理由。組み替えたら空にする。"""

    blocked: dict[str, str] = field(default_factory=dict)
    """進められないステップ → 理由。ほかが終わってから、まとめて聞く。"""

    guidance: str = ""
    """止まったステップについての、利用者の指示。"""

    note: str = ""
    """起動者が `--note` で添えた補足。全部の役の指示文と、承認の依頼に載せる。"""

    plan_report: dict[str, str] = field(default_factory=dict)
    """プランを書いた役の報告（決定事項・依頼との差・残るリスク）。承認の依頼に載せる。"""

    approved: str | None = None
    """承認したプランの要約値。"""

    delete_approved: bool = False
    final_report: str = ""
    handoff: str = ""
    """直前の役の要約と、後のステップへの影響。"""

    verify_failed: bool = False
    umbrella_commits: list[str] = field(default_factory=list)
    """アンブレラ側で、この作業が作ったコミット。"""

    spent_usd: float = 0.0
    runs: list[str] = field(default_factory=list)
    finished: bool = False

    def mark(self, name: str) -> None:
        if name not in self.done:
            self.done.append(name)

    def save(self) -> None:
        """一時ファイルに書いてから置き換える（途中で止められても、読めない記録を残さない）。"""
        data = {name: value for name, value in asdict(self).items() if name != "file"}
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.file.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, self.file)


def load(file: Path) -> Record:
    """壊れた記録は ValueError。黙って捨てると、承認や費用の累計が失われる。"""
    names = {f.name for f in fields(Record)} - {"file"}
    try:
        data: dict[str, Any] = json.loads(file.read_text(encoding="utf-8"))
        return Record(file=file, **{name: data[name] for name in data if name in names})
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"プランの記録を読めません（{file}）: {exc}") from exc


def find(
    directory: Path, workdir: Path, *, request: str = "", plan: str | None = None
) -> Record | None:
    """終わっていない記録のうち、同じ作業先で、プラン（指定があれば）か依頼が同じ最新のもの。"""
    for file in sorted(directory.glob("*.json"), reverse=True):
        record = load(file)
        if record.finished or record.workdir != str(workdir):
            continue
        if record.plan == plan if plan is not None else record.request == request:
            return record
    return None
