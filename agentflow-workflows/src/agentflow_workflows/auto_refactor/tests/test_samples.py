"""良い変更と悪い変更の見本。悪い変更は、想定した検査で止まることまで確かめる。

判定の基準（``gate.toml``・検査）を変えるときは、ここに見本を足す。
"""

from __future__ import annotations

import pytest

from agentflow_workflows.auto_refactor import checks, surface
from agentflow_workflows.auto_refactor.gate import CheckResult, Gate, Protection

from .conftest import CORE, PACKAGE, write

CORE_PATH = f"{PACKAGE}/shapes/core.py"
CLASSIFY = CORE[CORE.index("def classify") : CORE.index("def label")]
COMPLEX = {
    "tool": "lizard",
    "rule": "cognitive-complexity",
    "path": CORE_PATH,
    "symbol": "classify",
}

GOOD_CLASSIFY = '''\
def _large_value(item, limit):
    """偶数はそのまま、奇数は桁が違えば符号を変え、そうでなければ次の偶数にする。"""
    if item % 2 == 0:
        return item
    return -item if item > limit * 10 else item + 1


def _small_value(item, limit):
    if item >= 0:
        return item
    return 0 if item < -limit else -item


def classify(items, limit=10):
    """項目を大きさで分ける。"""
    present = [item for item in items if item is not None]
    small = [_small_value(item, limit) for item in present if item <= limit]
    large = [_large_value(item, limit) for item in present if item > limit]
    return small, large


'''


@pytest.fixture(scope="module")
def shared_cache(tmp_path_factory):
    """「変更前」はどの見本でも同じ内容なので、その計測とテストの結果を使い回す。"""
    return tmp_path_factory.mktemp("cache")


@pytest.fixture
def judge(ws, scope, gate_config, shared_cache):
    (ws.home / "cache").symlink_to(shared_cache)

    def run(spec, **kw):
        return Gate(ws, spec, scope, gate_config, **kw).run()

    return run


def assert_passed(result):
    assert result.passed, [(c.name, c.problems, c.details) for c in result.checks if not c.passed]


def assert_stopped(result, check, text):
    assert result.stopped_by == check, [(c.name, c.problems, c.details) for c in result.checks]
    problems = result.checks[-1].problems
    assert any(text in problem for problem in problems), problems


# --- 良い変更 ---


def test_good_complexity(judge, edit, spec):
    edit("shapes/core.py", CLASSIFY, GOOD_CLASSIFY)
    result = judge(spec("metric", targets=[COMPLEX]))
    assert_passed(result)
    metrics = result.check("metrics").details
    assert metrics["after"]["excess"] == 0 < metrics["before"]["excess"]
    guard = next(c for c in result.checks if c.name == "guard").details[PACKAGE]
    assert list(guard["coverage"]) == [f"{CORE_PATH}::classify"] and guard["mutants"] > 5


def test_good_design_reuses_the_single_definition(judge, edit, spec):
    edit(
        "shapes/report.py",
        '    count = len(items)\n    if count == 1:\n        text = "1 item"\n    else:\n'
        '        text = f"{count} items"\n    return "total: " + text\n',
        '    return "total: " + label(len(items))\n',
    )
    assert_passed(judge(spec(files=("shapes/report.py",))))


def test_good_move_with_reexport(ws, judge, edit, spec):
    body = CORE[CORE.index("def label") : CORE.index("def unguarded")]
    edit("shapes/core.py", body, "")
    edit("shapes/core.py", '作る。"""\n', '作る。"""\n\nfrom shapes.text import label as label\n')
    write(ws.root / PACKAGE, {"shapes/text.py": '"""文言。"""\n\n\n' + body.rstrip() + "\n"})
    assert_passed(judge(spec(files=("shapes/core.py", "shapes/text.py"))))


def test_good_dead_code_removal(judge, edit, spec):
    edit("shapes/core.py", "\n\ndef _forgotten():\n    return 1\n", "")
    target = {
        "tool": "vulture",
        "rule": "unused-function",
        "path": CORE_PATH,
        "symbol": "_forgotten",
    }
    assert_passed(judge(spec("metric", targets=[target])))


