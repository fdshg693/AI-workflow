"""外から見える形: 公開関数の名前・引数、CLI のヘルプ、設定キー。"""

from __future__ import annotations

import ast
import re
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

from agentflow_workflows.auto_refactor.guard import FunctionNode
from agentflow_workflows.auto_refactor.proc import run
from agentflow_workflows.auto_refactor.workspace import Workspace

_TS_EXPORT_RE = re.compile(
    r"^export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|const|let|class|type|interface|enum)\s+(\w+)",
    re.MULTILINE,
)
_CHOICES_RE = re.compile(r"\{([\w-]+(?:,[\w-]+)*)\}")
_CONFIG_NAME_RE = re.compile(r"config|settings|env", re.IGNORECASE)
_ENV_NAME_RE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
_LISTED_RE = re.compile(r"^(?: {2,6}|│ )([a-z][\w-]*)(?: {2,}.*)?$", re.MULTILINE)
MAX_HELP_DEPTH = 3
HELP_OK = "exit 0\n"
HELP_JOBS = 6
HELP_TIMEOUT_SECONDS = 30


# --- 公開関数 ---


def _is_public(name: str) -> bool:
    return not name.startswith("_") or name == "__init__"


def _signature(node: FunctionNode) -> str:
    kinds = [ast.unparse(d) for d in node.decorator_list]
    prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
    shown = [k for k in kinds if k in ("property", "staticmethod", "classmethod")]
    return f"{prefix}({ast.unparse(_without_annotations(node.args))}) {' '.join(shown)}".strip()


def _without_annotations(args: ast.arguments) -> ast.arguments:
    """型注釈を直すだけなら形は変わらない。"""
    args = ast.parse(f"def f({ast.unparse(args)}): pass").body[0].args  # type: ignore[attr-defined]
    for arg in ast.walk(args):
        if isinstance(arg, ast.arg):
            arg.annotation = None
    return args


def _definitions(body: list[ast.stmt], prefix: str = "") -> Iterator[tuple[str, str]]:
    for node in body:
        if isinstance(node, FunctionNode) and _is_public(node.name):
            yield prefix + node.name, _signature(node)
        elif isinstance(node, ast.ClassDef) and _is_public(node.name):
            yield prefix + node.name, f"class({', '.join(ast.unparse(b) for b in node.bases)})"
            yield from _definitions(node.body, f"{prefix}{node.name}.")
        elif prefix and isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            # dataclass などのフィールド。__init__ の引数になる。
            if _is_public(node.target.id):
                default = ast.unparse(node.value) if node.value else ""
                yield prefix + node.target.id, f"field {default}".strip()
        elif not prefix and isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and _is_public(target.id):
                    yield target.id, "value"
        elif isinstance(node, (ast.If, ast.Try)):
            yield from _definitions(node.body, prefix)


def _imported(tree: ast.Module) -> set[str]:
    return {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }


