"""ゲートの部品の単体テスト。"""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from agentflow_workflows.auto_refactor import (
    checkpoint,
    checks,
    config,
    guard,
    measure,
    proc,
    shape,
    surface,
    testing,
)
from agentflow_workflows.auto_refactor.cli import UMBRELLA_ROOT

from .conftest import PACKAGE, write

# --- 設定 ---


def test_shipped_settings_load():
    gate, scope = config.load_gate(), config.load_scope()
    assert "lizard" in gate.collectors and scope.groups
    for path in (
        "workflow/agentflow-workflows/src/agentflow_workflows/auto_refactor/gate.py",
        "workflow/agentflow/src/agentflow/common/run.py",
        "workflow/agentflow-workflows/src/agentflow_workflows/runs.py",
        "agent-compat/hooks/agent-tooling/agent_tooling/hooks/generated/claude/notify.py",
        "skills/plugins/cc-knowledge/skills/x/SKILL.md",
        "workflow/automation/automation/runner/process_windows.py",
    ):
        assert scope.excluded(path), path
    assert scope.excluded("tools/textgraph/textgraph/cli.py") is None


def test_cognitive_threshold_matches_the_analysis():
    source = UMBRELLA_ROOT / "maintenance/scripts/analysis/collectors/lizard.py"
    value = config.load_gate().cognitive_threshold
    assert f"COGNITIVE_THRESHOLD = {value}\n" in source.read_text(encoding="utf-8")


def test_file_size_threshold_matches_the_analysis():
    source = UMBRELLA_ROOT / "maintenance/scripts/analysis/collectors/size.py"
    value = config.load_gate().large_file_lines
    assert f"FILE_LINES_THRESHOLD = {value}\n" in source.read_text(encoding="utf-8")


def test_function_limits_match_the_analysis(tmp_path):
    """ちょうどなら指摘が無く、1 つ超えると出る。"""
    gate = config.load_gate()
    names = ("arguments", "branches", "statements", "returns", "complexity")
    limits = {name: getattr(gate, f"max_{name}") for name in names}
    profile = UMBRELLA_ROOT / "maintenance/scripts/analysis/ruff-analysis.toml"

    def rules(extra: int) -> set[str]:
        size = {name: value + extra for name, value in limits.items()}
        blocks = {
            "arguments": f"def f(*, {', '.join(f'a{i}' for i in range(size['arguments']))}):\n    pass\n",
            "branches": "def f(a):\n" + "    if a:\n        a()\n" * size["branches"],
            "statements": "def f(a):\n" + "    a()\n" * size["statements"],
            "returns": "def f(a):\n" + "    return a\n" * size["returns"],
            "complexity": "def f(a):\n" + "    if a:\n        a()\n" * (size["complexity"] - 1),
        }
        found = set()
        for name, code in blocks.items():
            file = tmp_path / f"{name}.py"
            file.write_text(code, encoding="utf-8")
            command = [sys.executable, "-m", "ruff", "check", "--config", str(profile)]
            command += ["--no-cache", "--output-format", "json", str(file)]
            done = subprocess.run(command, capture_output=True, text=True, check=False)
            found |= {(name, item["code"]) for item in json.loads(done.stdout)}
        return found

    expected = {
        ("arguments", "PLR0913"),
        ("branches", "PLR0912"),
        ("statements", "PLR0915"),
        ("returns", "PLR0911"),
        ("complexity", "C901"),
    }
    assert not expected & rules(0)
    assert expected <= rules(1)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("jobs = ", "job = ", "未知のキー: job"),
        ("min_kill_ratio = 0.75", "", "min_kill_ratio: 必要"),
        ("min_kill_ratio = 0.75", "min_kill_ratio = 0", "0 より大きく"),
        ("max_mutants = 20", 'max_mutants = "20"', "int が必要"),
    ],
    ids=["unknown", "missing", "range", "type"],
)
def test_bad_gate_settings(tmp_path, old, new, message):
    path = tmp_path / "gate.toml"
    text = (config.PROJECT_DIR / "gate.toml").read_text(encoding="utf-8")
    path.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(config.ConfigError, match=message):
        config.load_gate(path)


