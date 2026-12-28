"""新しく作った関数・クラスについて、レビューが「移しただけでないか」を判断するための事実。

良し悪しは決めない。呼び出し元を読まないと分からない作りのしるし（引数の書き換え・相互の呼び出し・
本文の丸ごとの移動）を数え、レビューの確認事項にする。
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator

from agentflow_workflows.auto_refactor.guard import FunctionNode, functions_of

_MUTATORS = frozenset(
    "add append appendleft clear discard extend insert pop popitem remove setdefault update".split()
)
# 本文のこの割合以上が 1 つの関数へそのまま移っていたら知らせる。
MOVED_SHARE = 0.6

Functions = dict[str, FunctionNode]


def _functions(sources: dict[str, str]) -> Functions:
    return {
        name: node for source in sources.values() for name, node in functions_of(ast.parse(source))
    }


def _classes(sources: dict[str, str]) -> dict[str, ast.ClassDef]:
    return {
        node.name: node
        for source in sources.values()
        for node in ast.parse(source).body
        if isinstance(node, ast.ClassDef)
    }


def _short(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def _root(node: ast.AST) -> tuple[str, int]:
    """``a.b[0].c`` の先頭の名前と、そこからの深さ。"""
    depth = 0
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node, depth = node.value, depth + 1
    return (node.id if isinstance(node, ast.Name) else ""), depth


def _written(node: FunctionNode) -> Iterator[ast.AST]:
    for inner in ast.walk(node):
        if isinstance(inner, (ast.Attribute, ast.Subscript)):
            if isinstance(inner.ctx, (ast.Store, ast.Del)):
                yield inner
        elif isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute):
            if inner.func.attr in _MUTATORS:
                yield inner.func


def mutated_parameters(node: FunctionNode) -> list[str]:
    """中身を書き換える引数。``self`` は、持っている別のオブジェクトの属性を書き換えるときだけ数える。"""
    args = node.args
    names = [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    found = []
    for target in _written(node):
        name, depth = _root(target)
        if name in ("self", "cls"):
            stored = isinstance(target, ast.Attribute) and isinstance(target.ctx, ast.Store)
            if stored and depth >= 2:
                found.append(ast.unparse(target.value))
        elif name in names:
            found.append(name)
    return list(dict.fromkeys(found))


def _uses(node: ast.AST) -> set[str]:
    names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    return names | {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def _lines(node: FunctionNode) -> Counter[str]:
    body = "\n".join(ast.unparse(statement) for statement in node.body)
    return Counter(line.strip() for line in body.splitlines())


def _callers(name: str, functions: Functions) -> list[str]:
    return [f for f, node in functions.items() if f != name and _short(name) in _uses(node)]


def new_definitions(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """新しい関数とクラスを、1 つ 1 行で説明する。別のファイルへ移しただけのものは数えない。"""
    old, now = _functions(before), _functions(after)
    known = {_short(name) for name in old}
    fresh = {name: node for name, node in now.items() if _short(name) not in known}
    lines = []
    for name, node in _classes(after).items():
        if name not in _classes(before):
            makers = [f for f in _callers(name, now) if not f.startswith(f"{name}.")]
            methods = sum(isinstance(item, FunctionNode) for item in node.body)
            lines.append(f"クラス `{name}`（メソッド {methods}、使う場所: {_listed(makers)}）")
    for name, node in fresh.items():
        facts = [f"使う場所: {_listed(_callers(name, now))}"]
        if mutated := mutated_parameters(node):
            facts.append(f"受け取った `{'`・`'.join(mutated)}` を書き換える")
        partners = [o for o in fresh if o != name and _short(o) in _uses(node)]
        if mutual := [o for o in partners if _short(name) in _uses(fresh[o])]:
            facts.append(f"`{'`・`'.join(mutual)}` と互いに呼び合う")
        for origin, share in _moved_from(node, old, now):
            facts.append(f"`{origin}` の変更前の本文の {share:.0%} がそのまま入っている")
        lines.append(f"関数 `{name}`（{'、'.join(facts)}）")
    return lines


def _moved_from(node: FunctionNode, old: Functions, now: Functions) -> Iterator[tuple[str, float]]:
    here = _lines(node)
    for name, origin in old.items():
        if name in now and ast.dump(now[name]) == ast.dump(origin):
            continue
        lines = _lines(origin)
        share = (lines & here).total() / max(1, lines.total())
        if share >= MOVED_SHARE:
            yield name, share


def _listed(names: list[str]) -> str:
    return "、".join(f"`{name}`" for name in names[:5]) or "変えたファイルの中には無い"