def python_changes(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """無くなった・引数が変わった公開の名前。``パス::名前`` で返す。追加は数えない。

    別のファイルへ移しても、元のモジュールが同じ名前で import し直していれば変化とみなさない。
    """
    moved: dict[str, set[str]] = {}
    for source in after.values():
        for name, shape in _definitions(ast.parse(source).body):
            moved.setdefault(name, set()).add(shape)
    changed = []
    for path, source in before.items():
        tree = ast.parse(after.get(path, ""))
        now = dict(_definitions(tree.body))
        imported = _imported(tree)
        for name, shape in _definitions(ast.parse(source).body):
            if now.get(name) == shape:
                continue
            reexported = name.split(".")[0] in imported and shape in moved.get(name, set())
            if name in now or not reexported:
                changed.append(f"{path}::{name}")
    return changed


def ts_changes(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """無くなった export。引数までは見ない（TS/JS は「守りの強さ」が測れず、そこで止まる）。"""
    return [
        f"{path}::{name}"
        for path, source in before.items()
        for name in _TS_EXPORT_RE.findall(source)
        if name not in _TS_EXPORT_RE.findall(after.get(path, ""))
    ]


# --- 設定キー ---


def _literal(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _config_keys(path: str, source: str) -> set[str]:
    """設定を読むファイルで添字と ``.get()`` に使う文字列と、どのファイルでも環境変数らしい名前。"""
    tree = ast.parse(source)
    imports = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    reads = bool({"tomllib", "yaml"} & imports or _CONFIG_NAME_RE.search(PurePosixPath(path).stem))
    keys: set[str] = set()
    for node in ast.walk(tree):
        text = _literal(node)
        if text and _ENV_NAME_RE.fullmatch(text):
            keys.add(text)
        if not reads:
            continue
        if isinstance(node, ast.Subscript):
            keys.add(_literal(node.slice) or "")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("get", "pop", "setdefault") and node.args:
                keys.add(_literal(node.args[0]) or "")
    return keys - {""}


def key_changes(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """変えたファイル全体での、設定キーの増減。ファイルの間の移動は数えない。"""
    old = {key for path, source in before.items() for key in _config_keys(path, source)}
    new = {key for path, source in after.items() for key in _config_keys(path, source)}
    # 設定を読まないファイルへ移すと数えられなくなるので、文字列として残っていれば変化としない。
    texts = {_literal(n) for s in after.values() for n in ast.walk(ast.parse(s))}
    was = {_literal(n) for s in before.values() for n in ast.walk(ast.parse(s))}
    return sorted(f"key:{key}" for key in (old - texts) | (new - was))


# --- CLI のヘルプ ---


def _subcommand_candidates(text: str) -> list[str]:
    """ヘルプの一覧から、サブコマンドかもしれない名前を拾う。

    argparse（``{a,b}`` と、字下げした一覧）と Typer の表のどちらも読む。位置引数の名前なども
    混ざるので、呼び出し側が実際に起動して確かめる。
    """
    names = [name for found in _CHOICES_RE.findall(text) for name in found.split(",")]
    names += _LISTED_RE.findall(text)
    return list(dict.fromkeys(names))


def _help_tree(ws: Workspace, command: list[str]) -> dict[str, str]:
    """サブコマンドまでのヘルプ。キーは引数の並び。

    ``--help`` をファイル名と読んで書き込むコマンドもあるので、空の一時フォルダで動かす。
    """
    with tempfile.TemporaryDirectory(prefix="auto-refactor-help-") as folder:
        return _help_in(ws, command, Path(folder))


def _help_in(ws: Workspace, command: list[str], cwd: Path) -> dict[str, str]:
    env = ws.env(COLUMNS="100", NO_COLOR="1", TERM="dumb")

    def show(args: tuple[str, ...]) -> str:
        try:
            done = run(
                [*command, *args, "--help"],
                cwd,
                env=env,
                check=False,
                timeout=HELP_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            # 引数を見ずにサーバーを起動するコマンドもある。起動に失敗したときと同じく扱う。
            return "timeout\n"
        return f"exit {done.returncode}\n{done.stdout}"

    found = {"": show(())}
    level: list[tuple[str, ...]] = [()]
    with ThreadPoolExecutor(HELP_JOBS) as pool:
        for _ in range(MAX_HELP_DEPTH):
            tries = [
                (parent, (*parent, name))
                for parent in level
                if found[" ".join(parent)].startswith(HELP_OK)
                for name in _subcommand_candidates(found[" ".join(parent)])
            ]
            texts = list(pool.map(show, [args for _, args in tries]))
            level = []
            for (parent, args), text in zip(tries, texts, strict=True):
                # サブコマンドでなければ、親と同じヘルプかエラーになる。
                if text.startswith(HELP_OK) and text != found[" ".join(parent)]:
                    found[" ".join(args)] = text
                    level.append(args)
    return found


def help_texts(ws: Workspace, packages: set[str], scripts: list[str]) -> dict[str, str]:
    """パッケージのコンソールスクリプトと、argparse を使う単独のスクリプトのヘルプ。"""
    texts: dict[str, str] = {}
    for package in sorted(packages):
        manifest = ws.root / package / "pyproject.toml"
        if not manifest.is_file():
            continue
        project = tomllib.loads(manifest.read_text(encoding="utf-8")).get("project", {})
        for name in project.get("scripts", {}):
            command = ws.python.parent / name
            if command.is_file():
                tree = _help_tree(ws, [str(command)])
                texts |= {f"help:{name} {args}".strip(): text for args, text in tree.items()}
    for path in scripts:
        source = ws.read(path)
        if source and "ArgumentParser(" in source and "__main__" in source:
            tree = _help_tree(ws, [str(ws.python), str(ws.root / path)])
            texts |= {f"help:{path} {args}".strip(): text for args, text in tree.items()}
    return texts