@pytest.mark.parametrize(
    ("directory", "reads", "loose"),
    [
        ("judge/tests", ["judge/", "root.toml", "own/x/", "own/x/SKILL.md"], ""),
        ("judge/tests", ["tools/a.py"], "tools/a.py"),
        ("judge/tests", ["own/"], "own/"),  # 一部だけが対象外
        ("judge/tests", ["judge/*.py"], r"judge/\*.py"),
        ("tools/a", ["judge/"], "tools/a/"),
    ],
    ids=["frozen", "target", "partly", "pattern", "own-folder"],
)
def test_reads_must_be_out_of_reach(tmp_path, directory, reads, loose):
    """対象になりうるパスを宣言できると、採用した変更が壊したテストを省いてしまう。"""
    path = tmp_path / "scope.toml"
    path.write_text(
        'judge_paths = ["judge/", "root.toml"]\n'
        '[[exclude]]\npaths = ["own/x/", "*/SKILL.md"]\nreason = "r"\n'
        f'[[groups]]\nname = "g"\ndir = "{directory}"\nreads = {json.dumps(reads)}\n'
    )
    if not loose:
        assert config.load_scope(path).groups[0].reads == tuple(reads)
        return
    with pytest.raises(config.ConfigError, match=f"変えられない場所のときだけ: {loose}$"):
        config.load_scope(path)


def test_spec_validation():
    base = {"kind": "design", "repo": "libs", "files": ["a.py"]}
    assert config.Spec.from_dict(base).files == ("a.py",)
    for change in ({"kind": "x"}, {"kind": "metric"}, {"kind": "tests"}, {"extra": 1}):
        with pytest.raises(config.ConfigError):
            config.Spec.from_dict(base | change)


def test_plan_warnings(tmp_path):
    ready = "---\nstatus: ready\n---\n"
    write(
        tmp_path,
        {
            "plans/one/00-overview.md": ready,
            "plans/one/01-step.md": "`libs/shapes/core.py` を直す",
            "plans/one/progress/01-notes.md": "libs/noted",
            "plans/two.md": "---\nstatus: implementing-done\n---\nlibs/shapes",
            "libs/plans/three/00-overview.md": f"{ready}libs/shapes",
            "libs/plans/four.md": f"{ready}shapes/core.py と other-shapes",
            "libs/plans/five.md": f"{ready}my-shapes と shapes-extra と shapeshift",
            "libs/plans/AGENTS.md": "libs/shapes",
        },
    )
    entries = tuple(config.Exclusion(("x",), "r", plan=name) for name in ("two", "three"))
    scope = config.Scope((), entries, (), ())

    def warn(*packages):
        return config.plan_warnings(scope, tmp_path, [".", "libs", "none"], packages)

    # 対象に触れるプランは、どちらの書き方でも名前が出る。ほかは件数だけ。
    first, second, rest, done = warn("libs/shapes")
    assert first.endswith(": plans/one") and second.endswith(": libs/plans/four.md")
    assert "対象のパスが出てこない" in rest and " 1 件" in rest and done.endswith(": two")
    assert " 3 件" in warn("libs/noted")[0]  # 済んだ作業の記録は見ない
    # 対象が決まっていなければ、名前を並べない。
    rest, done = warn()
    assert "対象外の一覧に無い" in rest and " 3 件" in rest and done.endswith(": two")


# --- テストの選び方と実行 ---


def test_affected_groups_follow_dependencies(ws):
    write(
        ws.root,
        {
            "libs/user/pyproject.toml": '[project]\nname = "user"\n[tool.uv.sources]\nshapes = { workspace = true }\n',
            "libs/far/pyproject.toml": '[project]\nname = "far"\n',
        },
    )
    groups = [
        config.Group("shapes", PACKAGE),
        config.Group("user", "libs/user", used_by=("libs/far",)),
        config.Group("far", "libs/far"),
        config.Group("other", "libs/other"),
    ]
    found = testing.affected_groups(ws, [f"{PACKAGE}/shapes/core.py"], groups)
    assert [group.name for group in found] == ["shapes", "user", "far"]
    assert testing.package_dir("README.md", groups) is None