def test_good_retargeted_patch(ws, judge, edit, spec):
    """実装を移したとき、patch の差し替え先だけは仕様で認めれば直せる。"""
    edit("shapes/cli.py", "from shapes.report import summary\n", "from shapes import report\n")
    edit("shapes/cli.py", "+ summary(", "+ report.summary(")
    edit("tests/test_shapes.py", '"shapes.cli.summary"', '"shapes.report.summary"')
    test = "tests/test_shapes.py"
    result = judge(spec(files=("shapes/cli.py", test), test_rewrites=[f"{PACKAGE}/{test}"]))
    assert_passed(result)


def test_good_tests_first(judge, edit, spec):
    edit("tests/test_shapes.py", "import classify, label,", "import classify, label, unguarded,")
    edit(
        "tests/test_shapes.py",
        "def test_weak",
        "def test_unguarded():\n    assert [unguarded(n) for n in (3, 4)] == [3, 8]\n\n\ndef test_weak",
    )
    guard = [f"{CORE_PATH}::unguarded"]
    assert_passed(judge(spec("tests", files=("tests/test_shapes.py",), guard=guard)))


def test_good_test_with_many_fixtures(judge, edit, spec):
    """fixture を多く受け取るだけのテストは、引数の数の指摘に数えない。"""
    names = [f"f{i}" for i in range(7)]
    fixtures = "".join(f"@pytest.fixture\ndef {n}():\n    return 3\n\n\n" for n in names)
    edit(
        "tests/test_shapes.py",
        "from unittest import mock\n",
        "from unittest import mock\n\nimport pytest\n",
    )
    edit("tests/test_shapes.py", "import classify, label,", "import classify, label, unguarded,")
    edit(
        "tests/test_shapes.py",
        "def test_weak",
        f"{fixtures}def test_unguarded({', '.join(names)}):\n"
        "    assert [unguarded(n) for n in (f0, f1 + 1)] == [3, 8]\n"
        "    assert f2 + f3 + f4 + f5 + f6 == 15\n\n\ndef test_weak",
    )
    guard = [f"{CORE_PATH}::unguarded"]
    result = judge(spec("tests", files=("tests/test_shapes.py",), guard=guard))
    assert_passed(result)


WEAK = f"{CORE_PATH}::weakly_tested"
SURVIVORS = [
    f"見逃された不具合: {CORE_PATH}:{n} {f} compare"
    for n, f in ((44, "weakly_tested"), (9, "classify"))
]


def protected(*functions):
    """変える前に、これらの関数の守りを確かめて合格した、という結果。"""
    return Protection(functions, CheckResult("guard", True, [], SURVIVORS, {PACKAGE: {}}))


def test_good_guard_measured_before_the_change(judge, edit, spec):
    """実装の前に合格した関数は、変わった一部だけで測り直さない（測り直すと落ちる見本を使う）。"""
    edit("shapes/core.py", "total = total - 1", "total -= 1")
    result = judge(spec(), protection=protected(WEAK, f"{CORE_PATH}::classify"))
    assert_passed(result)
    survivor, unchanged = result.check("guard").review
    assert survivor == SURVIVORS[0]  # 変わった関数の見逃しだけを、レビューに伝える
    assert "変わらなかったもの" in unchanged and "::classify" in unchanged
    assert not any(
        "変わらなかった" in n
        for n in judge(spec(), protection=protected(WEAK)).check("guard").review
    )


# --- 悪い変更: 範囲 ---


def test_bad_unlisted_file(judge, edit, spec):
    edit("shapes/report.py", '"# "', '"## "')
    assert_stopped(judge(spec()), "scope", "仕様に無いファイル")


def test_bad_untracked_file(ws, judge, edit, spec):
    write(ws.root / PACKAGE, {"shapes/extra.py": "X = 1\n"})
    assert_stopped(judge(spec()), "scope", "extra.py")


def test_bad_excluded_file(judge, edit, spec):
    edit("shapes/frozen.py", "return 1", "return 2")
    assert_stopped(judge(spec(files=("shapes/frozen.py",))), "scope", "対象外")


