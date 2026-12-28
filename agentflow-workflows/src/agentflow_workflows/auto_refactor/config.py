"""``scope.toml``（対象とテストの起動方法）と ``gate.toml``（判定の基準）の読み込み。

知らないキー・型違いは起動時に止める。判定の基準が黙って既定値になるのを防ぐため。
"""

from __future__ import annotations

import dataclasses
import re
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

# scope.toml・gate.toml・config.toml・prompts/・trials/ を置くフォルダ（このファイルと同じ）。
PROJECT_DIR = Path(__file__).resolve().parent
CODE_SUFFIXES = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".astro"})


class ConfigError(ValueError):
    """設定ファイルの誤り。"""


@dataclass(frozen=True)
class Exclusion:
    """自動リファクタの対象外。plan があれば、そのプランが終わるまでの一時的なもの。"""

    paths: tuple[str, ...]
    reason: str
    plan: str = ""


@dataclass(frozen=True)
class Group:
    """1 つのフォルダのテストの流し方。

    - runner: ``venv`` はクローンの venv、``uv`` は ``uv run --no-project``、``uv-project`` は
      そのフォルダの pyproject.toml の環境、``command`` は command をそのまま
    - packages: ``uv`` と ``uv-project`` のときに ``--with`` で足すもの
    - shards: テストのファイルを分けて並列に流す数
    - used_by: このフォルダを使う別のグループの dir（pyproject の依存から分かるものは書かない）
    - reads: dir の外で、テストが読むもの。書くと、dir と reads が開始時のままの間は流さない。
      自動リファクタが変えられない場所だけで閉じるグループにだけ書ける（``load_scope`` が確かめる）
    """

    name: str
    dir: str
    runner: str = "venv"
    command: tuple[str, ...] = ()
    packages: tuple[str, ...] = ()
    python: str = ""
    shards: int = 1
    used_by: tuple[str, ...] = ()
    reads: tuple[str, ...] = ()

    @property
    def inputs(self) -> tuple[str, ...]:
        """結果を決める場所。reads を書いたグループでだけ意味がある。"""
        return (f"{self.dir}/", *self.reads)

    @property
    def is_pytest(self) -> bool:
        return self.runner != "command"


@dataclass(frozen=True)
class Generator:
    """when に当たるファイルを変えたら command が outputs を作り直す。"""

    when: tuple[str, ...]
    outputs: tuple[str, ...]
    command: tuple[str, ...]


@dataclass(frozen=True)
class Command:
    """節目で流す検査。開始時に通っていたのに落ちたら、採用したもののどれかを外す。"""

    name: str
    command: tuple[str, ...]
    dir: str = "."


@dataclass(frozen=True)
class Scope:
    judge_paths: tuple[str, ...]
    exclusions: tuple[Exclusion, ...]
    generators: tuple[Generator, ...]
    groups: tuple[Group, ...]
    checkpoints: tuple[Command, ...] = ()

    def excluded(self, path: str) -> Exclusion | None:
        return next((e for e in self.exclusions if matches(path, e.paths)), None)

    def frozen(self, path: str) -> bool:
        """自動リファクタが変えられない場所か。`/` で終わる path は、その下すべてが変えられないとき。"""
        patterns = [*self.judge_paths, *(p for e in self.exclusions for p in e.paths)]
        if path.endswith("/"):
            # `*` を含むものがフォルダの下すべてに当たるかは決められないので、数えない。
            return any(p.endswith("/") and path.startswith(p) for p in patterns)
        return matches(path, tuple(patterns))


@dataclass(frozen=True)
class GateConfig:
    """``gate.toml``。各値の意味と決め方はファイルのコメントに書く。"""

    collectors: tuple[str, ...]
    cognitive_threshold: int
    large_file_lines: int
    max_arguments: int
    max_branches: int
    max_statements: int
    max_returns: int
    max_complexity: int
    ignored_in_tests: tuple[str, ...]
    min_excess_reduction: int
    min_line_coverage: float
    min_kill_ratio: float
    max_mutants: int
    baseline_runs: int
    test_timeout_seconds: int
    jobs: int


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    """fnmatch（``*`` は ``/`` にも当たる）。``/`` で終わる項目はその下すべて。"""
    return any(
        path.startswith(pattern) if pattern.endswith("/") else fnmatchcase(path, pattern)
        for pattern in patterns
    )