def test_flaky_tests_do_not_guard(ws, gate_config, tmp_path):
    """揺れるテストと落ちるテストだけが通る関数は、守られていると数えない。"""
    counter = tmp_path / "count"
    write(
        ws.root / PACKAGE,
        {
            "tests/test_flaky.py": "from pathlib import Path\n\nfrom shapes.core import unguarded\n\n\n"
            "def test_flaky():\n"
            f"    path = Path({str(counter)!r})\n"
            "    seen = path.exists()\n    path.write_text('x')\n"
            "    assert unguarded(5) == 10 and seen\n\n\n"
            "def test_broken():\n    assert unguarded(1) == 0\n",
        },
    )
    group = config.Group(PACKAGE, PACKAGE)
    [baseline] = testing.baselines(ws, [group], runs=2, timeout=60, jobs=1).values()
    assert baseline.flaky == {"tests/test_flaky.py::test_flaky"}
    assert baseline.failed == {"tests/test_flaky.py::test_broken"}
    functions = {f"{PACKAGE}/shapes/core.py": ["unguarded"]}
    report = guard.check_guard(ws, functions, group, baseline, gate_config)
    assert "通る行が足りない" in report.problems[0]
    # 同じ内容なら流し直さない（流し直せば、今度は揺れない）。
    [again] = testing.baselines(ws, [group], runs=2, timeout=60, jobs=1).values()
    assert again.flaky == baseline.flaky


def test_shards_are_merged(ws):
    write(ws.root / PACKAGE, {"tests/test_more.py": "def test_more():\n    assert False\n"})
    group = config.Group(PACKAGE, PACKAGE, shards=2)
    result = testing.run_groups(ws, [group], timeout=60, jobs=2)[PACKAGE]
    assert result.exit == 1 and result.failed() == {"tests/test_more.py::test_more"}
    assert len(result.passed()) == 5


def test_shards_keep_folders_together(tmp_path):
    """大きさで分けても、渡す順番はパスの順にする。"""
    sizes = {"a/test_1.py": 60, "b/test_2.py": 50, "test_3.py": 40, "a/test_4.py": 30}
    write(tmp_path, {f"pkg/{name}": "#" * size for name, size in sizes.items()})
    group = config.Group("pkg", "pkg", shards=1)
    assert testing._shards(tmp_path, group) == [[]]
    one, two = testing._shards(tmp_path, dataclasses.replace(group, shards=2))
    assert (one, two) == (["a/test_1.py", "test_3.py"], ["a/test_4.py", "b/test_2.py"])


def test_command_group_and_timeout(ws):
    group = config.Group("c", PACKAGE, runner="command", command=("sh", "-c", "exit 3"))
    result = testing.run_group(ws, group, timeout=10)
    assert result.completed and result.failed() == {"command"}
    slow = dataclasses.replace(group, command=("sleep", "5"))
    assert not testing.run_group(ws, slow, timeout=0.2).completed


# --- 残ったプロセスの片付け ---

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


@pytest.fixture
def sleeper():
    """目印を持つ、別のセッションの子を起動する。最後に必ず止める。"""
    children = []

    def start(value: str) -> subprocess.Popen:
        env = proc.clean_env({"AR_REPORT": value})
        children.append(subprocess.Popen(SLEEPER, env=env, start_new_session=True))
        return children[-1]

    yield start
    for child in children:
        child.kill()
        child.wait()


def _gone(pid: int) -> bool:
    """止めた直後は、親が引き取るまで番号が残ることがある。"""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@pytest.mark.parametrize("hang", [False, True])
