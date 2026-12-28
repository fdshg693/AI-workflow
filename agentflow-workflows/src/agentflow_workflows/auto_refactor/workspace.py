"""使い捨てクローンの作成・巻き戻し・片付けと、中のツリーの入れ替え。

``<home>/<id>/`` に次を置く。壊す操作は、目印（``workspace.json``）があり、記録した場所と
一致するフォルダの中だけで動く。

- ``workspace.json`` — 目印。クローン元と、作成時の各リポジトリのコミット
- ``repo/`` — サブモジュール込みのクローン
- ``cache/`` — 変更前の計測とテストの結果（ほかのクローンとも使い回すものは ``results.py``）
- ``fresh/`` — 環境の故障を見分ける間だけ作る、開始時のコミットのクローン
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from agentflow_workflows.auto_refactor.proc import clean_env, git, run

DEFAULT_HOME = Path.home() / ".local" / "share" / "auto-refactor"
MARKER = "workspace.json"
RESTORE = "restore.json"
MARKER_KIND = "auto-refactor-workspace"
UMBRELLA = "."
PUSH_DISABLED = "DISABLED"
_PLAIN = ("-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false")
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class WorkspaceError(RuntimeError):
    """クローンの状態か場所が想定と違う。"""


def submodules(root: Path) -> list[str]:
    if not (root / ".gitmodules").is_file():
        return []
    out = git(root, "config", "-f", ".gitmodules", "--get-regexp", r"\.path$", check=False)
    return sorted(line.split(" ", 1)[1] for line in out.splitlines() if " " in line)


def _split_z(text: str) -> list[str]:
    return [item for item in text.split("\0") if item]


def _tree_key(trees: dict[str, str]) -> str:
    text = "\n".join(f"{repo}={tree}" for repo, tree in trees.items())
    return hashlib.sha256(text.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Change:
    """変わったファイル 1 つ。path はアンブレラからの相対パス。"""

    status: str  # A / M / D / T
    path: str


@dataclass(frozen=True)
class Workspace:
    home: Path
    origin: Path
    commits: dict[str, str]

    # --- 場所 ---
    @property
    def id(self) -> str:
        return self.home.name

    @property
    def root(self) -> Path:
        return self.home / "repo"

    @property
    def cache(self) -> Path:
        path = self.home / "cache"
        path.mkdir(exist_ok=True)
        return path

    @property
    def python(self) -> Path:
        return self.root / ".venv" / "bin" / "python"

    @property
    def branch(self) -> str:
        return f"auto-refactor/{self.id}"

    def env(self, **extra: str) -> dict[str, str]:
        env = clean_env(extra)
        env["PATH"] = f"{self.python.parent}:{env.get('PATH', '')}"
        return env

    # --- リポジトリ ---
    def repos(self) -> list[str]:
        return [UMBRELLA, *submodules(self.root)]

    def repo_dir(self, repo: str) -> Path:
        if repo not in self.repos():
            raise WorkspaceError(f"クローンに無いリポジトリです: {repo}")
        return self.root / repo

    def repo_of(self, path: str) -> str:
        return next((s for s in submodules(self.root) if path.startswith(f"{s}/")), UMBRELLA)

    def inner(self, repo: str, path: str) -> str:
        return path if repo == UMBRELLA else path.removeprefix(f"{repo}/")

    def outer(self, repo: str, path: str) -> str:
        return path if repo == UMBRELLA else f"{repo}/{path}"

    def rev(self, repo: str, name: str = "HEAD") -> str:
        return git(self.repo_dir(repo), "rev-parse", "--verify", f"{name}^{{commit}}").strip()

    def stage(self, repo: str) -> str:
        """全変更（未追跡も）を index に入れ、その tree の ID を返す。解析は index だけを見る。"""
        directory = self.repo_dir(repo)
        git(directory, "add", "-A")
        return git(directory, "write-tree").strip()

    def dirty(self, repo: str) -> list[str]:
        """HEAD と違うパス（未追跡も）。サブモジュールの中とポインタの差は、アンブレラには数えない。"""
        out = git(
            self.repo_dir(repo),
            "status",
            "--porcelain",
            "-z",
            "-uall",
            "--no-renames",
            "--ignore-submodules=all",
        )
        return [self.outer(repo, item[3:]) for item in _split_z(out)]

    def added_commits(self) -> int:
        """クローンを作ったあとに増えたコミットの数（全リポジトリの合計）。"""
        return sum(
            int(git(self.repo_dir(repo), "rev-list", "--count", f"{base}..HEAD"))
            for repo, base in self.commits.items()
        )

    def changes(self, repo: str, base: str) -> list[Change]:
        """base から、いまの index までに変わったファイル（先に stage() しておく）。"""
        args = ("diff", "--cached", "--name-status", "--no-renames", "-z", "--ignore-submodules")
        items = _split_z(git(self.repo_dir(repo), *args, base))
        return [
            Change(status[0], self.outer(repo, path))
            for status, path in zip(items[::2], items[1::2], strict=True)
        ]

    def ignored(self, paths: set[str]) -> set[str]:
        """paths のうち、gitignore されたもの。"""
        by_repo: dict[str, list[str]] = {}
        for path in paths:
            repo = self.repo_of(path)
            by_repo.setdefault(repo, []).append(self.inner(repo, path))
        found: set[str] = set()
        for repo, names in by_repo.items():
            args = ["git", "check-ignore", "-z", "--stdin"]
            done = run(args, self.repo_dir(repo), stdin="\0".join(names), check=False)
            if done.returncode not in (0, 1):  # 1 は「1 つも無い」
                raise WorkspaceError(f"gitignore を調べられません: {repo}: {done.stderr.strip()}")
            found |= {self.outer(repo, name) for name in _split_z(done.stdout)}
        return found

    def changed_since_start(self) -> list[str]:
        """開始時のコミットから変わったパス（全リポジトリ。未コミットのものも）。"""
        found = []
        for repo, base in self.commits.items():
            self.stage(repo)
            found += [change.path for change in self.changes(repo, base)]
        return found

    def read_at(self, repo: str, rev: str, path: str) -> str | None:
        """rev の時点の内容。無ければ None。"""
        directory = self.repo_dir(repo)
        result = run(["git", "show", f"{rev}:{self.inner(repo, path)}"], directory, check=False)
        return result.stdout if result.returncode == 0 else None

    def read(self, path: str) -> str | None:
        file = self.root / path
        return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else None

    def tree_key(self) -> str:
        """全リポジトリのいまの内容を表すキー（キャッシュに使う）。"""
        return _tree_key({repo: self.stage(repo) for repo in self.repos()})

    def start_key(self) -> str:
        """開始時のコミットの内容の ``tree_key``。"""
        trees = {
            repo: git(self.repo_dir(repo), "rev-parse", "--verify", f"{base}^{{tree}}").strip()
            for repo, base in self.commits.items()
        }
        return _tree_key(trees)

    def diff(self, repo: str, *, exclude: list[str] | tuple[str, ...] = ()) -> str:
        """HEAD からいままでの差分（未追跡も）。"""
        self.stage(repo)
        skipped = [f":(exclude){self.inner(repo, path)}" for path in exclude]
        args = ("diff", "--cached", "--no-renames", "--no-ext-diff", "--ignore-submodules")
        return git(self.repo_dir(repo), *args, "HEAD", "--", ".", *skipped)

    def commit(self, repo: str, message: str) -> str:
        """全変更をコミットして SHA を返す。端末のフックと署名の設定は使わない。"""
        self.stage(repo)
        args = ["git", *_PLAIN, "commit", "-q", "--no-verify", "--cleanup=verbatim", "-F", "-"]
        run(args, self.repo_dir(repo), stdin=message)
        return self.rev(repo)

    def cherry_pick(self, repo: str, commits: list[str]) -> list[str] | None:
        """commits をいまの HEAD に積み直し、新しい SHA を返す。ぶつかったら何もせず None。"""
        directory, start = self.repo_dir(repo), self.rev(repo)
        picked = []
        for commit in commits:
            args = ["git", *_PLAIN, "cherry-pick", commit]
            if run(args, directory, check=False).returncode:
                git(directory, "cherry-pick", "--abort", check=False)
                git(directory, "reset", "-q", "--hard", start)
                return None
            picked.append(self.rev(repo))
        return picked

    def fetch(self, repo: str, source: Path, commit: str) -> None:
        """別のクローンのリポジトリから、commit とその祖先を取り込む。ブランチは動かさない。"""
        git(self.repo_dir(repo), "fetch", "-q", "--no-tags", str(source), commit)

    def contains(self, repo: str, rev: str, ancestor: str) -> bool:
        """rev の履歴に ancestor があるか（同じコミットも含む）。"""
        args = ["git", "merge-base", "--is-ancestor", ancestor, rev]
        return run(args, self.repo_dir(repo), check=False).returncode == 0

    # --- ツリーの入れ替え ---
    @contextlib.contextmanager
    def at_tree(self, repo: str, rev: str) -> Iterator[None]:
        """作業ツリーを一時的に rev の内容にする。HEAD は動かさない。

        途中で強制終了しても、次に開いたとき recover() が元の内容へ戻す。
        """
        directory = self.repo_dir(repo)
        current = self.stage(repo)
        note = self.home / RESTORE
        outermost = not note.exists()
        if outermost:
            note.write_text(json.dumps({"repo": repo, "tree": current}), encoding="utf-8")
        try:
            git(directory, "read-tree", "-u", "--reset", rev)
            yield
        finally:
            git(directory, "read-tree", "-u", "--reset", current)
            git(directory, "clean", "-fdq")
            if outermost:
                note.unlink()

    def recover(self) -> bool:
        note = self.home / RESTORE
        if not note.exists():
            return False
        data = json.loads(note.read_text(encoding="utf-8"))
        git(self.repo_dir(data["repo"]), "read-tree", "-u", "--reset", data["tree"])
        git(self.repo_dir(data["repo"]), "clean", "-fdq")
        note.unlink()
        return True

    def reset(self, commits: dict[str, str] | None = None) -> None:
        """指定したコミットへ戻し、未追跡のファイルを消す。省くと各リポジトリの HEAD。

        gitignore されたもの（``.venv``・``node_modules``）は残す。
        """
        verify_marker(self.home)
        (self.home / RESTORE).unlink(missing_ok=True)
        for repo in self.repos():
            directory = self.repo_dir(repo)
            git(directory, "reset", "-q", "--hard", (commits or {}).get(repo, "HEAD"))
            git(directory, "clean", "-fdq")

    @contextlib.contextmanager
    def at_start(self) -> Iterator[None]:
        """作業ツリーを開始時のコミットに戻し、終わったら（例外でも）いまのコミットへ戻す。"""
        current = {repo: self.rev(repo) for repo in self.repos()}
        self.reset(self.commits)
        try:
            yield
        finally:
            self.reset(current)

    @contextlib.contextmanager
    def fresh(self) -> Iterator[Workspace]:
        """開始時のコミットから、依存も入れ直した新しいクローンを作り、終わったら消す。

        ``reset`` は ``.venv`` や ``node_modules`` を戻さないので、環境の故障はこれと比べて見分ける。
        """
        verify_marker(self.home)
        base = self.home / "fresh"
        if base.exists():
            shutil.rmtree(base)  # 前回、強制終了して残ったもの
        try:
            made = create(self.origin, self.id, base=base, at=self.commits[UMBRELLA])
            if made.commits != self.commits:
                raise WorkspaceError(f"開始時と同じクローンを作れません: {made.commits}")
            yield made
        finally:
            shutil.rmtree(base, ignore_errors=True)


# --- 作成・片付け ---


def verify_marker(home: Path) -> dict:
    """目印を確かめて中身を返す。無い・場所が違うなら止める。"""
    path = home / MARKER
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WorkspaceError(f"作業用クローンの目印がありません: {path}") from exc
    if not isinstance(data, dict) or data.get("kind") != MARKER_KIND:
        raise WorkspaceError(f"作業用クローンの目印ではありません: {path}")
    if Path(data["home"]) != home.resolve():
        raise WorkspaceError(f"目印の場所が違います: {data['home']}（実際は {home.resolve()}）")
    if not (home / "repo" / ".git").is_dir():
        raise WorkspaceError(f"クローンがありません: {home / 'repo'}")
    return data


def open_workspace(home: Path) -> Workspace:
    data = verify_marker(home)
    ws = Workspace(home.resolve(), Path(data["origin"]), dict(data["commits"]))
    ws.recover()
    return ws


def unlock(home: Path) -> None:
    """強制終了した Git が残したロックを消す。ほかに使うプロセスが無いと分かっているときだけ呼ぶ。"""
    verify_marker(home)
    root = home.resolve() / "repo"
    for repo in [UMBRELLA, *submodules(root)]:
        for name in ("index.lock", "HEAD.lock"):
            path = git(root / repo, "rev-parse", "--path-format=absolute", "--git-path", name)
            Path(path.strip()).unlink(missing_ok=True)


def resolve_home(name: str, base: Path = DEFAULT_HOME) -> Path:
    if not _ID_RE.fullmatch(name):
        raise WorkspaceError(f"ID に使えるのは英数字と . _ - だけです: {name!r}")
    return base.expanduser() / name


def not_included(origin: Path) -> list[str]:
    """クローンに入らないもの（未コミットの変更と、アンブレラが記録していないコミット）。"""
    notes: list[str] = []
    for repo in [UMBRELLA, *submodules(origin)]:
        directory = origin / repo
        if not (directory / ".git").exists():
            raise WorkspaceError(f"checkout されていないサブモジュールがあります: {repo}")
        status = git(directory, "status", "--porcelain", "--ignore-submodules=all").splitlines()
        if status:
            notes.append(f"{repo}: 未コミットの変更 {len(status)} 件")
        if repo != UMBRELLA:
            pointer = git(origin, "rev-parse", f"HEAD:{repo}").strip()
            if git(directory, "rev-parse", "HEAD").strip() != pointer:
                notes.append(
                    f"{repo}: HEAD がアンブレラの記録と違う（クローンは記録の {pointer[:9]}）"
                )
    return notes


def create(
    origin: Path,
    name: str,
    *,
    base: Path = DEFAULT_HOME,
    install: bool = True,
    at: str = "",
) -> Workspace:
    """at を渡すと、クローン元の HEAD ではなくそのコミットから作る。"""
    origin = Path(git(origin, "rev-parse", "--show-toplevel").strip()).resolve()
    home = resolve_home(name, base)
    if home.exists():
        raise WorkspaceError(f"すでにあります: {home}")
    home.mkdir(parents=True)
    home = home.resolve()
    root = home / "repo"
    try:
        _clone(origin, root, f"auto-refactor/{name}", at)
        commits = {
            repo: git(root / repo, "rev-parse", "HEAD").strip()
            for repo in [UMBRELLA, *submodules(root)]
        }
        marker = {
            "kind": MARKER_KIND,
            "home": str(home),
            "origin": str(origin),
            "commits": commits,
        }
        (home / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
        if install:
            _install(root)
    except BaseException:
        shutil.rmtree(home, ignore_errors=True)  # この呼び出しが作ったフォルダだけを消す
        raise
    return Workspace(home, origin, commits)


def _clone(origin: Path, root: Path, branch: str, at: str = "") -> None:
    git(origin, "clone", "-q", "--no-hardlinks", str(origin), str(root))
    if at:
        git(root, "checkout", "-q", "--detach", at)
    git(root, "submodule", "init", "-q")
    names = git(
        root, "config", "-f", ".gitmodules", "--get-regexp", r"\.path$", check=False
    ).splitlines()
    for line in names:
        key, path = line.split(" ", 1)
        git(root, "config", key.removesuffix(".path") + ".url", str(origin / path))
    if names:
        # ローカルのパスからの取得は既定で禁止。この 1 回だけ許す。
        git(root, "-c", "protocol.file.allow=always", "submodule", "update", "-q")
    for repo in [UMBRELLA, *submodules(root)]:
        git(root / repo, "remote", "set-url", "--push", "origin", PUSH_DISABLED)
        git(root / repo, "switch", "-q", "-c", branch)


def _install(root: Path) -> None:
    run(["uv", "sync", "-q", "--all-packages", "--all-groups", "--all-extras", "--locked"], root)
    if (root / "pnpm-lock.yaml").is_file():
        run(["pnpm", "install", "--frozen-lockfile"], root)


def remove(home: Path) -> None:
    verify_marker(home)
    if home.is_symlink():
        raise WorkspaceError(f"リンクは消しません: {home}")
    shutil.rmtree(home)


# --- 元のチェックアウトの監視 ---


def fingerprint(origin: Path) -> dict[str, str]:
    """元のチェックアウトの状態。パスごとの内容のハッシュ（変更・未追跡）と、各 HEAD。"""
    state: dict[str, str] = {}
    for repo in [UMBRELLA, *submodules(origin)]:
        directory = origin / repo
        state[f"{repo}@HEAD"] = git(directory, "rev-parse", "HEAD").strip()
        args = ("status", "--porcelain", "-z", "-uall", "--no-renames", "--ignore-submodules=all")
        for item in _split_z(git(directory, *args)):
            file = directory / item[3:]
            digest = hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else "-"
            state[f"{repo}/{item[3:]}".removeprefix("./")] = f"{item[:2]} {digest}"
    return state
