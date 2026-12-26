"""差分を渡すと合否と理由を返すゲート。速い検査から順に流し、最初の不合格で止める。

検査が例外で止まったときも不合格にする。調べられなかったものを採用しないため。
"""

from __future__ import annotations

import ast
import re
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace

from agentflow_workflows.auto_refactor import checks, measure, shape, surface, testing
from agentflow_workflows.auto_refactor.config import (
    GateConfig,
    Group,
    Scope,
    Spec,
    is_code,
    is_test_path,
)
from agentflow_workflows.auto_refactor.guard import changed_functions, check_guard
from agentflow_workflows.auto_refactor.workspace import Workspace

CHECK_NAMES = (
    "scope",
    "cheating",
    "tests",
    "form",
    "surface",
    "metrics",
    "behavior",
    "guard",
)


@dataclass
class CheckResult:
    name: str
    passed: bool
    problems: list[str] = field(default_factory=list)
    # 不合格にはしないが、レビューで必ず見てほしいこと。
    review: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)
    seconds: float = 0.0


@dataclass
class GateResult:
    checks: list[CheckResult]
    skipped: list[str]

    @property
    def passed(self) -> bool:
        return not self.skipped and all(check.passed for check in self.checks)

    def check(self, name: str) -> CheckResult:
        return next(check for check in self.checks if check.name == name)

    @property
    def stopped_by(self) -> str | None:
        return next((check.name for check in self.checks if not check.passed), None)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "stopped_by": self.stopped_by,
            "checks": [asdict(check) for check in self.checks],
            "skipped": self.skipped,
        }


@dataclass(frozen=True)
class Protection:
    """変更前のコードとテストで、守りを確かめて合格した関数（``パス::関数``）と、その結果。"""

    functions: tuple[str, ...]
    check: CheckResult


Outcome = tuple[list[str], list[str], dict]