def test_leaked_processes_are_killed(ws, tmp_path, sleeper, hang):
    """正常に終わっても、時間切れでも、別のセッションに移った子を残さない。"""
    other = sleeper(str(tmp_path / "other" / "report.json"))
    pid_file = tmp_path / "pid"
    script = (
        "import pathlib, subprocess, sys, time\n"
        f"child = subprocess.Popen({SLEEPER!r}, start_new_session=True,"
        " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
        f"time.sleep({60 if hang else 0})\n"
    )
    group = config.Group("c", PACKAGE, runner="command", command=(sys.executable, "-c", script))
    result = testing.run_group(ws, group, timeout=5 if hang else 30)
    pid = int(pid_file.read_text())
    try:
        assert result.completed is not hang
        assert _gone(pid)
        assert other.poll() is None
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_kill_marked_needs_the_whole_value(tmp_path, sleeper):
    value = str(tmp_path / "report.json")
    longer, target = sleeper(f"{value}.bak"), sleeper(value)
    assert proc.kill_marked("AR_REPORT", value) == {target.pid}
    assert target.wait(timeout=5) == -signal.SIGKILL
    assert longer.poll() is None


def test_kill_failure_is_only_a_warning(monkeypatch, capsys):
    def broken(name, value):
        raise OSError("boom")

    monkeypatch.setattr(proc, "_marked", broken)
    assert proc.kill_marked("AR_REPORT", "/x") == set()
    assert "boom" in capsys.readouterr().err


def test_marked_linux_reads_proc(tmp_path):
    for pid, environ in {"11": b"A=1\0AR_REPORT=/x\0", "12": b"AR_REPORT=/x.bak\0"}.items():
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "environ").write_bytes(environ)
    (tmp_path / "13").mkdir()  # 読めないもの
    (tmp_path / "self").mkdir()
    assert proc._marked_linux(tmp_path, b"AR_REPORT=/x") == {11}


# --- 守りの強さ ---


def test_changed_functions_ignore_comments_and_docstrings():
    before = (
        'class A:\n    def m(self):\n        """x"""\n        return 1\n\ndef f():\n    return 2\n'
    )
    same = 'class A:\n    def m(self):\n        """y"""\n        return 1  # c\n\ndef f():\n    return 2\n'
    assert guard.changed_functions(before, same) == []
    assert guard.changed_functions(before, same.replace("return 1", "return 3")) == ["A.m"]
    assert guard.changed_functions(before, None) == ["A.m", "f"]


def test_mutants_are_valid_and_different():
    source = (
        "def f(a, b):\n    if a:\n        raise ValueError\n    for x in b:\n        if x > 1 and a is None:\n"
        "            continue\n        print(x)\n    return a or [True]\n\n\ndef g():\n    return None\n"
    )
    mutants = guard.make_mutants("m.py", source, ["f", "g"], 50)
    plain = ast.unparse(ast.parse(source))
    assert {m.kind for m in mutants} == {
        "negate",
        "delete",
        "compare",
        "and-or",
        "constant",
        "return-none",
    }
    assert all(m.function == "f" for m in mutants)
    assert len({m.source for m in mutants} | {plain}) == len(mutants) + 1
    for mutant in mutants:
        ast.parse(mutant.source)
    assert len(guard.make_mutants("m.py", source, ["f"], 3)) == 3


# --- 外から見える形 ---


def test_python_surface():
    before = {"a.py": "def f(x, y=1): ...\nclass C:\n    size: int = 3\n    def m(self): ...\n"}
    assert surface.python_changes(before, before) == []
    annotated = {"a.py": before["a.py"].replace("x,", "x: int,").replace("def f(", "def f(")}
    assert surface.python_changes(before, annotated) == []
    changed = {"a.py": "def f(x, y=2): ...\nclass C:\n    def m(self, z): ...\n"}
    assert surface.python_changes(before, changed) == ["a.py::f", "a.py::C.size", "a.py::C.m"]
    moved = {"a.py": "from b import f, C\n", "b.py": before["a.py"]}
    assert surface.python_changes(before, moved) == []
    # 同じ名前で import していても、移した先の引数が違えば変化とする。
    moved["b.py"] = moved["b.py"].replace("y=1", "y=2")
    assert surface.python_changes(before, moved) == ["a.py::f"]


