"""プランのファイルを読む（書かない）。

書き方の正本は、作業先の `plans/AGENTS.md` から辿れるガイド。ここでは、次に何をするかを決めるのに要るもの
（frontmatter の `status` と `steps`、作業単位のチェック）だけを読む。アンブレラの `lint_plans.py` は
import しない（アンブレラの外でも動かすため）。読み方が合うことは test_plan_file.py が確かめる。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

OVERVIEW = "00-overview.md"
PLANS_DIR = "plans"
RULES_FILE = "AGENTS.md"
STATES = ("todo", "in-progress", "paused", "done")
UNITS_SECTION = "作業単位"
FILES_SECTION = "触るファイル"
WRAP_UP = "wrap-up"
SHAPE = f"""\
概要（単一ファイルならそのファイル）の先頭に要る形:
---
type: Plan
status: ready
steps:
  01-first: todo
  99-wrap-up: todo
---
steps は、ステップの名前と状態（{" / ".join(STATES)}）を実行順に並べる。最後は締め（報告と後片付け）のステップで、実装されない。
status は、始める前なら ready、途中まで進んでいれば implementing- で始まる値にする。"""
_NOT_PLANS = {"agents.md", "claude.md", "readme.md"}

_FRONTMATTER = re.compile(r"^---\n(.*?)\n---", re.DOTALL)
_NESTED = re.compile(r"^\s+([^\s:][^:]*?)\s*:(?:\s+(.*))?$")
_SCALAR = re.compile(r"^([\w-]+):\s*(.*)$")
_CHECKBOX = re.compile(r"^\s*[-*+] \[([ xX])\]")


class PlanError(ValueError):
    """プランとして読めない。"""


def read_text(path: Path) -> str:
    """改行を LF にそろえて読む（Windows の autocrlf で、内容が変わったと取り違えないように）。"""
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def parse_frontmatter(text: str) -> dict[str, str | dict[str, str]]:
    """スカラーと、1 段だけの入れ子（`steps`）を読む。リストは使わないので読み飛ばす。"""
    match = _FRONTMATTER.match(text.replace("\r\n", "\n"))
    if match is None:
        return {}
    values: dict[str, str | dict[str, str]] = {}
    current = ""
    for raw in match[1].split("\n"):
        line = re.sub(r"(^|\s+)#.*$", "", raw).rstrip()
        if scalar := _SCALAR.match(line):
            current = scalar[1]
            values[current] = scalar[2].strip()
        elif current and (nested := _NESTED.match(line)) and not line.lstrip().startswith("- "):
            table = values[current]
            if table == "":
                table = values[current] = {}
            if isinstance(table, dict):
                table.setdefault(nested[1].strip("'\""), (nested[2] or "").strip().strip("'\""))
    return values


@dataclass(frozen=True)
class Plan:
    path: Path
    """概要（`00-overview.md`）か、単一ファイルのプラン。"""

    status: str
    steps: dict[str, str]
    """ステップ → 状態。並びが実行順。"""

    has_thread: bool = False
    """スレッドに所属するプラン。削除の確認はスレッドのクローズ時なので、報告だけで終える。"""

    units: dict[str, int] = field(default_factory=dict)
    """ステップ → チェックの付いた作業単位の数。"""

    ends_with_wrap_up: bool = True
    """最後のステップが締めに見えるか。見えなければ、実装されないことを承認のときに知らせる。"""

    digest: str = ""
    """本文の要約値。承認した内容から変わったかを見る。"""

    @property
    def is_folder(self) -> bool:
        return self.path.name == OVERVIEW

    @property
    def location(self) -> Path:
        """人に見せる場所（フォルダ方式はフォルダ）。"""
        return self.path.parent if self.is_folder else self.path

    def files(self, workdir: Path) -> Path:
        """Git の一覧から除くときのパス。workdir の直下に置いた概要では、全部を除かないように、そのファイルだけ。"""
        return self.path if self.location == workdir.resolve() else self.location

    @property
    def last_step(self) -> str:
        return list(self.steps)[-1] if self.steps else ""

    @property
    def started(self) -> bool:
        return any(state != "todo" for state in self.steps.values())

    @property
    def finished(self) -> bool:
        return bool(self.steps) and all(state == "done" for state in self.steps.values())

    @property
    def open_steps(self) -> list[str]:
        """終わっていないステップ（最後のステップを除く）。"""
        return [name for name in list(self.steps)[:-1] if self.steps[name] != "done"]

    def format_steps(self) -> str:
        return "\n".join(f"  {name}: {state}" for name, state in self.steps.items()) or "  （無し）"


def locate(workdir: Path, given: str | Path) -> Path:
    """プランの指定（フォルダ・概要・単一ファイル。相対なら workdir から）を、概要のパスにする。

    workdir の外と、無いファイルは PlanError。
    """
    path = (workdir / given).resolve()
    if path.is_dir():
        path = path / OVERVIEW
    elif path.name != OVERVIEW and (path.parent / OVERVIEW).is_file():
        path = path.parent / OVERVIEW  # ステップのファイルを渡された
    if not path.is_relative_to(workdir.resolve()):
        raise PlanError(f"プランが作業ディレクトリの外にあります: {path}")
    if not path.is_file():
        raise PlanError(f"プランがありません: {path}")
    return path


def nearby_rules(workdir: Path, plan: Path) -> list[str]:
    """プランのフォルダから上へたどって見つかる AGENTS.md（近い順。workdir からの相対パス）。

    workdir の直下のものは入れない。プランのルールとは限らず、普段の指示として別に読まれる。
    """
    root, found = workdir.resolve(), []
    for folder in plan.resolve().parents:
        if folder == root or not folder.is_relative_to(root):
            break
        if (folder / RULES_FILE).is_file():
            found.append((folder / RULES_FILE).relative_to(root).as_posix())
    return found


def load(path: Path) -> Plan:
    """プランを読む。形が合わなければ PlanError。"""
    try:
        head = parse_frontmatter(read_text(path))
        files = sorted(path.parent.glob("*.md")) if path.name == OVERVIEW else [path]
        texts = {file: read_text(file) for file in files}
    except (OSError, UnicodeDecodeError) as exc:
        raise PlanError(f"プランを読めません: {exc}") from exc
    if head.get("type") != "Plan":
        raise PlanError(
            f"プランではありません（frontmatter の type が Plan でない）: {path}\n{SHAPE}"
        )
    steps, status = head.get("steps"), head.get("status")
    steps = steps if isinstance(steps, dict) else {}
    unknown = [f"{name}: {state}" for name, state in steps.items() if state not in STATES]
    if unknown:
        raise PlanError(f"steps の値が不正です（{', '.join(unknown)}）: {path}\n{SHAPE}")
    digest = hashlib.sha256()
    for file, text in texts.items():
        digest.update(f"{file.name}\0{text}\0".encode())
    return Plan(
        path=path,
        status=status if isinstance(status, str) else "",
        steps=dict(steps),
        has_thread="thread" in head,
        units={file.stem: checked_units(text) for file, text in texts.items()},
        ends_with_wrap_up=_ends_with_wrap_up(path, steps, texts),
        digest=digest.hexdigest(),
    )


def _ends_with_wrap_up(path: Path, steps: dict[str, str], texts: dict[Path, str]) -> bool:
    """名前が wrap-up で終わり、そのファイルに実装ステップの節が無いか。

    単一ファイルのプランは名前だけで見る（本体に「触るファイル」が必ずあるため）。
    """
    if not steps:
        return True  # 足りないことは別に知らせる
    last = list(steps)[-1]
    if not last.endswith(WRAP_UP):
        return False
    text = texts.get(path.parent / f"{last}.md", "") if path.name == OVERVIEW else ""
    headings = [line[3:].strip() for line in text.split("\n") if line.startswith("## ")]
    return not any(heading.startswith((FILES_SECTION, UNITS_SECTION)) for heading in headings)


def checked_units(text: str) -> int:
    """「作業単位」の節で、チェックの付いた項目の数。"""
    count, inside = 0, False
    for line in text.split("\n"):
        if line.startswith("## "):
            inside = line[3:].strip().startswith(UNITS_SECTION)
        elif inside and (box := _CHECKBOX.match(line)):
            count += box[1] != " "
    return count


def find_plans(workdir: Path) -> set[str]:
    """`plans/` にあるプラン（workdir からの相対パス）。"""
    root = workdir / PLANS_DIR
    files = [*root.glob(f"*/{OVERVIEW}"), *root.glob("*.md")]
    return {
        file.relative_to(workdir).as_posix()
        for file in files
        if file.name.lower() not in _NOT_PLANS
        and parse_frontmatter(file.read_text(encoding="utf-8", errors="replace")).get("type")
        == "Plan"
    }