class Gate:
    """1 つの差分の判定。base から、いまの作業ツリーまでを調べる。"""

    def __init__(
        self,
        ws: Workspace,
        spec: Spec,
        scope: Scope,
        config: GateConfig,
        *,
        base: str = "HEAD",
        origin_before: dict[str, str] | None = None,
        protection: Protection | None = None,
    ):
        self.ws, self.spec, self.scope, self.config = ws, spec, scope, config
        self.base = ws.rev(spec.repo, base)
        self.origin_before = origin_before
        self.protected = protection
        self.diff = checks.read_diff(ws, spec, scope, self.base)
        self.all_groups = testing.load_groups(ws, scope)
        self.groups = testing.affected_groups(ws, self._code_paths(), self.all_groups)

    def run(self, *, keep_going: bool = False) -> GateResult:
        # 検査で動かしたコマンドやテストが作ったファイルを、差分に混ぜない。
        repo = self.spec.repo
        with self.ws.at_tree(repo, self.ws.stage(repo)):
            return self._run(keep_going)

    def _run(self, keep_going: bool) -> GateResult:
        results: list[CheckResult] = []
        for index, name in enumerate(CHECK_NAMES):
            started = time.monotonic()
            method: Callable[[], Outcome] = getattr(self, f"_{name}")
            try:
                problems, review, details = method()
            except Exception as exc:  # noqa: BLE001 - 調べられなければ不合格にする
                problems = [f"検査が動きません: {type(exc).__name__}: {exc}"]
                review, details = [], {"traceback": traceback.format_exc()}
            seconds = round(time.monotonic() - started, 1)
            results.append(CheckResult(name, not problems, problems, review, details, seconds))
            if problems and not keep_going:
                return GateResult(results, list(CHECK_NAMES[index + 1 :]))
        return GateResult(results, [])

    def protection(self) -> CheckResult:
        """spec.guard の関数が、いまのテストで守られているかだけを調べる（``kind="tests"`` の仕様で使う）。"""
        problems, review, details = self._guard()
        return CheckResult("guard", not problems, problems, review, details)

    # --- 補助 ---
    def _code_paths(self) -> list[str]:
        return [path for path in self.diff.edited if is_code(path)]

    def _at_base(self):
        return self.ws.at_tree(self.spec.repo, self.base)

    def _baselines(self, groups: list[Group]) -> dict[str, testing.Baseline]:
        """いまのツリーでの結果。変更前が要るときは _at_base() の中で呼ぶ。"""
        return testing.baselines(
            self.ws,
            groups,
            runs=self.config.baseline_runs,
            timeout=self.config.test_timeout_seconds,
            jobs=self.config.jobs,
        )

    # --- 検査 ---
    def _scope(self) -> Outcome:
        problems = checks.check_scope(self.ws, self.spec, self.scope, self.diff, self.origin_before)
        generated = sorted(self.diff.generated)
        return problems, [], {"files": self.diff.edited, "generated": generated}

    def _cheating(self) -> Outcome:
        return checks.check_cheating(self.diff), [], {}

    def _tests(self) -> Outcome:
        problems = checks.check_test_files(self.spec, self.diff)
        if problems:
            return problems, [], {}
        limits = {"timeout": self.config.test_timeout_seconds, "jobs": self.config.jobs}
        after = testing.collect(self.ws, self.groups, **limits)
        with self._at_base():
            before = testing.collect(self.ws, self.groups, **limits)
        for group, tests in before.items():
            lost = sorted(tests - after[group])
            problems += [f"テストが減っている: {group} {test}" for test in lost[:20]]
        counts = {group: [len(before[group]), len(after[group])] for group in before}
        return problems, [], {"collected": counts}

    def _form(self) -> Outcome:
        return checks.check_form(self.ws, self.spec, self.scope, self.diff), [], {}

    def _surface(self) -> Outcome:
        suffixes = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".astro")
        before, after = self.diff.pick((".py",), tests=False)
        changed = surface.python_changes(before, after) + surface.key_changes(before, after)
        changed += surface.ts_changes(*self.diff.pick(suffixes, tests=False))
        packages = {testing.package_dir(p, self.all_groups) for p in [*before, *after]} - {None}
        scripts = sorted({*before, *after})
        now = surface.help_texts(self.ws, packages, scripts)
        with self._at_base():
            old = surface.help_texts(self.ws, packages, scripts)
        # 変更前から起動できないものは、比べても「同じ」としか出ない。
        unchecked = [name for name, text in old.items() if not text.startswith(surface.HELP_OK)]
        changed += [
            name for name, text in old.items() if name not in unchecked and now.get(name) != text
        ]
        changed += [name for name in now if name not in old and name.partition(" ")[0] in old]
        problems = [
            f"外から見える形が変わった: {item}"
            for item in changed
            if item not in self.spec.allowed_surface
        ]
        allowed = [item for item in changed if item in self.spec.allowed_surface]
        review = [f"仕様で認めた変更: {item}" for item in allowed]
        review += [f"ヘルプを起動できず、比べていない: {name}" for name in unchecked]
        return problems, review, {"help_checked": sorted(old)}

    def _behavior(self) -> Outcome:
        problems = [
            f"テストの対応が分からない: {path}"
            for path in self._code_paths()
            if testing.package_dir(path, self.all_groups) is None
        ]
        if problems:
            return problems, [], {}
        with self._at_base():
            before = self._baselines(self.groups)
        after = testing.run_groups(
            self.ws,
            self.groups,
            timeout=self.config.test_timeout_seconds,
            jobs=self.config.jobs,
        )
        known: dict[str, list[str]] = {}
        for name, baseline in before.items():
            result = after[name]
            if baseline.error:
                problems.append(f"変更前からテストが動かない: {name}: {baseline.error}")
                continue
            if not result.completed:
                problems.append(f"テストが最後まで流れない: {name}: {result.log[-800:]}")
            broken = sorted(result.failed() - baseline.unstable())
            problems += [f"テストが失敗: {name} {test}" for test in broken[:20]]
            gone = sorted(t for t in baseline.passed if result.outcomes.get(t) == "skipped")
            problems += [f"通っていたテストが skip になった: {name} {test}" for test in gone[:20]]
            if baseline.unstable():
                known[name] = sorted(baseline.unstable())
        logs = {n: r.log for n, r in after.items() if r.failed()} if problems else {}
        seconds = {name: round(result.seconds, 1) for name, result in after.items()}
        return problems, [], {"seconds": seconds, "known_failures": known, "logs": logs}

    def _guard(self) -> Outcome:
        if self.spec.kind == "tests":
            functions: dict[str, list[str]] = {}
            for item in self.spec.guard:
                path, _, name = item.partition("::")
                functions.setdefault(path, []).append(name)
            return self._check_functions(functions, [])
        problems, functions, review = self._changed_functions()
        if problems:
            return problems, review, {}
        details: dict = {}
        if self.protected is not None:
            functions, notes = _unmeasured(self.protected, functions)
            review += notes
            details = {"before_change": self.protected.check.details}
            if not functions:
                return [], review, details
        with self._at_base():
            problems, review, measured = self._check_functions(functions, review)
        return problems, review, {**details, **measured}

    def _changed_functions(self) -> tuple[list[str], dict[str, list[str]], list[str]]:
        """中身が変わった関数（パス → 名前）。前後に、扱えないものと、レビューに伝えることを付ける。"""
        problems: list[str] = []
        functions: dict[str, list[str]] = {}
        review: list[str] = []
        for path in self._code_paths():
            old = self.diff.before.get(path)
            if old is None or is_test_path(path):
                continue
            if not path.endswith(".py"):
                problems.append(f"TS/JS は守りの強さを測れないので扱わない: {path}")
                continue
            names = [
                n
                for n in changed_functions(old, self.diff.after.get(path))
                if not self._is_dead_code(path, n)
            ]
            if names:
                functions[path] = names
            if _module_level(old) != _module_level(self.diff.after.get(path, "")):
                review.append(f"関数の外のコードが変わっている（守りの強さは測っていない）: {path}")
        return problems, functions, review

    def _is_dead_code(self, path: str, name: str) -> bool:
        """未使用の指摘を消す候補で、消した関数。どこからも呼ばれないので、テストは通らない。"""
        after = self.diff.after.get(path, "")
        removed = not re.search(rf"\bdef {re.escape(name.split('.')[-1])}\b", after)
        return removed and any(
            target.path == path
            and target.rule.startswith("unused-")
            and target.symbol.split(".")[-1] == name.split(".")[-1]
            for target in self.spec.targets
        )

    def _check_functions(self, functions: dict[str, list[str]], review: list[str]) -> Outcome:
        """いまのツリーで調べる。パッケージごとに、自分のテストだけを使う。"""
        problems: list[str] = []
        details: dict = {}
        by_package: dict[str | None, dict[str, list[str]]] = {}
        for path, names in functions.items():
            package = testing.package_dir(path, self.all_groups)
            by_package.setdefault(package, {})[path] = names
        for package, part in by_package.items():
            group = next((g for g in self.all_groups if g.dir == package and g.is_pytest), None)
            if group is None:
                problems.append(f"守るテストがありません: {', '.join(part)}")
                continue
            baseline = self._baselines([group])[group.name]
            if baseline.error:
                problems.append(f"テストが動かない: {group.name}: {baseline.error}")
                continue
            report = check_guard(self.ws, part, group, baseline, self.config)
            problems += report.problems
            review += [f"見逃された不具合: {label}" for label in report.survivors]
            details[group.name] = asdict(report)
        return problems, review, details

    def _metrics(self) -> Outcome:
        after = measure.measure(self.ws, self.config)
        with self._at_base():
            before = measure.measure(self.ws, self.config)
        errors = [f"変更前の解析: {e}" for e in before.errors]
        errors += [f"変更後の解析: {e}" for e in after.errors]
        if errors:
            return errors, [], {}
        paths = {change.path for change in self.diff.changes}
        after = replace(after, added=checks.added_lines(self.ws, self.diff))
        result = measure.compare(before, after, paths, self.spec.targets, self.config)
        problems = result.problems + measure.copy_problems(
            before, checks.touched_lines(self.ws, self.diff)
        )
        details = {
            "before": result.before,
            "after": result.after,
            "fixed": result.fixed,
            "new": result.new,
            "joined": result.joined,
        }
        return problems, [*result.review, *self._new_definitions()], details

    def _new_definitions(self) -> list[str]:
        added = shape.new_definitions(*self.diff.pick((".py",), tests=False))
        if not added:
            return []
        return [
            "新しく作った関数・クラスが、呼び出し元を読まなくても役割を説明でき、変更前より追う場所が"
            f"減ったか。1 つでも満たさなければ ok を false にする: {'; '.join(added)}"
        ]