def test_config_keys():
    before = {"config.py": "def load(d):\n    return d['limit'], d.get('name')\n"}
    after = {"config.py": "def load(d):\n    return d['max'], d.get('name')\n"}
    assert surface.key_changes(before, after) == ["key:limit", "key:max"]
    moved = {"config.py": "", "read.py": before["config.py"]}
    assert surface.key_changes(before, moved) == []


SUBCOMMANDS = """\
import argparse

parser = argparse.ArgumentParser(prog="x")
parser.add_argument("--mode", choices=["fast", "slow"])
sub = parser.add_subparsers(metavar="<command>")
one = sub.add_parser("one", help="first")
one.add_argument("name")
one.add_subparsers().add_parser("deep", help="nested")
sub.add_parser("two")

if __name__ == "__main__":
    parser.parse_args()
"""


def test_help_reaches_subcommands(ws):
    write(ws.root, {"x.py": SUBCOMMANDS})
    texts = surface.help_texts(ws, set(), ["x.py", "missing.py"])
    # metavar で {one,two} が出ない書き方でも辿る。選択肢や位置引数の名前は数えない。
    assert {"help:x.py", "help:x.py one"} <= set(texts)
    assert not {"help:x.py fast", "help:x.py one name"} & set(texts)


def test_subcommand_candidates_in_a_typer_table():
    table = "╭─ Commands ─╮\n│ timer      Run on a schedule.   │\n│ --help     Show help. │\n"
    assert surface._subcommand_candidates(table) == ["timer"]


# --- テストの書き換え ---


@pytest.mark.parametrize(
    ("before", "after", "allowed"),
    [
        ("from a import f\nf()", "from b import f\nf()", True),
        ("patch('a.b.f')", "patch('a.c.f')", True),
        ("patch('a.b.f')", "patch('a.b.g')", False),
        ("patch('a.f', return_value=1)", "patch('b.f', return_value=2)", False),
        ("mp.setattr(mod, 'f', 1)", "mp.setattr(other, 'f', 1)", True),
        ("mp.setattr(mod, 'f', 1)", "mp.setattr(mod, 'g', 1)", False),
        ("assert f() == 1", "assert f() == 2", False),
        ("x = 'a.b'", "x = 'a.c'", False),
    ],
    ids=["import", "module", "name", "value", "object", "attribute", "assert", "constant"],
)
def test_only_retargeted(before, after, allowed):
    assert checks.only_retargeted(before, after) is allowed


# --- 指標 ---


def _finding(rule="C901", path="a.py", symbol="f", category="complexity", **kw):
    base = {"tool": "ruff", "rule": rule, "path": path, "line": 1, "category": category}
    return base | {"message": f"`{symbol}` is bad (20 > 10)", "symbol": symbol, "value": 20.0} | kw


def _function(cognitive, path="a.py", start=1, end=9, params=1):
    keys = {"name": "f", "nloc": 9, "ccn": 1}
    return keys | {
        "path": path,
        "start": start,
        "end": end,
        "cognitive": cognitive,
        "params": params,
    }


TARGET = (config.Target("ruff", "C901", "a.py", "f"),)


def _compare(before, after, targets=TARGET, paths=("a.py", "b.py")):
    return measure.compare(before, after, set(paths), targets, config.load_gate())


def test_mechanical_split_needs_review():
    """31 を 16 と 15 に分けただけでも超過分は減る。総和が減らないものはレビューへ回す。"""
    before = measure.Measurement([_finding()], [_function(31)])
    after = measure.Measurement([], [_function(16), _function(15, start=20, end=30)])
    result = _compare(before, after)
    assert result.problems == [] and "総和が減っていない" in result.review[0]
    better = measure.Measurement([], [_function(12)])
    assert _compare(before, better).review == []


