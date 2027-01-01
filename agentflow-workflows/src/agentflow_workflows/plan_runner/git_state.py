"""作業先の Git を読む。書き込みはしない（コミットはエージェントが、作業先の決まりに従って行う）。"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path


def git(cwd: Path, *args: str) -> str | None:
    """標準出力。Git が無い・失敗したなら None。"""
    try:
        done = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def head(workdir: Path) -> str | None:
    out = git(workdir, "rev-parse", "--verify", "HEAD")
    return out.strip() if out else None


def _without(workdir: Path, plan: Path) -> str:
    """plan（フォルダかファイル）を除く pathspec。名前の記号は、パターンとして読ませない。"""
    return f":(exclude,literal){plan.relative_to(workdir).as_posix()}"


def changed_files(workdir: Path, plan: Path | None = None) -> list[str]:
    """未コミットの変更と未追跡のファイル（リポジトリのルートから）。plan（プランのフォルダかファイル）は除く。

    未追跡のフォルダは 1 行にまとまるので、plan の隣にも未追跡のファイルがあると、親フォルダに含まれて出る。
    """
    only = ["--", ":/", _without(workdir, plan)] if plan is not None else []
    out = git(workdir, "status", "--porcelain=v1", "-z", *only) or ""
    files: list[str] = []
    entries = iter(out.split("\0"))
    for entry in entries:
        if not entry:
            continue
        files.append(entry[3:])
        if entry[0] in "RC":
            next(entries, None)  # 移動元の名前
    return files


def work_diff(workdir: Path, start: str, plan: Path, umbrella_commits: Sequence[str]) -> str:
    """start から今までのコミットの差分（plan = プランのフォルダかファイルを除く）と、アンブレラ側のコミットの差分。"""
    parts = [git(workdir, "diff", start, "HEAD", "--", ".", _without(workdir, plan)) or ""]
    outer = (git(workdir, "rev-parse", "--show-superproject-working-tree") or "").strip()
    for commit in umbrella_commits if outer else ():
        shown = git(Path(outer), "show", "--end-of-options", commit)
        parts.append(shown or f"（アンブレラのコミット {commit} を読めませんでした）\n")
    return "\n".join(part for part in parts if part)