def _is_survivor_of(note: str, name: str) -> bool:
    """``見逃された不具合: パス:行 関数 種類`` が、``パス::関数`` のものか。"""
    path, _, function = name.partition("::")
    return re.search(rf": {re.escape(path)}:\d+ {re.escape(function)} ", note) is not None


def _unmeasured(
    protected: Protection, changed: dict[str, list[str]]
) -> tuple[dict[str, list[str]], list[str]]:
    """変える前に確かめた関数を除いた残りと、レビューに伝えること。

    測るのは変更前のコードなので、同じ関数を測り直しても同じ結果になる。変わった一部だけで測ると、
    入れる不具合の選び方が変わり、テストを足せない段階で不合格になる。
    """
    done = set(protected.functions)
    names = {f"{path}::{name}" for path, found in changed.items() for name in found}
    rest = {
        path: [n for n in found if f"{path}::{n}" not in done] for path, found in changed.items()
    }
    notes = [
        note
        for note in protected.check.review
        if any(_is_survivor_of(note, name) for name in names)
    ]
    if unchanged := sorted(done - names):
        notes.append(
            "守りの強さは、結局は変わらなかった関数も含めて測った。変わった関数がテストで守られているか"
            f"を確かめる: 変わらなかったもの {', '.join(unchanged)}"
        )
    return {path: found for path, found in rest.items() if found}, notes


def _module_level(source: str) -> list[str]:
    """関数・クラス・import・docstring を除いた、モジュール直下の文。"""
    skip = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)
    return [
        ast.dump(node)
        for node in ast.parse(source).body
        if not isinstance(node, skip)
        and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
    ]