def test_small_improvement_is_not_enough():
    before = measure.Measurement([_finding()], [_function(31)])
    result = _compare(before, measure.Measurement([], [_function(30)]))
    assert "減りが足りない" in result.problems[0]
    # 超過分が 1 しかない関数は、それをなくせばよい。2 つのツールの指摘を二重に数えない。
    two = [_finding(), _finding(rule="PLR0912")]
    targets = (*TARGET, config.Target("ruff", "PLR0912", "a.py", "f"))
    edge = measure.Measurement(two, [_function(16)])
    assert _compare(edge, measure.Measurement([], [_function(15)]), targets).problems == []


def test_findings_survive_moves_and_line_shifts():
    before = measure.Measurement([_finding()], [])
    moved = measure.Measurement(
        [_finding(path="b.py", line=70, message="`f` is bad (21 > 10)")], []
    )
    assert _compare(before, moved, ()).problems == []
    renamed = measure.Measurement([_finding(symbol="g")], [])
    assert "新しい指摘" in _compare(before, renamed, ()).problems[0]


def test_missing_target_and_growth():
    empty = measure.Measurement([], [_function(16)])
    assert "変更前に無い" in _compare(empty, empty).problems[0]
    worse = measure.Measurement([], [_function(20)])
    assert "超過分の複雑度が増えた" in _compare(empty, worse, ()).problems[0]


def test_intentional_copy_is_not_touched():
    copy = _finding(category="intentional-copy", line=10, value=5.0, symbol=None)
    before = measure.Measurement([copy], [])
    assert measure.copy_problems(before, {"a.py": [(14, 14)]})
    assert not measure.copy_problems(before, {"a.py": [(15, 20), (1, 9)], "b.py": [(12, 12)]})


def _clone(path: str, line: int, other: str, start: int, size: int = 19) -> dict:
    message = f"{size} lines (116 tokens) duplicated with {other}:{start}-{start + size - 1}"
    return _finding(
        tool="jscpd",
        rule="clone",
        category="duplication",
        path=path,
        line=line,
        value=float(size),
        message=message,
        symbol="show",
    )


def test_old_clones_joined_by_a_removal_are_not_new():
    """間の関数を消して、もとからあった重複がつながっただけなら止めない。足した行を含めば止める。"""
    pair = [_clone("a.py", 30, "b.py", 40), _clone("b.py", 40, "a.py", 30)]
    before, after = measure.Measurement(), measure.Measurement(pair, [])
    gate = config.load_gate()

    def judge(added, old=before, now=after):
        return measure.compare(
            old, dataclasses.replace(now, added=added), {"a.py", "b.py"}, (), gate
        )

    joined = judge({"a.py": [(1, 29), (49, 60)], "b.py": [(5, 5)]})
    assert joined.problems == [] and len(joined.joined) == 2
    assert all("つながって" in note for note in joined.review)
    # 足した行が片側に 1 行でもあれば、両方の指摘を新しいものとして止める。
    for added in ({"a.py": [(48, 48)]}, {"b.py": [(40, 40)]}, None):
        assert len(judge(added).problems) == 2, added
    # 名前と相手が同じ古い重複があっても、新しいほうの身代わりにしない。
    old = measure.Measurement(pair, [])
    more = measure.Measurement([*pair, _clone("a.py", 70, "b.py", 80)], [])
    assert len(judge({"a.py": [(70, 88)]}, old, more).problems) == 1


def test_only_clones_can_be_joined():
    after = measure.Measurement([_finding()], [])
    after = dataclasses.replace(after, added={})
    result = measure.compare(measure.Measurement(), after, {"a.py"}, (), config.load_gate())
    assert len(result.problems) == 1 and result.joined == []


