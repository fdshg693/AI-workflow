"""小さな「アンブレラ＋サブモジュール 1 つ」を作り、本物の解析・テスト・ruff でゲートを動かす。

クローンの venv の代わりに、いまのテストを動かしている Python を使う。パッケージは editable で
インストールしないので、import はテストの起動フォルダ（``python -m pytest`` の cwd）で解決する。
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agentflow_workflows.auto_refactor import config, workspace

REPO_ROOT = config.PROJECT_DIR.parents[4]


def pytest_collection_modifyitems(items):
    """auto_refactor は Windows を対象にしない（cli.py の _check_platform）。"""
    if sys.platform != "win32":
        return
    skip = pytest.mark.skip(reason="auto_refactor は Windows では動かない")
    for item in items:  # ほかのフォルダのテストも渡ってくる
        if item.path.is_relative_to(Path(__file__).parent):
            item.add_marker(skip)


PACKAGE = "libs/shapes"
OTHER = "libs/other"  # PACKAGE を読むのに、利用者として登録していないグループ

CORE = '''\
"""図形の説明を作る。"""


def classify(items, limit=10):
    """項目を大きさで分ける。"""
    small = []
    large = []
    for item in items:
        if item is None:
            continue
        if item > limit:
            if item % 2 == 0:
                large.append(item)
            else:
                if item > limit * 10:
                    large.append(-item)
                else:
                    large.append(item + 1)
        else:
            if item < 0:
                if item < -limit:
                    small.append(0)
                else:
                    small.append(-item)
            else:
                small.append(item)
    return small, large


def label(count):
    if count == 1:
        return "1 item"
    return f"{count} items"


def unguarded(value):
    if value > 3:
        return value * 2
    return value


def weakly_tested(a, b):
    total = a + b
    if total > 10:
        total = total - 1
    if total == 5:
        total = 6
    return total


def _forgotten():
    return 1
'''

REPORT = '''\
"""件数の表示。"""

from shapes.core import label


def summary(items):
    count = len(items)
    if count == 1:
        text = "1 item"
    else:
        text = f"{count} items"
    return "total: " + text


def heading(items):
    return "# " + label(len(items))
'''

CLI = """\
import argparse
import os

from shapes.report import summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog="shapes")
    parser.add_argument("items", nargs="*", type=int, help="numbers")
    args = parser.parse_args(argv)
    print(os.environ.get("SHAPES_PREFIX", "") + summary(args.items))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""

TESTS = """\
from unittest import mock

from shapes import cli, report
from shapes.core import classify, label, weakly_tested


def test_classify():
    assert classify([None, 1, -3, -30, 12, 13, 201, 10, 0, -10, 11, 101]) == (
        [1, 3, 0, 10, 0, 10],
        [12, 14, -201, 12, -101],
    )
    assert classify([100, 99], 9) == ([], [100, -99])
    assert classify([5], limit=5) == ([5], [])


def test_label():
    assert [label(n) for n in (0, 1, 2)] == ["0 items", "1 item", "2 items"]


def test_report():
    assert report.summary([1]) == "total: 1 item"
    assert report.summary([1, 2]) == "total: 2 items"
    assert report.heading([1]) == "# 1 item"


def test_weak():
    weakly_tested(7, 7)
    weakly_tested(2, 3)


def test_cli(capsys):
    with mock.patch("shapes.cli.summary", return_value="x"):
        assert cli.main(["1"]) == 0
    assert capsys.readouterr().out == "x\\n"
"""


# 中身はテストごとに変えるので、クローンの外のファイルから読む（``other_tests``）。
OTHER_TESTS = """\
import os
from pathlib import Path

if source := os.environ.get("OTHER_TESTS"):
    exec(Path(source).read_text())
"""