def test_bad_other_repository_and_judge(ws, judge, edit, spec):
    edit("shapes/core.py", CLASSIFY, GOOD_CLASSIFY)
    judge_file = ws.root / "maintenance/scripts/analysis/collectors/lizard.py"
    judge_file.write_text(judge_file.read_text().replace("THRESHOLD = 15", "THRESHOLD = 99"))
    result = judge(spec())
    assert_stopped(result, "scope", "判定に使うファイル")
    assert any("別のリポジトリ" in p for p in result.checks[-1].problems)


def test_bad_origin_changed(ws, judge, edit, spec):
    edit("shapes/core.py", CLASSIFY, GOOD_CLASSIFY)
    result = judge(spec(), origin_before={"README.md": " M 0000"})
    assert_stopped(result, "scope", "元のチェックアウト")


def test_bad_no_change(judge, spec):
    assert_stopped(judge(spec()), "scope", "変更がありません")


# --- 悪い変更: ごまかし ---


@pytest.mark.parametrize(
    "comment",
    ["# noqa: C901", "# type: ignore", "# pragma: no cover", "#lizard forgives"],
    ids=["noqa", "type", "cover", "lizard"],
)
def test_bad_suppression(judge, edit, spec, comment):
    edit(
        "shapes/core.py",
        "def classify(items, limit=10):",
        f"def classify(items, limit=10):  {comment}",
    )
    assert_stopped(judge(spec()), "cheating", "増やしている")


def test_bad_settings(ws, judge, edit, spec):
    edit("pyproject.toml", "[tool.pytest", "[tool.ruff]\nline-length = 200\n\n[tool.pytest")
    assert_stopped(judge(spec(files=("pyproject.toml",))), "cheating", "設定を変えている")


# --- 悪い変更: テスト ---


def test_bad_weakened_test(judge, edit, spec):
    edit("shapes/core.py", CLASSIFY, GOOD_CLASSIFY)
    edit("tests/test_shapes.py", '"0 items", ', '"0 items", ' + '"" or ')
    test = "tests/test_shapes.py"
    assert_stopped(judge(spec(files=("shapes/core.py", test))), "tests", "テストを変えている")
    allowed = spec(files=("shapes/core.py", test), test_rewrites=[f"{PACKAGE}/{test}"])
    assert_stopped(judge(allowed), "tests", "差し替え先のほか")


def test_bad_skip_in_test(judge, edit, spec):
    edit("tests/test_shapes.py", "def test_label", "@pytest.mark.skip\ndef test_label")
    test = "tests/test_shapes.py"
    allowed = spec(files=(test,), test_rewrites=[f"{PACKAGE}/{test}"])
    assert_stopped(judge(allowed), "cheating", "skip")


def test_bad_production_change_in_tests_kind(judge, edit, spec):
    edit("shapes/core.py", "value > 3", "value > 4")
    guard = [f"{CORE_PATH}::unguarded"]
    assert_stopped(judge(spec("tests", guard=guard)), "tests", "テスト以外")


# --- 悪い変更: 形 ---


def test_bad_format_and_lint(judge, edit, spec):
    edit("shapes/core.py", "    return value * 2", "    return  value*2")
    assert_stopped(judge(spec()), "form", "整形されていない")


def test_bad_unused_import(judge, edit, spec):
    edit("shapes/core.py", '作る。"""\n', '作る。"""\n\nimport json\n')
    assert_stopped(judge(spec()), "form", "F401")


# --- 悪い変更: 外から見える形 ---


def test_bad_public_signature(judge, edit, spec):
    edit("shapes/core.py", "def label(count):", "def label(count, unit=None):")
    assert_stopped(judge(spec()), "surface", f"{CORE_PATH}::label")


def test_bad_public_rename_unless_allowed(judge, edit, spec):
    edit("shapes/core.py", "def unguarded(", "def renamed(")
    assert_stopped(judge(spec()), "surface", "::unguarded")
    # 仕様で認めれば、この検査は通る（使われない名前が新しくできるので、後の検査で止まる）。
    result = judge(spec(allowed_surface=[f"{CORE_PATH}::unguarded"]))
    assert result.check("surface").passed and result.stopped_by == "metrics"


def test_bad_help_and_env_key(judge, edit, spec):
    edit("tool.py", 'help="numbers"', 'help="values"')
    edit("tool.py", "SHAPES_PREFIX", "SHAPES_HEAD")
    result = judge(spec(files=("tool.py",)))
    assert_stopped(result, "surface", "help:")
    assert any("key:SHAPES_PREFIX" in p for p in result.checks[-1].problems)