def test_checkpoint_allows_the_joined_clones(ws, gate_config, monkeypatch):
    pair = [_clone("a.py", 30, "b.py", 40), _clone("b.py", 40, "a.py", 30)]
    monkeypatch.setattr(measure, "measure", lambda *args: measure.Measurement(pair, []))
    point = checkpoint.Checkpoint(ws, config.Scope((), (), (), ()), gate_config)
    before = checkpoint.Snapshot({}, {"findings": 0, "excess": 0}, [])
    assert point.check(before, {checkpoint.ANALYSIS})
    point.joined = 2
    assert not point.check(before, {checkpoint.ANALYSIS})
    point.joined = 1
    assert "findings が増えた: 0 → 1" in point.check(before, {checkpoint.ANALYSIS}).problems[0]


def test_failed_collector_is_an_error(ws, gate_config):
    broken = ws.root / "maintenance/scripts/analysis/collectors/lizard.py"
    override = "\n\ndef run(*args):\n    raise RuntimeError('broken tool')\n"
    broken.write_text(broken.read_text() + override)
    result = measure.measure(ws, gate_config)
    assert any("lizard" in e and "broken tool" in e for e in result.errors)
    assert not list(ws.cache.glob("metrics-*"))


def test_baselines_of_several_groups_at_once(ws):
    """1 回の実行の coverage の記録は全グループで同じフォルダに入る。2 つ目以降のグループでも読める。"""
    groups = [config.Group(name, PACKAGE) for name in ("a", "b")]
    found = testing.baselines(ws, groups, runs=1, timeout=60, jobs=2)
    core = f"{PACKAGE}/shapes/core.py"
    assert found["a"].lines[core] == found["b"].lines[core] and found["b"].lines[core][0]


def test_import_roots_include_a_deep_source_folder(ws, monkeypatch):
    """``server/src`` に置くパッケージでも、写しのソースを先に読ませる。"""
    source = ws.root / PACKAGE / "server" / "src"
    source.mkdir(parents=True)
    shown = SimpleNamespace(stdout=json.dumps(["", str(source), "/usr/lib/python3"]))
    monkeypatch.setattr(guard, "run", lambda *args, **kwargs: shown)
    roots = guard.import_roots(ws, PACKAGE)
    assert roots == [PACKAGE, f"{PACKAGE}/src", f"{PACKAGE}/server/src"]


# --- 新しく作った関数・クラス ---

WALK = """\
def walk(items):
    out = []
    for item in items:
        if item is None:
            continue
        if item > 10:
            out.append(item * 2)
        else:
            out.append(item)
    return out
"""


def test_new_definitions_tell_a_moved_body_from_a_real_split():
    moved = """\
def walk(items):
    out = []
    step(items, out)
    return out


def step(items, out):
    for item in items:
        if item is None:
            continue
        if item > 10:
            out.append(item * 2)
        else:
            out.append(item)
"""
    (line,) = shape.new_definitions({"a.py": WALK}, {"a.py": moved})
    assert "使う場所: `walk`" in line and "`out` を書き換える" in line
    assert "`walk` の変更前の本文" in line

    split = """\
def walk(items):
    return [scaled(item) for item in items if item is not None]


def scaled(item):
    return item * 2 if item > 10 else item
"""
    assert shape.new_definitions({"a.py": WALK}, {"a.py": split}) == [
        "関数 `scaled`（使う場所: `walk`）"
    ]
    # 別のファイルへ移しただけの関数は、新しく作ったものに数えない。
    assert shape.new_definitions({"a.py": WALK}, {"a.py": "", "b.py": WALK}) == []


def test_new_definitions_show_mutual_calls_and_shared_state():
    after = """\
class Reader:
    def __init__(self, state):
        self.state = state

    def fail(self, text):
        self.state.failure = text


def ping(n):
    return pong(n)


def pong(n):
    return ping(n)
"""
    text = "\n".join(shape.new_definitions({}, {"a.py": after}))
    assert "クラス `Reader`" in text and "`self.state` を書き換える" in text
    assert "`pong` と互いに呼び合う" in text and "`ping` と互いに呼び合う" in text
