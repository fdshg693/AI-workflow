#!/usr/bin/env python3
"""agentflow のドッグフーディング用 worktree を作り、todo_runner を走らせ、片付ける。

    python dogfood.py start --slug <s> --goal "<目標>" [--verify-preset agentflow|automation|issue-to-pr|none]
                            [--verify "<cmd>"]... [--model sonnet] [--max-iterations 6] [--base HEAD]
                            [-- <todo_runner へそのまま渡す引数>]
    python dogfood.py cleanup --slug <s> [--keep-branch] [--force]
    python dogfood.py list

標準ライブラリだけで動く。メインのチェックアウトの .claude/skills/agentflow-dogfood/scripts/ から
実行する前提で、アンブレラ（uv の workspace）とメインのチェックアウトはこのファイルの位置から求める。

todo_runner は `agentflow` コマンドではなく `python -m` と `PYTHONPATH=<worktree>/agentflow/src` で動かす。
グローバルの agentflow やアンブレラの venv の editable インストールは、メインのチェックアウトを指すため。
設定・.env・ログはメインのチェックアウトのもの（agentflow/config.toml・.env・logs/）を使う。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve()
# scripts/ → agentflow-dogfood/ → skills/ → .claude/ → workflow（メインのチェックアウト）
WORKFLOW = SCRIPT.parents[4]
UMBRELLA = WORKFLOW.parent
AGENTFLOW = WORKFLOW / "agentflow"
TODO_RUNNER_MODULE = "agentflow.workflows.todo_runner.todo_runner"
# worktree の中の相対パス（src レイアウトのソース）
SRC_IN_WORKTREE = Path("agentflow") / "src"
# 設定と .env はメインのチェックアウトのもの（gitignore されていて worktree には無い）
CONFIG_FILE = AGENTFLOW / "config.toml"
ENV_FILE = AGENTFLOW / ".env"
# ログは worktree ではなくメインのチェックアウトの決まった場所に残す（codex・copilot_cli の専用 home もこの下）
LOG_DIR = AGENTFLOW / "logs"
RUNS_DIR = LOG_DIR / "runs"
FINDINGS_DIR = AGENTFLOW / "dogfood" / "findings"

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
# editable で入っているパッケージ: プリセット名 → (worktree 内のディレクトリ, import 元の相対パス, 外すテスト)。
# 外すテストの nodeid は --rootdir（= パッケージのディレクトリ）基準
EDITABLE_PRESETS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "agentflow": ("agentflow", "src", AGENTFLOW_DESELECT),
    "automation": ("automation", ".", ()),
    # リポジトリのフォルダ名が "workflow" であることを確かめるテスト。worktree は <slug> の名前になる
    "issue-to-pr": (
        "issue-to-pr",
        ".",
        ("tests/test_git_target.py::test_repo_root_is_the_workflow_checkout",),
    ),
}
PRESETS = (*EDITABLE_PRESETS, "none")


class DogfoodError(Exception):
    pass


# --- 環境 ---
def dogfood_root() -> Path:
    env = os.environ.get("AGENTFLOW_DOGFOOD_ROOT")
    return Path(env).expanduser().resolve() if env else DEFAULT_ROOT


def git(*args: str, cwd: Path = WORKFLOW, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False
    )
    if check and proc.returncode != 0:
        raise DogfoodError(f"git {' '.join(args)} が失敗しました: {proc.stderr.strip()}")
    return proc.stdout.strip()


def check_main_checkout() -> None:
    """worktree の中の dogfood.py（コミットされた同じファイル）から実行されたら止める。"""
    if not (UMBRELLA / "pyproject.toml").is_file() or not (AGENTFLOW / "pyproject.toml").is_file():
        raise DogfoodError(
            f"アンブレラが見つかりません（{UMBRELLA}）。メインのチェックアウトの "
            ".claude/skills/agentflow-dogfood/scripts/dogfood.py から実行してください"
        )
    if not CONFIG_FILE.is_file():
        raise DogfoodError(
            f"{CONFIG_FILE} がありません。{AGENTFLOW / 'config.example.toml'} をコピーしてください"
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


def branch_exists(branch: str) -> bool:
    return bool(git("branch", "--list", branch))


def registered_worktrees() -> dict[str, Path]:
    """branch（refs/heads/ を除いた名前）→ worktree のパス。"""
    out: dict[str, Path] = {}
    path: Path | None = None
    for line in git("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line.startswith("branch ") and path is not None:
            out[line.removeprefix("branch refs/heads/")] = path
    return out


# --- start ---
def verify_commands(preset: str, worktree: Path) -> list[str]:
    u, w = str(UMBRELLA), str(worktree)
    cfg = f"{u}/pyproject.toml"
    uv = f"uv run --project {shlex.quote(u)}"
    if preset == "none":
        return []
    # editable のパッケージ: PYTHONPATH を付けないとメインのチェックアウトのコードを import する。
    # --rootdir をパッケージのディレクトリにする: worktree のルートにすると importlib モードが
    # テストを "automation.tests..." と名付け、本物の automation パッケージを隠す
    # テストは import 元の下だけを集める（agentflow は src/。logs/ の codex_home などを拾わない）
    subdir, import_root, deselect = EDITABLE_PRESETS[preset]
    target = f"{w}/{subdir}"
    pythonpath = os.path.normpath(f"{target}/{import_root}")
    pytest_cmd = (
        f"env PYTHONPATH={shlex.quote(pythonpath)} {uv} pytest {shlex.quote(pythonpath)} -q -x"
        f" -c {shlex.quote(cfg)} --rootdir {shlex.quote(target)}"
    )
    pytest_cmd += "".join(f" --deselect {d}" for d in deselect)
    return [
        f"{uv} ruff format --config {shlex.quote(cfg)} {shlex.quote(target)}",
        f"{uv} ruff check --config {shlex.quote(cfg)} {shlex.quote(target)}",
        pytest_cmd,
    ]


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


def child_env(worktree: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in NESTED_ENV}
    env.pop("VIRTUAL_ENV", None)  # uv run --project のアンブレラの venv を使わせる
    # worktree のコードを import させる（アンブレラの venv の editable はメインのチェックアウトを指す）
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (str(worktree / SRC_IN_WORKTREE), env.get("PYTHONPATH")) if p
    )
    # worktree の agentflow は自分の agentflow/.env（gitignore されていて無い）しか探さないので、
    # メインのチェックアウトの .env を渡す。設定済みの環境変数は上書きしない
    for key, value in read_env_file(ENV_FILE).items():
        env.setdefault(key, value)
    for name in ("AGENTFLOW_CONFIG", "AGENTFLOW_LOG_DIR"):
        env.pop(name, None)  # --config / --log-dir で明示する
    return env


def cmd_start(args: argparse.Namespace) -> int:
    check_main_checkout()
    worktree, branch = paths_for(args.slug)
    if worktree.exists():
        raise DogfoodError(
            f"{worktree} が既にあります。`cleanup --slug {args.slug}` で片付けてください"
        )
    if branch_exists(branch):
        raise DogfoodError(
            f"ブランチ {branch} が既にあります。別の --slug にするか cleanup してください"
        )
    dirty = git("status", "--porcelain")
    if dirty:
        print(
            f"注意: メインのチェックアウトに未コミットの変更があります。worktree は {args.base} から作るので入りません",
            file=sys.stderr,
        )

    passthrough = list(args.passthrough or [])
    if passthrough and passthrough[0] == "--":
        passthrough = passthrough[1:]
    verifies = verify_commands(args.verify_preset, worktree) + list(args.verify or [])

    worktree.parent.mkdir(parents=True, exist_ok=True)
    git("worktree", "add", "-b", branch, str(worktree), args.base)
    print(
        f"worktree: {worktree}（{branch}、base {git('rev-parse', '--short', args.base)}）",
        flush=True,
    )

    # --package/--extra: アンブレラの venv に claude コアの SDK が無くても入れる（uv run は他のパッケージを消さない）
    cmd = [
        "uv", "run", "--project", str(UMBRELLA), "--package", "agentflow", "--extra", "claude",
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
    print("起動: " + shlex.join(cmd), flush=True)

    run_id: str | None = None
    proc = subprocess.Popen(
        cmd,
        # python -m は cwd を sys.path の先頭に入れる。worktree の src を cwd にして、そのコードを確実に使う
        cwd=worktree / SRC_IN_WORKTREE,
        env=child_env(worktree),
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
    print(f"worktree: {worktree}")
    print(f"branch:   {branch}")
    if run_id:
        print(f"記録:     {runs_command('show', run_id)}")
        print(f"findings: {FINDINGS_DIR / (run_id + '.md')}")
    print(f"片付け:   python {SCRIPT} cleanup --slug {args.slug}")
    return code


def runs_command(*args: str) -> str:
    """実行記録を引くコマンド（メインのチェックアウトの agentflow で、dogfood のログディレクトリを見る）。"""
    return shlex.join(
        ["uv", "run", "--project", str(UMBRELLA), "python", "-m", "agentflow.runs", *args,
         "--log-dir", str(LOG_DIR)]
    )  # fmt: skip


# --- cleanup ---
def run_ids_for(worktree: Path, branch: str) -> list[str]:
    """ブランチのコミットのトレーラ Run-Id と、meta.json の workdir / branch が一致する実行。"""
    ids: list[str] = []
    if branch_exists(branch):
        base = git("merge-base", "HEAD", branch, check=False)
        rng = f"{base}..{branch}" if base else branch
        out = git("log", "--format=%(trailers:key=Run-Id,valueonly)", rng)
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


def cmd_cleanup(args: argparse.Namespace) -> int:
    check_main_checkout()
    worktree, branch = paths_for(args.slug)
    registered = registered_worktrees().get(branch)
    if not worktree.exists() and registered is None and not branch_exists(branch):
        raise DogfoodError(f"{args.slug} の worktree もブランチ {branch} もありません")

    problems: list[str] = []
    ids = run_ids_for(worktree, branch)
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
        git("worktree", "remove", "--force", str(registered or worktree))
        print(f"worktree を削除: {registered or worktree}")
    git("worktree", "prune")
    if branch_exists(branch) and not args.keep_branch:
        git("branch", "-D", branch)
        print(f"ブランチを削除: {branch}")
    if ids:
        print("実行: " + ", ".join(ids))
    return 0


# --- list ---
def cmd_list(_: argparse.Namespace) -> int:
    check_main_checkout()
    worktrees = registered_worktrees()
    branches = [
        b.strip().lstrip("*+ ").strip()
        for b in git("branch", "--list", f"{BRANCH_PREFIX}*").splitlines()
        if b.strip()
    ]
    names = sorted(set(branches) | {b for b in worktrees if b.startswith(BRANCH_PREFIX)})
    if not names:
        print("dogfood の worktree・ブランチはありません")
        return 0
    for branch in names:
        slug = branch.removeprefix(BRANCH_PREFIX)
        path = worktrees.get(branch)
        ahead = "-"
        if branch_exists(branch):
            base = git("merge-base", "HEAD", branch, check=False)
            if base:
                ahead = git("rev-list", "--count", f"{base}..{branch}")
        ids = run_ids_for(path or dogfood_root() / slug, branch)
        done = sum((FINDINGS_DIR / f"{rid}.md").is_file() for rid in ids)
        print(f"{slug}")
        print(f"  branch:   {branch}（コミット {ahead}）")
        print(f"  worktree: {path or '（なし）'}")
        print(f"  runs:     {', '.join(ids) or '-'}（findings {done}/{len(ids)}）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("start", help="worktree を作り todo_runner を --commit 付きで走らせる")
    p.add_argument("--slug", required=True, help="worktree とブランチ dogfood/<slug> の名前")
    p.add_argument("--goal", required=True, help="todo_runner に渡す目標")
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
    p.add_argument("--keep-branch", action="store_true", help="ブランチは残す")
    p.add_argument(
        "--force", action="store_true", help="findings の欠け・未コミットの変更を無視する"
    )
    p.set_defaults(func=cmd_cleanup)

    p = sub.add_parser("list", help="dogfood の worktree とブランチの一覧")
    p.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except DogfoodError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
