#!/usr/bin/env python3
"""agentflow のドッグフーディング用 worktree を作り、todo_runner を走らせ、片付ける。

    python dogfood.py start --slug <s> (--goal "<目標>" | --goal-file <path>) [--repo workflow]
                            [--runner main|worktree]
                            [--verify-preset agentflow|automation|issue-to-pr|python-package|ruff-only|none]
                            [--package <dir> [--import-root <dir>] [--test-path <dir>]...
                             [--deselect <nodeid>]...]
                            [--verify "<cmd>"]... [--model sonnet] [--max-iterations 6] [--base HEAD]
                            [-- <todo_runner へそのまま渡す引数>]
    python dogfood.py cleanup --slug <s> [--repo <repo>] [--keep-branch] [--force]
    python dogfood.py list [--repo <repo>]
    python dogfood.py count --repo <repo> --tool <tool> [--rule <rule>]... [--report <report.json>]

標準ライブラリだけで動く。メインのチェックアウトの .claude/skills/agentflow-dogfood/scripts/ から
実行する前提で、アンブレラ（uv の workspace）とメインのチェックアウトはこのファイルの位置から求める。

--repo は worktree を作るリポジトリ（アンブレラからの相対パス。サブモジュールか "."）。既定は workflow。
--runner は todo_runner を動かすコード。worktree なら worktree の 2 パッケージの src を PYTHONPATH に入れた `python -m`
（グローバルの agentflow-workflows やアンブレラの venv の editable インストールはメインのチェックアウトを指すため）、
main ならメインのチェックアウトの agentflow で動かす。既定は --repo workflow かつプリセット agentflow のときだけ worktree。
設定・.env・ログはメインのチェックアウトのもの（workflow/agentflow-workflows/config.toml・.env・logs/）を使う。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

SCRIPT = Path(__file__).resolve()
# scripts/ → agentflow-dogfood/ → skills/ → .claude/ → workflow（メインのチェックアウト）
WORKFLOW = SCRIPT.parents[4]
UMBRELLA = WORKFLOW.parent
# コア（agentflow）を使う側のパッケージ。コマンド・設定・ログ・dogfood/ はこちらにある
WORKFLOWS_PKG = WORKFLOW / "agentflow-workflows"
TODO_RUNNER_MODULE = "agentflow_workflows.todo_runner.todo_runner"
# worktree の中の相対パス（src レイアウトのソース）。片方だけを通すと、もう片方がメインのチェックアウトのコードになる
WORKFLOWS_SRC = Path("agentflow-workflows") / "src"
CORE_SRC = Path("agentflow") / "src"
# 設定と .env はメインのチェックアウトのもの（gitignore されていて worktree には無い）
CONFIG_FILE = WORKFLOWS_PKG / "config.toml"
ENV_FILE = WORKFLOWS_PKG / ".env"
# ログは worktree ではなくメインのチェックアウトの決まった場所に残す（codex・copilot_cli の専用 home もこの下）
LOG_DIR = WORKFLOWS_PKG / "logs"
RUNS_DIR = LOG_DIR / "runs"
FINDINGS_DIR = WORKFLOWS_PKG / "dogfood" / "findings"

DEFAULT_ROOT = Path.home() / ".local" / "share" / "agentflow-dogfood" / "worktrees"
BRANCH_PREFIX = "dogfood/"
# todo_runner / todo_detail_runner がコミットしない state ファイル。cleanup の未コミット差分の判定から外す
STATE_FILES = ("todo.json", "NEXT.md", "RESULT.json")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
RUN_ID_RE = re.compile(r"実行 ID: (\S+?)（")
# 親の Claude Code から継承すると、入れ子の claude CLI（claude コア）が別セッションの中と判断しうる変数
NESTED_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT")
# worktree に cline ブリッジの node_modules が無いので落ちるテスト（nodeid は --rootdir 基準）
AGENTFLOW_DESELECT = ("src/agentflow/cores/cline/test_cline_core.py::test_missing_node",)
# editable で入っているパッケージ: プリセット名 → [(worktree 内のディレクトリ, import 元の相対パス, 外すテスト)]。
# 並べたパッケージは順に検証し、import 元は全部を PYTHONPATH に入れる（agentflow はコアと使う側を一緒に確かめる）。
# 外すテストの nodeid は --rootdir（= パッケージのディレクトリ）基準。どれも --repo workflow の別名
EDITABLE_PRESETS: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {
    "agentflow": [
        ("agentflow", "src", AGENTFLOW_DESELECT),
        ("agentflow-workflows", "src", ()),
    ],
    "automation": [("automation", ".", ())],
    # リポジトリのフォルダ名が "workflow" であることを確かめるテスト。worktree は <slug> の名前になる
    "issue-to-pr": [
        (
            "issue-to-pr",
            ".",
            ("tests/test_git_target.py::test_repo_root_is_the_workflow_checkout",),
        )
    ],
}
# --package で対象を選ぶ汎用のプリセット
PACKAGE_PRESETS = ("python-package", "ruff-only")
PRESETS = (*EDITABLE_PRESETS, *PACKAGE_PRESETS, "none")
RUNNERS = ("main", "worktree")
# agentflow-workflows の optional-dependencies にあるコア。それ以外のコア（cline・agy など）は extra が要らない
AGENTFLOW_EXTRAS = ("claude", "codex", "cursor", "copilot")
DEFAULT_REPO = "workflow"
REPORT_FILE = UMBRELLA / "temp" / "static-analysis" / "report.json"


class DogfoodError(Exception):
    pass


# --- 環境 ---
def dogfood_root() -> Path:
    env = os.environ.get("AGENTFLOW_DOGFOOD_ROOT")
    return Path(env).expanduser().resolve() if env else DEFAULT_ROOT


def git(
    *args: str, cwd: Path = WORKFLOW, check: bool = True, env: dict[str, str] | None = None
) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
        env=os.environ | env if env else None,
    )
    if check and proc.returncode != 0:
        raise DogfoodError(f"git {' '.join(args)} が失敗しました: {proc.stderr.strip()}")
    return proc.stdout.strip()


def submodule_paths() -> list[str]:
    try:
        text = (UMBRELLA / ".gitmodules").read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    return re.findall(r"^\s*path\s*=\s*(\S+)\s*$", text, flags=re.MULTILINE)


def repo_names() -> list[str]:
    return [".", *submodule_paths()]


def normalize_repo(name: str) -> str:
    norm = name.strip().strip("/") or "."
    if norm not in repo_names():
        raise DogfoodError(
            f"--repo は {', '.join(repo_names())} のどれか（アンブレラからの相対パス）: {name!r}"
        )
    return norm


def repo_path(name: str) -> Path:
    return UMBRELLA if name == "." else UMBRELLA / name


def checked_out(name: str) -> bool:
    return (repo_path(name) / ".git").exists()


def check_repo_main_checkout(name: str) -> Path:
    """--repo のリポジトリがチェックアウト済みで、linked worktree ではないことを確かめる。"""
    repo = repo_path(name)
    if not checked_out(name):
        raise DogfoodError(f"{repo} がチェックアウトされていません（`just sub-init`）")
    git_dir = Path(git("rev-parse", "--absolute-git-dir", cwd=repo))
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=repo))
    if git_dir.resolve() != common.resolve():
        raise DogfoodError(
            f"{repo} は linked worktree です。メインのチェックアウトを使ってください"
        )
    return repo


def check_main_checkout() -> None:
    """worktree の中の dogfood.py（コミットされた同じファイル）から実行されたら止める。"""
    if (
        not (UMBRELLA / "pyproject.toml").is_file()
        or not (WORKFLOWS_PKG / "pyproject.toml").is_file()
    ):
        raise DogfoodError(
            f"アンブレラが見つかりません（{UMBRELLA}）。メインのチェックアウトの "
            ".claude/skills/agentflow-dogfood/scripts/dogfood.py から実行してください"
        )
    if not CONFIG_FILE.is_file():
        raise DogfoodError(
            f"{CONFIG_FILE} がありません。{WORKFLOWS_PKG / 'config.example.toml'} をコピーしてください"
        )
    git_dir = Path(git("rev-parse", "--absolute-git-dir"))
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    if git_dir.resolve() != common.resolve():
        raise DogfoodError(
            f"{WORKFLOW} は linked worktree です。メインのチェックアウトから実行してください"
        )


def paths_for(slug: str) -> tuple[Path, str]:
    if not SLUG_RE.match(slug):
        raise DogfoodError(f"--slug は英小文字・数字・. _ - で 64 文字まで: {slug!r}")
    return dogfood_root() / slug, BRANCH_PREFIX + slug


def branch_exists(branch: str, repo: Path = WORKFLOW) -> bool:
    return bool(git("branch", "--list", branch, cwd=repo))


def registered_worktrees(repo: Path = WORKFLOW) -> dict[str, Path]:
    """branch（refs/heads/ を除いた名前）→ worktree のパス。"""
    out: dict[str, Path] = {}
    path: Path | None = None
    for line in git("worktree", "list", "--porcelain", cwd=repo).splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line.startswith("branch ") and path is not None:
            out[line.removeprefix("branch refs/heads/")] = path
    return out


# --- start ---
def python_commands(
    target: str,
    import_root: str | None,
    deselect: tuple[str, ...],
    test_paths: tuple[str, ...] = (),
    other_roots: tuple[str, ...] = (),
) -> list[str]:
    """target（worktree の中のディレクトリ）に ruff format・ruff check と、import_root があれば pytest を流す。

    other_roots は、target が使うほかの editable パッケージの import 元（worktree の中）。
    """
    u = str(UMBRELLA)
    cfg = f"{u}/pyproject.toml"
    uv = f"uv run --project {shlex.quote(u)}"
    cmds = [
        f"{uv} ruff format --config {shlex.quote(cfg)} {shlex.quote(target)}",
        f"{uv} ruff check --config {shlex.quote(cfg)} {shlex.quote(target)}",
    ]
    if import_root is None:
        return cmds
    # editable のパッケージ: PYTHONPATH を付けないとメインのチェックアウトのコードを import する。
    # --rootdir をパッケージのディレクトリにする: worktree のルートにすると importlib モードが
    # テストを "automation.tests..." と名付け、本物の automation パッケージを隠す
    # テストは既定で import 元の下だけを集める（agentflow-workflows は src/。logs/ の codex_home などを拾わない）
    own_root = os.path.normpath(f"{target}/{import_root}")
    tests = [os.path.normpath(f"{target}/{t}") for t in test_paths] or [own_root]
    pythonpath = os.pathsep.join([own_root, *other_roots])
    pytest_cmd = (
        f"env PYTHONPATH={shlex.quote(pythonpath)} {uv} pytest {' '.join(map(shlex.quote, tests))} -q -x"
        f" -c {shlex.quote(cfg)} --rootdir {shlex.quote(target)}"
    )
    pytest_cmd += "".join(f" --deselect {shlex.quote(d)}" for d in deselect)
    return cmds + [pytest_cmd]


def verify_commands(args: argparse.Namespace, worktree: Path) -> list[str]:
    preset = args.verify_preset
    if preset == "none":
        return []
    if preset in EDITABLE_PRESETS:
        packages = EDITABLE_PRESETS[preset]
        roots = {subdir: os.path.normpath(f"{worktree}/{subdir}/{r}") for subdir, r, _ in packages}
        cmds: list[str] = []
        for subdir, import_root, deselect in packages:
            others = tuple(root for name, root in roots.items() if name != subdir)
            cmds += python_commands(
                f"{worktree}/{subdir}",
                import_root,
                (*deselect, *args.deselect),
                other_roots=others,
            )
        return cmds
    target = os.path.normpath(f"{worktree}/{args.package}")
    if preset == "ruff-only":
        return python_commands(target, None, ())
    return python_commands(target, args.import_root, tuple(args.deselect), tuple(args.test_path))


def check_start_args(args: argparse.Namespace) -> None:
    """worktree を作る前に、--repo・--runner・プリセットの組み合わせを確かめて既定値を埋める。"""
    preset = args.verify_preset
    if preset in EDITABLE_PRESETS:
        if args.repo not in (None, DEFAULT_REPO):
            raise DogfoodError(f"--verify-preset {preset} は --repo {DEFAULT_REPO} 専用です")
        args.repo = DEFAULT_REPO
    args.repo = normalize_repo(args.repo or DEFAULT_REPO)
    if args.runner is None:
        args.runner = "worktree" if args.repo == DEFAULT_REPO and preset == "agentflow" else "main"
    if args.runner == "worktree" and args.repo != DEFAULT_REPO:
        raise DogfoodError(f"--runner worktree は --repo {DEFAULT_REPO} のときだけ使えます")

    if preset in PACKAGE_PRESETS:
        if not args.package:
            raise DogfoodError(f"--verify-preset {preset} には --package が要ります")
        pkg = Path(args.package)
        if pkg.is_absolute() or ".." in pkg.parts:
            raise DogfoodError(f"--package はリポジトリ内の相対パス: {args.package!r}")
        main_pkg = repo_path(args.repo) / pkg
        if not main_pkg.is_dir():
            raise DogfoodError(f"{main_pkg} がありません（--package は --repo からの相対パス）")
        if preset == "python-package" and args.import_root is None:
            args.import_root = "src" if (main_pkg / "src").is_dir() else "."
    elif args.package or args.import_root:
        raise DogfoodError(f"--package / --import-root は {' / '.join(PACKAGE_PRESETS)} 用です")
    if preset != "python-package" and args.test_path:
        raise DogfoodError("--test-path は python-package 用です")
    if preset == "ruff-only" and (args.import_root or args.deselect):
        raise DogfoodError(
            "ruff-only は pytest を流さないので --import-root / --deselect は使えません"
        )
    if preset == "none" and args.deselect:
        raise DogfoodError("--deselect はプリセットの pytest 用です")

    if args.goal_file:
        path = Path(args.goal_file).expanduser()
        try:
            args.goal = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise DogfoodError(f"--goal-file を読めません: {exc}") from exc
        if not args.goal:
            raise DogfoodError(f"--goal-file が空です: {path}")


def model_extra(model: str) -> str | None:
    """--model のエイリアスのコア（config.toml の [models.<alias>].core）に対応する agentflow-workflows の extra。"""
    try:
        data = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    entry = (data.get("models") or {}).get(model)
    core = entry.get("core", "claude") if isinstance(entry, dict) else "claude"
    return core if core in AGENTFLOW_EXTRAS else None


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE の行だけを読む（agentflow の common/env.py と同じ規則。空の値は無視）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key and value:
            out[key] = value
    return out


def check_worktree_base(repo: Path, base: str) -> None:
    """--runner worktree で、base に agentflow_workflows が無ければ止める。

    無いまま起動すると、ワークフローだけメインのチェックアウト（venv の editable）のコードになり、コアと食い違う。
    """
    path = (WORKFLOWS_SRC / TODO_RUNNER_MODULE.split(".")[0]).as_posix()
    if not git("ls-tree", "--name-only", base, "--", path, cwd=repo):
        raise DogfoodError(
            f"base {base} に {path} がありません（コアと別のパッケージに分ける前のコミットです）。"
            "新しい --base にするか --runner main を使ってください"
        )


def child_env(worktree: Path, runner: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in NESTED_ENV}
    env.pop("VIRTUAL_ENV", None)  # uv run --project のアンブレラの venv を使わせる
    if runner == "worktree":
        # worktree のコードを import させる（アンブレラの venv の editable はメインのチェックアウトを指す）
        env["PYTHONPATH"] = os.pathsep.join(
            p
            for p in (
                str(worktree / WORKFLOWS_SRC),
                str(worktree / CORE_SRC),
                env.get("PYTHONPATH"),
            )
            if p
        )
    # worktree のコードは自分の agentflow-workflows/.env（gitignore されていて無い）しか探さないので、
    # メインのチェックアウトの .env を渡す。設定済みの環境変数は上書きしない
    for key, value in read_env_file(ENV_FILE).items():
        env.setdefault(key, value)
    for name in ("AGENTFLOW_CONFIG", "AGENTFLOW_LOG_DIR"):
        env.pop(name, None)  # --config / --log-dir で明示する
    return env


def cmd_start(args: argparse.Namespace) -> int:
    check_main_checkout()
    check_start_args(args)
    repo = check_repo_main_checkout(args.repo)
    worktree, branch = paths_for(args.slug)
    if worktree.exists():
        raise DogfoodError(
            f"{worktree} が既にあります。`cleanup --slug {args.slug}` で片付けてください"
        )
    if branch_exists(branch, repo):
        raise DogfoodError(
            f"{repo} にブランチ {branch} が既にあります。別の --slug にするか cleanup してください"
        )
    dirty = git("status", "--porcelain", cwd=repo)
    if dirty:
        print(
            f"注意: {repo} に未コミットの変更があります。worktree は {args.base} から作るので入りません",
            file=sys.stderr,
        )

    if args.runner == "worktree":
        check_worktree_base(repo, args.base)

    passthrough = list(args.passthrough or [])
    if passthrough and passthrough[0] == "--":
        passthrough = passthrough[1:]
    verifies = verify_commands(args, worktree) + list(args.verify or [])

    worktree.parent.mkdir(parents=True, exist_ok=True)
    # アンブレラの worktree はサブモジュールを checkout しない（空のディレクトリのまま）
    # post-checkout（Junction 越しの書き込みの警告）は外す。新しい worktree に Junction は無く、
    # アンブレラではサブモジュールが空で uv が解決できずに失敗し、worktree add まで失敗扱いになる
    git(
        "worktree", "add", "-b", branch, str(worktree), args.base,
        cwd=repo, env={"LEFTHOOK": "0"},
    )  # fmt: skip
    base = git("rev-parse", "--short", args.base, cwd=repo)
    print(f"worktree: {worktree}（{args.repo} の {branch}、base {base}）", flush=True)

    # --package/--extra: アンブレラの venv にコアの SDK が無くても入れる（uv run は他のパッケージを消さない）
    cmd = ["uv", "run", "--project", str(UMBRELLA), "--package", "agentflow-workflows"]
    if extra := model_extra(args.model):
        cmd += ["--extra", extra]
    cmd += [
        "python", "-m", TODO_RUNNER_MODULE, args.goal,
        "--config", str(CONFIG_FILE),
        "--log-dir", str(LOG_DIR),
        "--workdir", str(worktree),
        "--model", args.model,
        "--max-iterations", str(args.max_iterations),
        "--commit",
    ]  # fmt: skip
    for v in verifies:
        cmd += ["--verify", v]
    cmd += passthrough
    shown = [c if c != args.goal else f"<目標 {len(args.goal)} 文字>" for c in cmd]
    print(f"runner:   {args.runner}", flush=True)
    print("起動: " + shlex.join(shown if args.goal_file else cmd), flush=True)

    run_id: str | None = None
    proc = subprocess.Popen(
        cmd,
        # python -m は cwd を sys.path の先頭に入れる。動かしたいコードの src を cwd にして、そのコードを確実に使う
        cwd=(worktree if args.runner == "worktree" else WORKFLOW) / WORKFLOWS_SRC,
        env=child_env(worktree, args.runner),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            if run_id is None and (m := RUN_ID_RE.search(line)):
                run_id = m.group(1)
        code = proc.wait()
    except KeyboardInterrupt:
        proc.wait()  # 子も同じプロセスグループで SIGINT を受け、キャンセルとして記録して終わる
        code = 130

    print("\n--- dogfood ---")
    print(f"run_id:   {run_id or '（表示されませんでした。起動前に止まった可能性があります）'}")
    print(f"exit:     {code}")
    print(f"repo:     {repo}")
    print(f"worktree: {worktree}")
    print(f"branch:   {branch}")
    if run_id:
        print(f"記録:     {runs_command('show', run_id)}")
        print(f"findings: {FINDINGS_DIR / (run_id + '.md')}")
    print(f"取り込み: git -C {shlex.quote(str(repo))} merge --squash {branch}")
    print(f"片付け:   python {SCRIPT} cleanup --repo {args.repo} --slug {args.slug}")
    return code


def runs_command(*args: str) -> str:
    """実行記録を引くコマンド（メインのチェックアウトのコードで、dogfood のログディレクトリを見る）。"""
    return shlex.join(
        ["uv", "run", "--project", str(UMBRELLA), "python", "-m", "agentflow_workflows.runs", *args,
         "--log-dir", str(LOG_DIR)]
    )  # fmt: skip


# --- cleanup ---
def run_ids_for(worktree: Path, branch: str, repo: Path) -> list[str]:
    """ブランチのコミットのトレーラ Run-Id と、meta.json の workdir / branch が一致する実行。"""
    ids: list[str] = []
    if branch_exists(branch, repo):
        base = git("merge-base", "HEAD", branch, cwd=repo, check=False)
        rng = f"{base}..{branch}" if base else branch
        out = git("log", "--format=%(trailers:key=Run-Id,valueonly)", rng, cwd=repo)
        ids += [line.strip() for line in out.splitlines() if line.strip()]
    if RUNS_DIR.is_dir():
        resolved = str(worktree.resolve()) if worktree.exists() else str(worktree)
        for meta_file in sorted(RUNS_DIR.glob("*/meta.json")):
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            git_info = meta.get("git") or {}
            if meta.get("workdir") in (str(worktree), resolved) or git_info.get("branch") == branch:
                ids.append(str(meta.get("run_id") or meta_file.parent.name))
    return sorted(dict.fromkeys(ids))


def uncommitted(worktree: Path) -> list[str]:
    out = git("status", "--porcelain", "--untracked-files=all", cwd=worktree, check=False)
    return [
        line
        for line in out.splitlines()
        if line and Path(line[3:].strip('"')).name not in STATE_FILES
    ]


def repos_with(slug: str) -> list[str]:
    """dogfood/<slug> のブランチか worktree を持つリポジトリ。"""
    _, branch = paths_for(slug)
    return [
        name
        for name in repo_names()
        if checked_out(name)
        and (
            branch_exists(branch, repo_path(name))
            or branch in registered_worktrees(repo_path(name))
        )
    ]


def resolve_cleanup_repo(args: argparse.Namespace) -> str:
    if args.repo is not None:
        return normalize_repo(args.repo)
    found = repos_with(args.slug)
    if len(found) == 1:
        return found[0]
    if not found:
        raise DogfoodError(
            f"{args.slug} の worktree もブランチ {BRANCH_PREFIX}{args.slug} もありません"
        )
    raise DogfoodError(f"{', '.join(found)} に {args.slug} があります。--repo で選んでください")


def cmd_cleanup(args: argparse.Namespace) -> int:
    check_main_checkout()
    name = resolve_cleanup_repo(args)
    repo = check_repo_main_checkout(name)
    worktree, branch = paths_for(args.slug)
    registered = registered_worktrees(repo).get(branch)
    if not worktree.exists() and registered is None and not branch_exists(branch, repo):
        raise DogfoodError(f"{name} に {args.slug} の worktree もブランチ {branch} もありません")

    problems: list[str] = []
    ids = run_ids_for(worktree, branch, repo)
    missing = [rid for rid in ids if not (FINDINGS_DIR / f"{rid}.md").is_file()]
    if missing:
        problems.append(
            "findings が無い実行があります:\n"
            + "\n".join(f"  {rid} → {FINDINGS_DIR / (rid + '.md')}" for rid in missing)
        )
    if worktree.exists():
        dirty = uncommitted(worktree)
        if dirty:
            stat = git("diff", "--stat", cwd=worktree, check=False)
            problems.append(
                "worktree に未コミットの変更があります（state ファイルを除く。キャンセルした回など）:\n"
                + "\n".join(f"  {line}" for line in dirty)
                + (f"\n{stat}" if stat else "")
            )
    if problems and not args.force:
        print("\n\n".join(problems), file=sys.stderr)
        print(
            "\n片付けを止めました。確認のうえ捨ててよければ --force を付けてください",
            file=sys.stderr,
        )
        return 1
    for p in problems:
        print(f"（--force で無視）{p}", file=sys.stderr)

    if worktree.exists() or registered is not None:
        # state ファイルが untracked で残るので常に --force
        git("worktree", "remove", "--force", str(registered or worktree), cwd=repo)
        print(f"worktree を削除: {registered or worktree}")
    git("worktree", "prune", cwd=repo)
    if branch_exists(branch, repo) and not args.keep_branch:
        git("branch", "-D", branch, cwd=repo)
        print(f"ブランチを削除: {name} の {branch}")
    if ids:
        print("実行: " + ", ".join(ids))
    return 0


# --- list ---
def cmd_list(args: argparse.Namespace) -> int:
    check_main_checkout()
    names = (
        [normalize_repo(args.repo)] if args.repo else [n for n in repo_names() if checked_out(n)]
    )
    found = False
    for name in names:
        repo = repo_path(name)
        worktrees = registered_worktrees(repo)
        branches = [
            b.strip().lstrip("*+ ").strip()
            for b in git("branch", "--list", f"{BRANCH_PREFIX}*", cwd=repo).splitlines()
            if b.strip()
        ]
        for branch in sorted(set(branches) | {b for b in worktrees if b.startswith(BRANCH_PREFIX)}):
            found = True
            slug = branch.removeprefix(BRANCH_PREFIX)
            path = worktrees.get(branch)
            ahead = "-"
            if branch_exists(branch, repo):
                base = git("merge-base", "HEAD", branch, cwd=repo, check=False)
                if base:
                    ahead = git("rev-list", "--count", f"{base}..{branch}", cwd=repo)
            ids = run_ids_for(path or dogfood_root() / slug, branch, repo)
            done = sum((FINDINGS_DIR / f"{rid}.md").is_file() for rid in ids)
            print(f"{slug}")
            print(f"  repo:     {name}")
            print(f"  branch:   {branch}（コミット {ahead}）")
            print(f"  worktree: {path or '（なし）'}")
            print(f"  runs:     {', '.join(ids) or '-'}（findings {done}/{len(ids)}）")
    if not found:
        print("dogfood の worktree・ブランチはありません")
    return 0


# --- count ---
def in_repo(path: str, name: str) -> bool:
    if name != ".":
        return path.startswith(name + "/")
    return not any(path.startswith(sub + "/") for sub in submodule_paths())


def cmd_count(args: argparse.Namespace) -> int:
    """`just analyze` の report.json から、--repo の下の --tool（と --rule）の指摘を数える。"""
    name = normalize_repo(args.repo)
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DogfoodError(f"{args.report} を読めません（先に `just analyze`）: {exc}") from exc
    rules = set(args.rule or [])
    hits = [
        f
        for f in report.get("findings") or []
        if f.get("tool") == args.tool
        and in_repo(str(f.get("path", "")), name)
        and (not rules or f.get("rule") in rules)
    ]
    by_rule: dict[str, int] = {}
    for f in hits:
        by_rule[str(f.get("rule"))] = by_rule.get(str(f.get("rule")), 0) + 1
    print(f"{name} の {args.tool}: {len(hits)} 件（report: {report.get('generated', '?')}）")
    for rule, n in sorted(by_rule.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"  {n:4d}  {rule}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("start", help="worktree を作り todo_runner を --commit 付きで走らせる")
    p.add_argument("--slug", required=True, help="worktree とブランチ dogfood/<slug> の名前")
    goal = p.add_mutually_exclusive_group(required=True)
    goal.add_argument("--goal", help="todo_runner に渡す目標")
    goal.add_argument("--goal-file", help="目標をこのファイルから読む（worktree の外に置く）")
    p.add_argument(
        "--repo",
        help=f"worktree を作るリポジトリ（アンブレラからの相対パス。既定: {DEFAULT_REPO}）",
    )
    p.add_argument(
        "--runner",
        choices=RUNNERS,
        help="todo_runner を動かすコード（既定: --repo workflow かつプリセット agentflow なら worktree、他は main）",
    )
    p.add_argument("--model", default="sonnet", help="既定: sonnet")
    p.add_argument("--max-iterations", type=int, default=6, help="既定: 6")
    p.add_argument(
        "--base", default="HEAD", help="worktree の起点（既定: HEAD。未コミットの変更は入らない）"
    )
    p.add_argument(
        "--verify-preset",
        choices=PRESETS,
        default="none",
        help="検証コマンドのひな形（既定: none）",
    )
    p.add_argument("--package", help="python-package / ruff-only の対象（--repo からの相対パス）")
    p.add_argument(
        "--import-root",
        help="python-package の import 元（--package からの相対パス。既定: src/ があれば src、無ければ .）",
    )
    p.add_argument(
        "--test-path",
        action="append",
        default=[],
        help="python-package の pytest が集めるパス（--package からの相対パス。複数可。既定: import 元）",
    )
    p.add_argument(
        "--deselect",
        action="append",
        default=[],
        help="プリセットの pytest で外すテストの nodeid（--package 基準。複数可）",
    )
    p.add_argument(
        "--verify", action="append", help="追加の検証コマンド（複数可。プリセットの後に実行）"
    )
    p.add_argument(
        "passthrough", nargs=argparse.REMAINDER, help="-- の後は todo_runner にそのまま渡す"
    )
    p.set_defaults(func=cmd_start)

    p = sub.add_parser(
        "cleanup", help="worktree とブランチを片付ける（findings が揃っているときだけ）"
    )
    p.add_argument("--slug", required=True)
    p.add_argument("--repo", help="省略時は dogfood/<slug> を持つリポジトリを探す")
    p.add_argument("--keep-branch", action="store_true", help="ブランチは残す")
    p.add_argument(
        "--force", action="store_true", help="findings の欠け・未コミットの変更を無視する"
    )
    p.set_defaults(func=cmd_cleanup)

    p = sub.add_parser("list", help="dogfood の worktree とブランチの一覧")
    p.add_argument("--repo", help="省略時はチェックアウト済みの全リポジトリ")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("count", help="report.json の指摘を --repo・--tool で数える（解消数の確認）")
    p.add_argument("--repo", required=True)
    p.add_argument("--tool", required=True, help="report.json の tool（ruff・vulture・jscpd など）")
    p.add_argument("--rule", action="append", help="この rule だけ（複数可）")
    p.add_argument("--report", default=str(REPORT_FILE), help=f"既定: {REPORT_FILE}")
    p.set_defaults(func=cmd_count)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except DogfoodError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