_TEST_DIRS = frozenset({"tests", "test", "__tests__", "fixtures"})
_TEST_FILE_RE = re.compile(r"^(test_.*|.*_test|conftest)\.py$|\.(test|spec)\.[a-z]+$")


def is_test_path(path: str) -> bool:
    *folders, name = path.split("/")
    return bool(_TEST_DIRS.intersection(folders) or _TEST_FILE_RE.search(name))


def is_code(path: str) -> bool:
    return Path(path).suffix in CODE_SUFFIXES


def build(cls: type, raw: Any, where: str) -> Any:
    """辞書から dataclass を作る。tuple[str, ...] の項目は文字列の配列だけを受け取る。"""
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: テーブルが必要です")
    fields = {f.name: f for f in dataclasses.fields(cls)}
    if unknown := sorted(set(raw) - set(fields)):
        raise ConfigError(f"{where}: 未知のキー: {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for name, spec in fields.items():
        if name not in raw:
            if spec.default is dataclasses.MISSING and spec.default_factory is dataclasses.MISSING:
                raise ConfigError(f"{where}.{name}: 必要です")
            continue
        values[name] = _convert(raw[name], str(spec.type), f"{where}.{name}")
    return cls(**values)


def _convert(value: Any, kind: str, where: str) -> Any:
    if kind == "tuple[str, ...]":
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            raise ConfigError(f"{where}: 空でない文字列の配列が必要です")
        return tuple(value)
    accepted = {"str": str, "int": int, "float": (int, float)}[kind]
    if isinstance(value, bool) or not isinstance(value, accepted):
        raise ConfigError(f"{where}: {kind} が必要です")
    return value


def _load(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: 読めません: {exc}") from exc


def load_gate(path: Path = PROJECT_DIR / "gate.toml") -> GateConfig:
    config = build(GateConfig, _load(path), path.name)
    for name in ("min_line_coverage", "min_kill_ratio"):
        if not 0 < getattr(config, name) <= 1:
            raise ConfigError(f"{path.name}.{name}: 0 より大きく 1 以下が必要です")
    for name in ("max_mutants", "baseline_runs", "test_timeout_seconds", "jobs"):
        if getattr(config, name) < 1:
            raise ConfigError(f"{path.name}.{name}: 1 以上が必要です")
    return config


def load_scope(path: Path = PROJECT_DIR / "scope.toml") -> Scope:
    data = _load(path)
    known = {"judge_paths", "exclude", "generated", "groups", "checkpoint"}
    if unknown := sorted(set(data) - known):
        raise ConfigError(f"{path.name}: 未知のキー: {', '.join(unknown)}")

    def tables(key: str, cls: type) -> tuple:
        return tuple(
            build(cls, item, f"{path.name}.{key}[{i}]") for i, item in enumerate(data.get(key, []))
        )

    groups = tables("groups", Group)
    for group in groups:
        if group.runner not in ("venv", "uv", "uv-project", "command"):
            raise ConfigError(f"{path.name}: {group.name}: 知らない runner: {group.runner}")
        if (group.runner == "command") != bool(group.command):
            raise ConfigError(f"{path.name}: {group.name}: command は runner = command でだけ書く")
    names = [group.name for group in groups]
    if duplicated := sorted({n for n in names if names.count(n) > 1}):
        raise ConfigError(f"{path.name}: 同じ名前のグループ: {', '.join(duplicated)}")
    scope = Scope(
        judge_paths=_convert(data.get("judge_paths", []), "tuple[str, ...]", "judge_paths"),
        exclusions=tables("exclude", Exclusion),
        generators=tables("generated", Generator),
        groups=groups,
        checkpoints=tables("checkpoint", Command),
    )
    for group in groups:
        if not group.reads:
            continue
        if not group.is_pytest:
            raise ConfigError(f"{path.name}: {group.name}: reads は pytest のグループにだけ書ける")
        if loose := [p for p in group.inputs if set(p) & set("*?[") or not scope.frozen(p)]:
            raise ConfigError(
                f"{path.name}: {group.name}: reads を書けるのは、dir も reads も自動リファクタが"
                f"変えられない場所のときだけ: {', '.join(loose)}"
            )
    return scope


def _mentions(text: str, repo: str, package: str) -> bool:
    """プランの本文に package のパスが出てくるか。サブモジュールのプランは、そのリポジトリからの相対でも書く。"""
    names = {package, package.removeprefix(f"{repo}/")}
    return any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) for name in names)


