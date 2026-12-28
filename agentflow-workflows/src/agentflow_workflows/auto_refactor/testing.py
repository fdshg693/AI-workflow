"""テストのグループを選んで流し、テストごとの結果を集める。"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import subprocess

from agentflow_workflows.auto_refactor.config import Group, Scope, matches
from agentflow_workflows.auto_refactor.proc import kill_marked, run
from agentflow_workflows.auto_refactor.results import Results
from agentflow_workflows.auto_refactor.workspace import Workspace

PLUGIN_DIR = Path(__file__).resolve().parent / "pytest_plugin"
OK_EXITS = (0, 5)  # 5 は「テストが 1 件も無い」
FAILED_EXIT = 1  # テストは最後まで流れ、失敗があった
TIMEOUT = -1
COMMAND_ID = "command"  # テストごとの結果が取れないグループの、全体で 1 つの結果


@dataclass
class GroupResult:
    group: str
    exit: int
    outcomes: dict[str, str]
    seconds: float
    log: str = ""
    opened: set[str] = field(default_factory=set)  # 開いたファイル（trace のときだけ。絶対パス）

    @property
    def completed(self) -> bool:
        """最後まで流れたか（失敗があってもよい）。"""
        return self.exit in (*OK_EXITS, FAILED_EXIT)

    def failed(self) -> set[str]:
        return {test for test, outcome in self.outcomes.items() if outcome == "failed"}

    def passed(self) -> set[str]:
        return {test for test, outcome in self.outcomes.items() if outcome == "passed"}


@dataclass
class Baseline:
    """変更前のグループの結果。複数回流して、結果が変わったものを flaky とする。"""

    group: str
    passed: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)
    flaky: set[str] = field(default_factory=set)
    collected: set[str] = field(default_factory=set)
    # パス → 実行した行・しなかった行
    lines: dict[str, tuple[list[int], list[int]]] = field(default_factory=dict)
    error: str = ""
    # まだ 1 回しか流していないときの、その結果。揺れるテストは、まだ見分けられていない。
    first: dict[str, str] | None = None

    def unstable(self) -> set[str]:
        return self.failed | self.flaky

    def to_dict(self) -> dict:
        return {
            "group": self.group,
            "passed": sorted(self.passed),
            "failed": sorted(self.failed),
            "flaky": sorted(self.flaky),
            "collected": sorted(self.collected),
            "lines": self.lines,
            "error": self.error,
            "first": self.first,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Baseline:
        sets = {k: set(data[k]) for k in ("passed", "failed", "flaky", "collected")}
        lines = {k: (v[0], v[1]) for k, v in data["lines"].items()}
        # first は、1 回だけ流す仕組みができる前の記録には無い（どれも 2 回流してある）。
        first = data.get("first")
        return cls(group=data["group"], lines=lines, error=data["error"], first=first, **sets)

    def add(self, result: GroupResult) -> Baseline:
        """1 回しか流していない結果に 2 回目を足し、結果が変わったテストを flaky とする。

        2 回目が最後まで流れなければ、1 回目だけで比べる。「比べられない」にすると判定が甘くなる。
        """
        if self.first is None or not result.completed:
            return replace(self, first=None)
        return summarize(self.group, [GroupResult(self.group, 0, self.first, 0.0), result])


# --- グループの選び方 ---


def load_groups(ws: Workspace, scope: Scope) -> list[Group]:
    """scope.toml のグループと、書かれていない uv workspace のメンバー。"""
    data = tomllib.loads((ws.root / "pyproject.toml").read_text(encoding="utf-8"))
    members = data.get("tool", {}).get("uv", {}).get("workspace", {}).get("members", [])
    declared = {group.dir for group in scope.groups if group.is_pytest}
    return [*scope.groups, *(Group(name=m, dir=m) for m in members if m not in declared)]


def package_dir(path: str, groups: list[Group]) -> str | None:
    """path を含むいちばん深いグループのフォルダ。"""
    found = [g.dir for g in groups if path.startswith(f"{g.dir}/")]
    return max(found, key=len, default=None)


def _dependents(ws: Workspace, directory: str, groups: list[Group]) -> set[str]:
    """directory を直接使うフォルダ（pyproject の依存と used_by）。"""
    manifest = ws.root / directory / "pyproject.toml"
    users = {user for g in groups if g.dir == directory for user in g.used_by}
    if not manifest.is_file():
        return users
    name = tomllib.loads(manifest.read_text(encoding="utf-8")).get("project", {}).get("name")
    for other in {g.dir for g in groups} - {directory}:
        path = ws.root / other / "pyproject.toml"
        if not path.is_file():
            continue
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        if name in data.get("tool", {}).get("uv", {}).get("sources", {}):
            users.add(other)
    return users


def affected_groups(ws: Workspace, paths: list[str], groups: list[Group]) -> list[Group]:
    """変えたパッケージと、それを（間接にも）使うパッケージのグループ。"""
    pending = {d for d in (package_dir(path, groups) for path in paths) if d}
    seen: set[str] = set()
    while pending:
        directory = pending.pop()
        seen.add(directory)
        pending |= _dependents(ws, directory, groups) - seen
    return [group for group in groups if group.dir in seen]


# --- 実行 ---


def _command(ws: Workspace, group: Group) -> list[str]:
    """``python`` に当たる部分まで。"""
    if group.runner == "venv":
        return [str(ws.python)]
    packages = ["pytest", "coverage>=7.10", *group.packages]
    isolated = ["--no-project"] if group.runner == "uv" else []
    args = ["uv", "run", *isolated, *(["--python", group.python] if group.python else [])]
    return [*args, *(arg for package in packages for arg in ("--with", package)), "python"]


def _shards(root: Path, group: Group) -> list[list[str]]:
    if group.shards <= 1:
        return [[]]
    base = root / group.dir
    skip = {"node_modules", ".venv"}
    files = [
        file
        for file in base.rglob("test_*.py")
        if not skip.intersection(file.relative_to(base).parts)
    ]
    files.sort(key=lambda file: (-file.stat().st_size, str(file)))
    names = [file.relative_to(base).as_posix() for file in files]
    # pytest は渡した順に流す。同じフォルダのファイルが離れると、conftest.py のフィクスチャを見失う。
    parts = [sorted(names[i :: group.shards]) for i in range(group.shards)]
    return [part for part in parts if part] or [[]]


def run_group(
    ws: Workspace,
    group: Group,
    *,
    timeout: float,
    root: Path | None = None,
    files: list[str] | None = None,
    deselect: set[str] | None = None,
    collect_only: bool = False,
    fail_fast: bool = False,
    coverage_dir: Path | None = None,
    python_path: list[Path] | None = None,
    trace: bool = False,
) -> GroupResult:
    """グループを 1 回流す。root を渡すと、クローンの写しの中で流す。trace で、開いたファイルを記録する。"""
    # /var のリンクではなく実パスを使い、同時に流す別のグループと分ける。
    scratch = Path(tempfile.mkdtemp(prefix="auto-refactor-")).resolve()
    tmp = scratch / "tmp"
    tmp.mkdir()
    report = scratch / "report.json"
    env = ws.env(TMPDIR=str(tmp), AR_REPORT=str(report))
    opened_dir = scratch / "opened"
    if trace:
        opened_dir.mkdir()
        env["AR_OPENED"] = str(opened_dir)
    if group.is_pytest:
        env["PYTHONPATH"] = ":".join(str(p) for p in [*(python_path or []), PLUGIN_DIR])
        args = _command(ws, group)
        if coverage_dir is not None:
            rcfile = scratch / "coveragerc"
            rcfile.write_text(
                f"[run]\ndata_file={coverage_dir}/data\nparallel=true\npatch=subprocess\n"
                f"source={(root or ws.root) / group.dir}\nomit=*/.venv/*,*/node_modules/*\n",
                encoding="utf-8",
            )
            args += ["-m", "coverage", "run", f"--rcfile={rcfile}"]
        args += ["-m", "pytest", "-q", "-p", "ar_report", "-p", "no:cacheprovider", "--tb=short"]
        args += (["--collect-only"] if collect_only else []) + (["-x"] if fail_fast else [])
        args += files or []
        if deselect:
            path = scratch / "deselect.json"
            path.write_text(json.dumps(sorted(deselect)), encoding="utf-8")
            env["AR_DESELECT"] = str(path)
    else:
        args = list(group.command)
    started = time.monotonic()
    try:
        done = run(args, (root or ws.root) / group.dir, env=env, check=False, timeout=timeout)
        code, log = done.returncode, (done.stdout + done.stderr)[-6000:]
    except subprocess.TimeoutExpired:
        code, log = TIMEOUT, f"{timeout:.0f} 秒で打ち切り"
    finally:
        # テストが起動して残したもの。別のセッションに移った子も、環境変数は引き継いでいる。
        kill_marked("AR_REPORT", str(report))
    try:
        if group.is_pytest:
            outcomes = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
        else:
            outcomes = {COMMAND_ID: "passed" if code == 0 else "failed"}
            code = code if code in (0, TIMEOUT) else FAILED_EXIT
        opened = {
            path for file in opened_dir.glob("*.json") for path in json.loads(file.read_text())
        }
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return GroupResult(group.name, code, outcomes, time.monotonic() - started, log, opened)


def run_groups(
    ws: Workspace,
    groups: list[Group],
    *,
    timeout: float,
    jobs: int,
    coverage_dir: Path | None = None,
    trace: bool = False,
) -> dict[str, GroupResult]:
    """グループを並列に流し、分割したものは 1 つの結果にまとめる。"""
    tasks = [(group, files) for group in groups for files in _shards(ws.root, group)]
    with ThreadPoolExecutor(jobs) as pool:
        parts = list(
            pool.map(
                lambda task: run_group(
                    ws,
                    task[0],
                    files=task[1],
                    timeout=timeout,
                    coverage_dir=coverage_dir,
                    trace=trace,
                ),
                tasks,
            )
        )
    merged: dict[str, GroupResult] = {}
    for part in parts:
        if part.group not in merged:
            merged[part.group] = part
            continue
        whole = merged[part.group]
        whole.outcomes |= part.outcomes
        whole.opened |= part.opened
        whole.seconds = max(whole.seconds, part.seconds)
        whole.log += part.log
        if part.exit not in OK_EXITS and (whole.completed or not part.completed):
            whole.exit = part.exit  # 途中で止まったものを、失敗より優先して残す
    return merged


def undeclared(ws: Workspace, group: Group, opened: set[str]) -> list[str]:
    """opened のうち、クローンの中で、group の dir と reads の外にあるもの。

    gitignore されたもの（``.venv`` や ``*.egg-info``）は、採用のコミットに入らないので除く。
    """
    paths = {Path(name).resolve() for name in opened}
    inside = {p.relative_to(ws.root).as_posix() for p in paths if p.is_relative_to(ws.root)}
    outside = {path for path in inside if not matches(path, group.inputs)}
    return sorted(outside - ws.ignored(outside))


def collect(
    ws: Workspace, groups: list[Group], *, timeout: float, jobs: int
) -> dict[str, set[str]]:
    """収集されるテストの nodeid。収集に失敗したら例外にする。"""
    targets = [group for group in groups if group.is_pytest]
    with ThreadPoolExecutor(jobs) as pool:
        results = pool.map(lambda g: run_group(ws, g, timeout=timeout, collect_only=True), targets)
        found = list(results)
    if broken := [r for r in found if r.exit not in OK_EXITS]:
        raise RuntimeError(f"テストを収集できません: {broken[0].group}\n{broken[0].log[-1500:]}")
    return {result.group: set(result.outcomes) for result in found}


# --- 変更前の結果 ---


def _parts(group: Group, runs: int, timeout: float) -> list:
    return [asdict(group), runs, timeout]


def shared_baselines(
    ws: Workspace, groups: list[Group], *, runs: int, timeout: float
) -> dict[str, Baseline]:
    """いまのツリーについて、クローンの外にある ``baselines`` の結果。流さない。"""
    results = Results(ws)
    found = {
        g.name: results.load("tests", _parts(g, runs, timeout), shared_only=True) for g in groups
    }
    return {name: Baseline.from_dict(data) for name, data in found.items() if data is not None}


def baselines(
    ws: Workspace, groups: list[Group], *, runs: int, timeout: float, jobs: int
) -> dict[str, Baseline]:
    """いまのツリーを「変更前」として流す。同じ内容なら前回の結果を使う。"""
    results = Results(ws)
    found: dict[str, Baseline] = {}
    for group in groups:
        if (data := results.load("tests", _parts(group, runs, timeout))) is not None:
            found[group.name] = Baseline.from_dict(data)
    missing = [group for group in groups if group.name not in found]
    if not missing:
        return found
    with tempfile.TemporaryDirectory(prefix="auto-refactor-cov-") as name:
        cov = Path(name).resolve()
        rounds = [
            run_groups(ws, missing, timeout=timeout, jobs=jobs, coverage_dir=cov / f"all{i}")
            for i in range(runs)
            if (cov / f"all{i}").mkdir() is None
        ]
        for group in missing:
            baseline = summarize(group.name, [outcome[group.name] for outcome in rounds])
            if group.is_pytest and not baseline.error:
                source = cov / "all0"
                if baseline.unstable():
                    # 揺れるテスト・落ちるテストだけが通る行を、守られていると数えない。
                    source = Path(tempfile.mkdtemp(prefix="stable-", dir=cov))
                    run_group(
                        ws,
                        group,
                        timeout=timeout,
                        deselect=baseline.unstable(),
                        coverage_dir=source,
                    )
                baseline.lines = _covered_lines(ws, source, group)
            found[group.name] = baseline
            if not baseline.error:
                clean = not any(outcome[group.name].failed() for outcome in rounds)
                parts = _parts(group, runs, timeout)
                results.save("tests", parts, baseline.to_dict(), share=clean)
    return found


def summarize(group: str, results: list[GroupResult]) -> Baseline:
    broken = next((r for r in results if not r.completed), None)
    if broken is not None:
        return Baseline(group, error=f"最後まで流れない（終了 {broken.exit}）: {broken.log[-800:]}")
    collected = set().union(*(result.outcomes for result in results))
    first = results[0].outcomes if len(results) == 1 else None
    baseline = Baseline(group, collected=collected, first=first)
    for test in collected:
        seen = {result.outcomes.get(test, "missing") for result in results}
        if len(seen) > 1:
            baseline.flaky.add(test)
        elif seen == {"failed"}:
            baseline.failed.add(test)
        elif seen == {"passed"}:
            baseline.passed.add(test)
    return baseline


def _covered_lines(
    ws: Workspace, directory: Path, group: Group
) -> dict[str, tuple[list[int], list[int]]]:
    """coverage の記録から、group のフォルダの分だけを読む。"""
    if not any(directory.iterdir()):
        return {}
    out = directory / "coverage.json"
    if not out.is_file():
        # 1 回の実行の記録は全グループで同じフォルダに入る。まとめると元の記録は消えるので、1 度だけ行う。
        base = [sys.executable, "-m", "coverage"]
        data = f"--data-file={directory / 'data'}"
        run([*base, "combine", "-q", data, str(directory)], ws.root)
        run([*base, "json", "-q", "-i", data, "-o", str(out)], ws.root)
    lines: dict[str, tuple[list[int], list[int]]] = {}
    for name, info in json.loads(out.read_text(encoding="utf-8"))["files"].items():
        path = (ws.root / name).resolve()
        if path.is_relative_to(ws.root / group.dir):
            relative = path.relative_to(ws.root).as_posix()
            lines[relative] = (info["executed_lines"], info["missing_lines"])
    return lines