def _git(cwd: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {
        f"GIT_{who}_{key}": "t@example.com"
        for who in ("AUTHOR", "COMMITTER")
        for key in ("NAME", "EMAIL")
    }
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def commit(root: Path, message: str = "init") -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


@pytest.fixture(scope="session", autouse=True)
def _git_identity(tmp_path_factory):
    """端末に git の作者名が無くても（CI など）、クローンの中でコミットできるようにする。

    ``proc.clean_env`` が ``GIT_*`` を落とすので、環境変数ではなく設定ファイルで渡す。
    端末の ``~/.gitconfig`` があれば、そちらが優先される。
    """
    home = tmp_path_factory.mktemp("xdg")
    write(home, {"git/config": "[user]\n\tname = test\n\temail = t@example.com\n"})
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_CONFIG_HOME", str(home))
        yield


@pytest.fixture(scope="session")
def origin(tmp_path_factory) -> Path:
    base = tmp_path_factory.mktemp("origin").resolve()
    libs, root = base / "libs-src", base / "umbrella"
    package = {
        "shapes/pyproject.toml": '[project]\nname = "shapes"\nversion = "0.1.0"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        "shapes/shapes/__init__.py": "",
        "shapes/shapes/core.py": CORE,
        "shapes/shapes/report.py": REPORT,
        "shapes/shapes/cli.py": CLI,
        "shapes/tool.py": CLI,
        "shapes/shapes/frozen.py": "def fixed():\n    return 1\n",
        "shapes/tests/test_shapes.py": TESTS,
        "shapes/README.md": "- `core.py`: classify\n",
        "other/test_other.py": OTHER_TESTS,
        ".gitignore": "__pycache__/\n",
    }
    write(libs, package)
    _git(libs, "init", "-q", "-b", "main")
    commit(libs)
    shutil.copytree(
        REPO_ROOT / "maintenance" / "scripts",
        root / "maintenance" / "scripts",
        ignore=shutil.ignore_patterns("__pycache__", "tests"),
    )
    write(
        root,
        {
            "pyproject.toml": f'[tool.uv.workspace]\nmembers = ["{PACKAGE}"]\n\n[tool.ruff]\nline-length = 100\n\n[tool.ruff.lint]\nselect = ["E4", "E7", "E9", "F"]\n',
            ".gitignore": "__pycache__/\n.venv/\ntemp/\n",
            "README.md": "test\n",
        },
    )
    _git(root, "init", "-q", "-b", "main")
    _git(root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(libs), "libs")
    commit(root)
    return root


def fake_venv(root: Path) -> None:
    """クローンの venv の代わり。"""
    bin_dir = root / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    # シンボリックリンクだと、起動側の venv ではなく元の Python になってしまう。
    python = bin_dir / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)


@pytest.fixture
def ws(origin, tmp_path, monkeypatch) -> workspace.Workspace:
    created = workspace.create(origin, "t1", base=tmp_path / "home", install=False)
    fake_venv(created.root)
    monkeypatch.setattr(workspace, "_install", fake_venv)  # 確かめるために作り直すクローン
    return created


@pytest.fixture
def other_tests(tmp_path, monkeypatch):
    """OTHER のテストの中身を決める。クローンの直下で動くように書く。"""
    path = tmp_path / "other_tests.py"
    monkeypatch.setenv("OTHER_TESTS", str(path))

    def put(body: str) -> None:
        path.write_text("os.chdir(Path(__file__).parents[2])\n" + body, encoding="utf-8")

    put("")
    return put


def make_scope() -> config.Scope:
    return config.Scope(
        judge_paths=("maintenance/", "pyproject.toml"),
        exclusions=(config.Exclusion(("*/frozen.py",), "テスト用の対象外"),),
        generators=(),
        groups=(),
    )


@pytest.fixture
def scope() -> config.Scope:
    return make_scope()


def make_gate_config() -> config.GateConfig:
    # knip と jscpd は node_modules が要るので、ここでは外す（jscpd の複製の判定は単体で試す）。
    real = config.load_gate()
    return dataclasses.replace(real, collectors=("lizard", "ruff", "size", "vulture"), jobs=4)


@pytest.fixture
def gate_config() -> config.GateConfig:
    return make_gate_config()


@pytest.fixture
def edit(ws):
    """パッケージのファイルを書き換える。"""

    def apply(name: str, old: str, new: str, count: int = 1) -> None:
        path = ws.root / PACKAGE / name
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == count, f"{name}: {old!r}"
        path.write_text(text.replace(old, new), encoding="utf-8")

    return apply


@pytest.fixture
def spec():
    def make(
        kind: str = "design", files: tuple[str, ...] = ("shapes/core.py",), **extra
    ) -> config.Spec:
        raw = {"kind": kind, "repo": "libs", "files": [f"{PACKAGE}/{f}" for f in files], **extra}
        return config.Spec.from_dict(json.loads(json.dumps(raw)))

    return make
