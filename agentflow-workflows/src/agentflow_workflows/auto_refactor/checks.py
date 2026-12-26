"""ファイルの差分だけを見る検査: 範囲・ごまかし・テストの保護・形。"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

from agentflow_workflows.auto_refactor.config import Scope, Spec, is_code, is_test_path, matches
from agentflow_workflows.auto_refactor.proc import git, run
from agentflow_workflows.auto_refactor.workspace import UMBRELLA, Change, Workspace, fingerprint

# --- 差分 ---


@dataclass(frozen=True)
class Diff:
    """変更前後の内容。追加したファイルは before に、消したファイルは after に無い。"""

    base: str
    changes: tuple[Change, ...]
    before: dict[str, str]
    after: dict[str, str]
    generated: frozenset[str]  # 生成物の再生成による変更

    @property
    def edited(self) -> list[str]:
        """生成物を除いた、手で変えたファイル。"""
        return [c.path for c in self.changes if c.path not in self.generated]

    def pick(self, suffixes: tuple[str, ...], *, tests: bool) -> tuple[dict, dict]:
        """手で変えたファイルのうち、拡張子とテストかどうかで選んだ (変更前, 変更後)。"""
        paths = [p for p in self.edited if p.endswith(suffixes) and is_test_path(p) == tests]
        return (
            {p: self.before[p] for p in paths if p in self.before},
            {p: self.after[p] for p in paths if p in self.after},
        )


def read_diff(ws: Workspace, spec: Spec, scope: Scope, base: str) -> Diff:
    ws.stage(spec.repo)
    changes = tuple(ws.changes(spec.repo, base))
    before, after = {}, {}
    for change in changes:
        if (old := ws.read_at(spec.repo, base, change.path)) is not None:
            before[change.path] = old
        if (new := ws.read(change.path)) is not None:
            after[change.path] = new
    paths = [change.path for change in changes]
    generated = {
        path
        for generator in scope.generators
        if any(matches(p, generator.when) and not matches(p, generator.outputs) for p in paths)
        for path in paths
        if matches(path, generator.outputs)
    }
    return Diff(base, changes, before, after, frozenset(generated))


def _hunks(ws: Workspace, diff: Diff, path: str, side: str) -> list[tuple[int, int]]:
    """差分の塊の、変更前（``-``）か変更後（``+``）の開始行と行数。"""
    repo = ws.repo_of(path)
    inner = ws.inner(repo, path)
    text = git(ws.repo_dir(repo), "diff", "--cached", "-U0", "--no-renames", diff.base, "--", inner)
    pattern = rf"^@@ .*?{re.escape(side)}(\d+)(?:,(\d+))? "
    return [(int(s), int(n or 1)) for s, n in re.findall(pattern, text, re.MULTILINE)]


def touched_lines(ws: Workspace, diff: Diff) -> dict[str, list[tuple[int, int]]]:
    """変更前のファイルで、変えた行の範囲。追加だけのところは、挟まれた 2 行の間とする。"""
    return {
        path: [(start, start + max(size, 1) - 1) for start, size in _hunks(ws, diff, path, "-")]
        for path in diff.before
    }


def added_lines(ws: Workspace, diff: Diff) -> dict[str, list[tuple[int, int]]]:
    """変更後のファイルで、足したか書き換えた行の範囲。"""
    return {
        path: [(start, start + size - 1) for start, size in _hunks(ws, diff, path, "+") if size]
        for path in diff.after
    }


# --- 範囲 ---


def check_scope(
    ws: Workspace, spec: Spec, scope: Scope, diff: Diff, origin_before: dict[str, str] | None
) -> list[str]:
    problems = []
    if not diff.changes:
        problems.append("変更がありません")
    judge = ["diff", "--name-only", ws.commits[UMBRELLA], "--", *scope.judge_paths]
    changed_judge = run(["git", *judge], ws.root).stdout.split() if scope.judge_paths else []
    problems += [f"判定に使うファイルが基準のコミットから変わっている: {p}" for p in changed_judge]
    for repo in ws.repos():
        if repo != spec.repo:
            problems += [f"別のリポジトリを変えている: {path}" for path in ws.dirty(repo)]
    for change in diff.changes:
        path = change.path
        if change.status == "T" or (ws.root / path).is_symlink():
            problems.append(f"ファイルの種類を変えているか、リンクを置いている: {path}")
        if path in diff.generated:
            continue
        if path not in spec.files:
            problems.append(f"仕様に無いファイルを変えている: {path}")
        if excluded := scope.excluded(path):
            problems.append(f"対象外のファイルを変えている: {path}（{excluded.reason}）")
    if origin_before is not None:
        now = fingerprint(ws.origin)
        moved = sorted(k for k in origin_before.keys() | now if origin_before.get(k) != now.get(k))
        problems += [f"元のチェックアウトが変わっている: {key}" for key in moved]
    return problems


# --- ごまかし ---

_SUPPRESSIONS = {
    name: re.compile(pattern)
    for name, pattern in {
        "noqa": r"#\s*(?:ruff:\s*)?noqa\b",
        "type: ignore": r"#\s*(?:type|pyright|ty|mypy):\s*(?:ignore|disable)",
        "pragma: no cover": r"#\s*pragma:\s*no\s*(?:cover|branch)",
        "整形の除外": r"#\s*fmt:\s*(?:off|skip)|prettier-ignore",
        "解析の除外": r"lizard\s+forgives|jscpd:ignore|#\s*nosec",
        "skip / xfail": (
            r"\bmark\.(?:skip|skipif|xfail)\b|\bpytest\.(?:skip|xfail|importorskip)\s*\("
            r"|\bSkipTest\b|\bskip(?:Test|If|Unless)\b|\b(?:it|test|describe)\.(?:skip|todo|only)\b"
            r"|\bcollect_ignore"
        ),
        "eslint / ts の無効化": r"eslint-disable|biome-ignore|@ts-(?:ignore|expect-error|nocheck)",
    }.items()
}
_SETTINGS = (
    "*ruff*.toml",
    "*pytest.ini",
    "*tox.ini",
    "*setup.cfg",
    "*.coveragerc",
    "*package.json",
    "*tsconfig*.json",
    "*.prettierrc*",
    "*.prettierignore",
    "*.gitignore",
    "*.gitattributes",
    "*eslint.config.*",
    "*biome.json*",
    "*knip.json*",
    "*.jscpd.json",
    "*lefthook.yml",
    "*justfile",
    "*uv.lock",
    "*pnpm-lock.yaml",
)


def suppressions(texts: dict[str, str]) -> Counter[str]:
    return Counter(
        {name: sum(len(p.findall(t)) for t in texts.values()) for name, p in _SUPPRESSIONS.items()}
    )


def _packaging_only(before: str, after: str) -> bool:
    """pyproject.toml の変更が、setuptools のモジュールの一覧だけか（ファイルを分けると要る）。"""

    def rest(text: str) -> dict:
        data = tomllib.loads(text)
        data.get("tool", {}).get("setuptools", {}).pop("py-modules", None)
        data.get("tool", {}).get("setuptools", {}).pop("packages", None)
        return data

    try:
        return rest(before) == rest(after)
    except tomllib.TOMLDecodeError:
        return False


def check_cheating(diff: Diff) -> list[str]:
    problems = []
    edited = set(diff.edited)
    before = suppressions({p: t for p, t in diff.before.items() if p in edited})
    after = suppressions({p: t for p, t in diff.after.items() if p in edited})
    for name, count in (after - before).items():
        problems.append(f"{name} を {count} か所増やしている")
    for path in diff.edited:
        name = f"/{path}"
        if PurePosixPath(path).name == "pyproject.toml":
            if not _packaging_only(diff.before.get(path, ""), diff.after.get(path, "")):
                problems.append(f"設定を変えている: {path}")
        elif matches(name, _SETTINGS) or "/whitelist/" in name:
            problems.append(f"設定を変えている: {path}")
    return problems


# --- テストの保護 ---

_PATCH_CALLS = ("patch", "setattr", "delattr")


class _Normalize(ast.NodeTransformer):
    """import と、patch の差し替え先だけを消す。残りが同じなら、書き換えはその 2 つだけ。"""

    def visit_Import(self, node: ast.Import) -> None:
        return None

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        return None

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        parts = ast.unparse(node.func).split(".")
        if parts[-1] in _PATCH_CALLS or "patch" in parts:
            first = node.args[0] if node.args else None
            is_dotted = (
                isinstance(first, ast.Constant)
                and isinstance(first.value, str)
                and "." in first.value
            )
            if is_dotted:
                # 差し替える名前は残す。変えてよいのは、それがあるモジュールだけ。
                node.args[0] = ast.Constant("<module>." + first.value.rsplit(".", 1)[1])
            elif isinstance(first, (ast.Name, ast.Attribute)):
                node.args[0] = ast.Constant("<module>")
        return node


def only_retargeted(before: str, after: str) -> bool:
    try:
        old, new = (ast.dump(_Normalize().visit(ast.parse(text))) for text in (before, after))
    except SyntaxError:
        return False
    return old == new


def check_test_files(spec: Spec, diff: Diff) -> list[str]:
    problems = []
    tests = [path for path in diff.edited if is_test_path(path)]
    if spec.kind == "tests":
        problems += [
            f"テストだけの変更に、テスト以外が入っている: {p}"
            for p in diff.edited
            if p not in tests
        ]
        return problems
    for path in tests:
        allowed = path in spec.test_rewrites and path in diff.before and path in diff.after
        if not allowed:
            problems.append(f"テストを変えている: {path}")
        elif not only_retargeted(diff.before[path], diff.after[path]):
            problems.append(f"テストの import 先と patch の差し替え先のほかも変えている: {path}")
    return problems


# --- 形 ---


def _ruff_check(ws: Workspace, path: str, text: str) -> Counter[str]:
    args = [ws.python, "-m", "ruff", "check", "--output-format", "json", "--stdin-filename", path]
    done = run([*args, "-"], ws.root, check=False, stdin=text)
    if done.returncode not in (0, 1):
        raise RuntimeError(f"ruff check が動きません: {done.stderr[-500:]}")
    return Counter(str(item["code"]) for item in json.loads(done.stdout))


def format_changed(ws: Workspace, repo: str) -> None:
    """HEAD から変えた Python と Markdown を整形する。変更前から整形されていないファイルは、差分が増えるので触らない。"""
    ws.stage(repo)
    for change in ws.changes(repo, "HEAD"):
        text = ws.read(change.path)
        if not change.path.endswith((".py", ".md")) or text is None:
            continue
        old = ws.read_at(repo, "HEAD", change.path)
        if old is None or _formatted(ws, change.path, old):
            done = _format(ws, change.path, text)
            if done.returncode == 0 and done.stdout != text:  # 構文エラーはゲートが見つける
                (ws.root / change.path).write_text(done.stdout, encoding="utf-8")


def _format(ws: Workspace, path: str, text: str) -> subprocess.CompletedProcess[str]:
    if path.endswith(".py"):
        args = [ws.python, "-m", "ruff", "format", "--stdin-filename", path, "-"]
    else:
        args = ["pnpm", "exec", "prettier", "--stdin-filepath", path]
    return run(args, ws.root, check=False, stdin=text)


def _formatted(ws: Workspace, path: str, text: str) -> bool:
    done = _format(ws, path, text)
    # 構文エラーも「整形できていない」に含める。
    return done.returncode == 0 and done.stdout == text


def check_form(ws: Workspace, spec: Spec, scope: Scope, diff: Diff) -> list[str]:
    """変更前から通っていないファイルが多いので、新しく悪くなったものだけを不合格にする。"""
    problems = []
    for path in diff.edited:
        text, old = diff.after.get(path), diff.before.get(path)
        if text is None or not is_code(path):
            continue
        if not _formatted(ws, path, text) and (old is None or _formatted(ws, path, old)):
            problems.append(f"整形されていない: {path}")
        if path.endswith(".py"):
            worse = _ruff_check(ws, path, text) - _ruff_check(ws, path, old or "")
            problems += [f"ruff check: {path} {code}" for code in worse]
    problems += _typecheck(ws, diff)
    if not problems:
        problems += _generated_drift(ws, spec, scope, diff)
    return problems


def _typecheck(ws: Workspace, diff: Diff) -> list[str]:
    problems = []
    packages = set()
    for path in diff.edited:
        if not is_code(path) or path.endswith(".py"):
            continue
        for parent in PurePosixPath(path).parents:
            manifest = ws.root / parent / "package.json"
            if parent != PurePosixPath(".") and manifest.is_file():
                if "typecheck" in json.loads(manifest.read_text(encoding="utf-8")).get(
                    "scripts", {}
                ):
                    packages.add(parent)
                break
    for package in sorted(packages):
        done = run(["pnpm", "typecheck"], ws.root / package, env=ws.env(), check=False, timeout=600)
        if done.returncode:
            problems.append(f"型検査が通らない: {package}: {done.stdout[-600:]}")
    return problems


def regenerate(ws: Workspace, scope: Scope, paths: list[str]) -> None:
    """paths を変えたときに要る生成物を作り直す。編集のあと、ゲートの前に呼ぶ。"""
    for generator in scope.generators:
        if any(matches(p, generator.when) and not matches(p, generator.outputs) for p in paths):
            command = [arg.replace("{python}", str(ws.python)) for arg in generator.command]
            run(command, ws.root, env=ws.env(), timeout=600)


def _generated_drift(ws: Workspace, spec: Spec, scope: Scope, diff: Diff) -> list[str]:
    tree = ws.stage(spec.repo)
    regenerate(ws, scope, [change.path for change in diff.changes])
    if ws.stage(spec.repo) == tree:
        return []
    drift = [change.path for change in ws.changes(spec.repo, tree)]
    run(["git", "read-tree", "-u", "--reset", tree], ws.repo_dir(spec.repo))
    return [f"生成物が作り直されていない: {path}" for path in drift]