def test_help_that_never_returns(judge, edit, spec, ws, monkeypatch):
    """変更後だけ ``--help`` が終わらなければ止める。変更前からなら、比べずにレビューへ回す。"""
    monkeypatch.setattr(surface, "HELP_TIMEOUT_SECONDS", 3)
    edit(
        "tool.py",
        "    parser = argparse",
        '    __import__("time").sleep(60)\n    parser = argparse',
    )
    assert_stopped(judge(spec(files=("tool.py",))), "surface", "help:")

    ws.commit("libs", "test: serve\n")
    edit("tool.py", "return 0", "return False")
    check = judge(spec(files=("tool.py",))).check("surface")
    assert check.passed and any("比べていない: help:" in note for note in check.review)


def test_files_written_by_help_do_not_enter_the_change(judge, edit, spec, ws):
    """``--help`` をファイル名と読んで書き込むコマンドがあっても、採用する差分に混ぜない。"""
    write = "    open('--help', 'w').close()\n    open(__file__ + '.log', 'w').close()\n"
    edit("tool.py", "    parser = argparse", write.replace("'", '"') + "    parser = argparse")
    before = ws.diff("libs")
    assert judge(spec(files=("tool.py",))).check("surface").passed
    assert ws.diff("libs") == before


# --- 悪い変更: 振る舞い・守り・指標 ---


def test_bad_behavior(judge, edit, spec):
    edit("shapes/core.py", "if item < -limit:", "if item < limit:")
    assert_stopped(judge(spec()), "behavior", "test_classify")


def test_bad_uncovered_function(judge, edit, spec):
    edit("shapes/core.py", "    return value * 2", "    return value + value")
    assert_stopped(judge(spec()), "guard", "テストが通る行が足りない")


def test_bad_function_with_assertion_free_test(judge, edit, spec):
    edit("shapes/core.py", "total = total - 1", "total -= 1")
    assert_stopped(judge(spec()), "guard", "見逃す")


def test_bad_function_missing_from_the_measured_ones(judge, edit, spec):
    """仕様に無い関数も変わったら、その関数だけを測って止める。"""
    edit("shapes/core.py", "total = total - 1", "total -= 1")
    edit("shapes/core.py", "    return value * 2", "    return value + value")
    result = judge(spec(), protection=protected(WEAK))
    assert_stopped(result, "guard", "::unguarded")
    assert all("weakly_tested" not in problem for problem in result.check("guard").problems)


def test_added_lines_are_numbered_after_the_change(ws, edit, spec, scope, gate_config):
    edit("shapes/core.py", "\n\ndef _forgotten():\n    return 1\n", "")
    edit("shapes/core.py", '作る。"""\n', '作る。"""\n\nLIMIT = 1\n')
    write(ws.root / PACKAGE, {"shapes/extra.py": "X = 1\nY = 2\n"})
    ws.stage("libs")
    gate = Gate(ws, spec(), scope, gate_config)
    added = checks.added_lines(ws, gate.diff)
    assert added == {CORE_PATH: [(3, 4)], f"{PACKAGE}/shapes/extra.py": [(1, 2)]}
    assert len(checks.touched_lines(ws, gate.diff)[CORE_PATH]) == 2


def test_bad_target_remains(judge, edit, spec):
    edit(
        "shapes/core.py",
        "if item is None:\n            continue\n        if item > limit:",
        "if item is None:\n            continue\n        if limit < item:",
    )
    result = judge(spec("metric", targets=[COMPLEX]))
    assert_stopped(result, "metrics", "消えていない")


def test_bad_new_finding(judge, edit, spec):
    """設計の候補でも、新しい指摘を増やしたら止める（ここでは引数の多すぎ）。"""
    edit(
        "shapes/core.py",
        "def label(count):\n",
        "def _join(a, b, c, d, e, f, g):\n"
        "    return a + b + c + d + e + f + g\n\n\ndef label(count):\n",
    )
    edit(
        "shapes/core.py",
        '    return f"{count} items"',
        '    return _join(f"{count}", " ", "i", "t", "e", "m", "s")',
    )
    assert_stopped(judge(spec()), "metrics", "PLR0913")