def _active_plans(folder: Path) -> Iterator[tuple[Path, str]]:
    """終わっていないプラン（フォルダか 1 ファイル）と、その本文。"""
    for path in sorted([*folder.glob("*.md"), *folder.glob("*/00-overview.md")]):
        text = path.read_text(encoding="utf-8")
        found = re.search(r"^status:\s*(\S+)", text, re.MULTILINE)
        if not found or found[1] == "implementing-done":
            continue
        if path.name != "00-overview.md":
            yield path, text
            continue
        # 触る場所は、概要ではなくステップにだけ書いてあることがある。
        steps = sorted(path.parent.glob("*.md"))
        yield path.parent, "\n".join(step.read_text(encoding="utf-8") for step in steps)


def plan_warnings(
    scope: Scope, root: Path, repos: Iterable[str], packages: Iterable[str] = ()
) -> list[str]:
    """対象外の一覧と、各リポジトリの plans/ の status のずれ。止めずに、人に見せる。

    一覧に無い進行中のプランは、packages（直す対象）に触れるものだけ名前を出し、残りは件数だけにする。
    パスの書き方が違えば触れていても見つからないので、残りも黙って消さない。
    """
    packages = tuple(packages)
    listed = {e.plan for e in scope.exclusions if e.plan}
    active = [(repo, *plan) for repo in repos for plan in _active_plans(root / repo / "plans")]
    unlisted = [plan for plan in active if plan[1].stem not in listed]
    touching = [
        path.relative_to(root).as_posix()
        for repo, path, text in unlisted
        if any(_mentions(text, repo, package) for package in packages)
    ]
    others = len(unlisted) - len(touching)
    rest = "対象のパスが出てこない" if packages else "対象外の一覧に無い"
    finished = listed - {path.stem for _, path, _ in active}
    return [
        *(f"対象に触れる進行中のプランが、対象外の一覧に無い: {p}" for p in touching),
        *([f"{rest}進行中のプランが {others} 件ある（一覧は `just plans`）"] if others else []),
        *(f"終わったプランが対象外の一覧に残っている: {n}" for n in sorted(finished)),
    ]


# --- ゲートへの入力（候補の仕様） ---

KINDS = ("metric", "design", "tests")


@dataclass(frozen=True)
class Target:
    """消したい指摘。symbol か line で 1 件に絞る。"""

    tool: str
    rule: str
    path: str
    symbol: str = ""
    line: int = 0


@dataclass(frozen=True)
class Spec:
    """候補 1 件の仕様のうち、機械判定に使う部分。パスはアンブレラからの相対パス。

    - kind: ``metric``（指標の候補）・``design``（設計の候補）・``tests``（先に足すテストだけの変更）
    - files: 変えてよいファイル
    - targets: ``metric`` で消す指摘
    - allowed_surface: 変えてよい外から見える項目（ゲートの理由に出る名前をそのまま書く）
    - test_rewrites: import 先と patch の差し替え先だけを書き換えてよいテスト
    - guard: ``tests`` で守りたい関数。``パス::関数名``（メソッドは ``クラス.メソッド``）
    """

    kind: str
    repo: str
    files: tuple[str, ...]
    targets: tuple[Target, ...] = field(default=())
    allowed_surface: tuple[str, ...] = ()
    test_rewrites: tuple[str, ...] = ()
    guard: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Any) -> Spec:
        if not isinstance(raw, dict):
            raise ConfigError("spec: オブジェクトが必要です")
        targets = tuple(
            build(Target, item, f"spec.targets[{i}]")
            for i, item in enumerate(raw.get("targets", []))
        )
        spec = build(cls, {k: v for k, v in raw.items() if k != "targets"}, "spec")
        spec = dataclasses.replace(spec, targets=targets)
        if spec.kind not in KINDS:
            raise ConfigError(f"spec.kind: {' / '.join(KINDS)} のどれかが必要です")
        if (spec.kind == "metric") != bool(targets):
            raise ConfigError("spec.targets: metric では必要で、ほかでは書きません")
        if (spec.kind == "tests") != bool(spec.guard):
            raise ConfigError("spec.guard: tests では必要で、ほかでは書きません")
        return spec
