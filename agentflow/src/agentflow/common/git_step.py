"""反復ごとの強制コミット（`--commit`）。

許可したブランチ（既定は `dogfood/` で始まるもの。config.toml の `[git] commit_branch_prefixes` で変えられる）でだけ使う。各反復の後で workdir 配下の差分（state ファイルを除く）を
`git commit --no-verify` で確定し、トレーラ（`Run-Id:` / `Iteration:` など）で実行記録と結ぶ。
コミットの作成者は Git の設定のまま（identity や署名の設定は呼び出し側のリポジトリに任せる）。
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_COMMIT_BRANCH_PREFIXES: tuple[str, ...] = ("dogfood/",)
GIT_TIMEOUT_SECONDS = 60
SUBJECT_WIDTH = 72  # コミット件名の目安の字数（超えたら末尾を … に置き換える）


class GitStepError(RuntimeError):
    """git コマンドが失敗した（コミットできない）。"""


@dataclass(frozen=True)
class RepoState:
    """workdir の Git の状態。is_repo が False なら他の値は意味を持たない。"""

    is_repo: bool
    branch: str | None = None  # detached HEAD では None
    head: str | None = None  # コミットが無いリポジトリでは None
    dirty: bool = False  # workdir 配下に、state ファイルを除いた未コミットの変更がある
    staged: bool = False  # リポジトリ全体でステージ済みの変更がある


def _git(
    workdir: Path, *args: str, check: bool = True, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=workdir,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitStepError(f"git {' '.join(args)}: {exc}") from exc
    if check and done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()
        raise GitStepError(f"git {' '.join(args)} が失敗しました（{done.returncode}）: {detail}")
    return done


def pathspec(exclude: Sequence[str]) -> list[str]:
    """workdir（cwd）配下から state ファイルを除いたパス指定。"""
    return ["--", ".", *(f":(exclude){rel}" for rel in exclude)]


def repo_state(workdir: Path, exclude: Sequence[str] = ()) -> RepoState:
    if _git(workdir, "rev-parse", "--is-inside-work-tree", check=False).stdout.strip() != "true":
        return RepoState(is_repo=False)
    branch = _git(workdir, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    head = _git(workdir, "rev-parse", "--verify", "-q", "HEAD", check=False)
    status = _git(workdir, "status", "--porcelain", "--untracked-files=all", *pathspec(exclude))
    staged = _git(workdir, "diff", "--cached", "--quiet", check=False)
    return RepoState(
        is_repo=True,
        branch=branch.stdout.strip() or None if branch.returncode == 0 else None,
        head=head.stdout.strip() or None if head.returncode == 0 else None,
        dirty=bool(status.stdout.strip()),
        staged=staged.returncode != 0,
    )


def check_commit_ready(
    workdir: Path,
    exclude: Sequence[str] = (),
    prefixes: Sequence[str] = DEFAULT_COMMIT_BRANCH_PREFIXES,
) -> str | None:
    """`--commit` で起動できるなら None、できなければ理由を返す。prefixes はブランチ名に許す接頭辞。"""
    try:
        state = repo_state(workdir, exclude)
    except GitStepError as exc:
        return str(exc)
    if not state.is_repo:
        return f"{workdir} は Git のワークツリーではありません"
    if state.branch is None or not state.branch.startswith(tuple(prefixes)):
        return (
            f"--commit は {' / '.join(prefixes)} で始まるブランチでだけ使えます"
            f"（今: {state.branch or 'detached HEAD'}。"
            "変えるには config.toml の [git] commit_branch_prefixes）"
        )
    if state.dirty or state.staged:
        excluded = "・".join(exclude)
        return (
            "開始時に未コミットの変更があります（"
            + (f"{excluded} 以外。" if excluded else "")
            + "1 回目のコミットに混ざるため、コミットか退避をしてから起動してください）"
        )
    return None


def _fit(text: str, width: int) -> str:
    """width 字以内に収める（超えるなら末尾を … に置き換える）。"""
    return text if len(text) <= width else text[: max(width - 1, 0)] + "…"


def build_message(
    workflow: str,
    iteration: int,
    summary: str,
    trailers: Mapping[str, Any],
    titles: Sequence[str] = (),
) -> str:
    """コミットメッセージを作る。

    - titles があれば件名は `dogfood(<workflow>): iter <N> <先頭のタスク名> ほか <N-1> 件`（1件なら名前だけ）。
      本文には全タスク名を箇条書きで書く。
    - titles が空なら件名の要約は summary をそのまま使う。
    件名は SUBJECT_WIDTH 字程度に収める。本文は（あれば）タスク名の箇条書き、続けてトレーラ
    （値が None のものは省く）。
    """
    names = [n for n in (" ".join(t.split()) for t in titles) if n]
    prefix = f"dogfood({workflow}): iter {iteration} "
    if names:
        rest = f" ほか {len(names) - 1} 件" if len(names) > 1 else ""
        budget = max(SUBJECT_WIDTH - len(prefix) - len(rest), 1)
        summary = _fit(names[0], budget) + rest
    else:
        summary = " ".join(summary.split())
    subject = _fit(prefix + summary, SUBJECT_WIDTH).rstrip()

    blocks: list[str] = []
    if names:
        blocks.append("\n".join(["完了タスク:", *(f"- {name}" for name in names)]))
    lines = [f"{key}: {value}" for key, value in trailers.items() if value is not None]
    if lines:
        blocks.append("\n".join(lines))
    return subject + "".join("\n\n" + block for block in blocks)


_SHORTSTAT = re.compile(r"(\d+) (file|insertion|deletion)")


def _shortstat(text: str) -> dict[str, int]:
    counts = {"files_changed": 0, "insertions": 0, "deletions": 0}
    key = {"file": "files_changed", "insertion": "insertions", "deletion": "deletions"}
    for number, kind in _SHORTSTAT.findall(text):
        counts[key[kind]] = int(number)
    return counts


def commit_iteration(
    workdir: Path, message: str, exclude: Sequence[str] = ()
) -> dict[str, Any] | None:
    """workdir 配下の差分（exclude を除く）があればコミットし、ハッシュ・件名・変更行数を返す。

    差分が無ければ None。git が失敗したら GitStepError。
    """
    _git(workdir, "add", "-A", *pathspec(exclude))
    if _git(workdir, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return None
    _git(workdir, "commit", "--no-verify", "--quiet", "-F", "-", stdin=message)
    sha = _git(workdir, "rev-parse", "HEAD").stdout.strip()
    stat = _git(workdir, "show", "--shortstat", "--format=", sha).stdout
    return {"hash": sha, "subject": message.splitlines()[0], **_shortstat(stat)}
