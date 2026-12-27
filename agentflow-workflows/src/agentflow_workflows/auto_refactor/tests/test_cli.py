from __future__ import annotations

import json
import shutil
from dataclasses import replace

import pytest

from agentflow_workflows.auto_refactor import cli
from agentflow_workflows.auto_refactor.config import PROJECT_DIR, Group, load_gate

from .conftest import OTHER, PACKAGE, commit
from .test_samples import CLASSIFY, GOOD_CLASSIFY


@pytest.fixture
def run(ws, scope, gate_config, monkeypatch):
    monkeypatch.setattr(cli, "load_scope", lambda: scope)
    monkeypatch.setattr(cli, "load_gate", lambda: gate_config)
    return lambda *args: cli.main(["--home", str(ws.home.parent), *map(str, args)])


def test_audit_a_commit(ws, run, edit, tmp_path, capsys):
    """採用した後のコミットを、同じゲートで見直せる。"""
    path = tmp_path / "spec.json"
    core = f"{PACKAGE}/shapes/core.py"
    path.write_text(json.dumps({"kind": "design", "repo": "libs", "files": [core]}))
    edit("shapes/core.py", CLASSIFY, GOOD_CLASSIFY)
    commit(ws.repo_dir("libs"), "refactor")
    good = ws.rev("libs")
    edit("shapes/core.py", "return 0 if item < -limit", "return 1 if item < -limit")
    commit(ws.repo_dir("libs"), "break")
    out = tmp_path / "out.json"
    assert run("gate", ws.id, "--spec", path, "--commit", good, "--out", out) == 0
    assert json.loads(out.read_text())["passed"]
    assert run("gate", ws.id, "--spec", path, "--commit", "HEAD", "--out", out) == 1
    assert json.loads(out.read_text())["stopped_by"] == "behavior"
    assert "判定: 不合格" in capsys.readouterr().out
    assert ws.dirty("libs") == []


def test_other_commands(ws, run, edit, capsys):
    assert run("test", ws.id) == 0
    assert run("test", ws.id, "nope") == 2
    edit("shapes/core.py", "value > 3", "value > 4")
    assert run("list") == 0 and "未コミット 1 件・コミット 0 件" in capsys.readouterr().out
    assert run("reset", ws.id) == 0 and ws.dirty("libs") == []
    # クローンにしか無いコミットがあると、消す前に分かる。
    edit("shapes/core.py", "value > 3", "value > 4")
    commit(ws.repo_dir("libs"), "refactor")
    assert run("list") == 0 and "未コミット 0 件・コミット 1 件" in capsys.readouterr().out
    assert run("remove", "missing") == 2
    assert run("remove", ws.id) == 0 and not ws.home.exists()


def test_refused_focus_can_be_corrected_with_the_same_id(ws, run, tmp_path, monkeypatch, capsys):
    """断った指定はクローンも状態も残さないので、同じ ID でやり直せる。"""
    config = PROJECT_DIR / "config.example.toml"

    def create(args, focus):
        shutil.copytree(ws.home, tmp_path / "clones" / args.id, symlinks=True)
        marker = tmp_path / "clones" / args.id / "workspace.json"
        home = str((tmp_path / "clones" / args.id).resolve())
        marker.write_text(json.dumps({**json.loads(marker.read_text()), "home": home}))

    monkeypatch.setattr(cli, "_create", create)
    monkeypatch.setattr(cli, "Campaign", None)  # ここまで進めば TypeError になる
    args = ["--home", tmp_path / "clones", "--evidence", tmp_path / "e", "run", "x"]
    args += ["--config", config, "--package"]
    for _ in range(2):
        assert run(*args, "libs/nope") == 2
        assert "指定できるもの" in capsys.readouterr().err
        assert not (tmp_path / "clones/x").exists()
    with pytest.raises(TypeError):
        run(*args, f"./{PACKAGE}/")


def test_function_focus_warns_about_plans_of_its_package(ws, scope, monkeypatch):
    monkeypatch.setattr(cli, "load_scope", lambda: scope)
    path = f"{PACKAGE}/shapes/core.py"
    scoped = cli._focused_packages(ws, cli.Focus(function=f"{path}::classify"))
    assert scoped == [PACKAGE]
    assert cli._focused_packages(ws, cli.Focus((OTHER,))) == [OTHER]
    assert cli._focused_packages(ws, cli.Focus()) == []


def test_help_and_real_settings():
    with pytest.raises(SystemExit) as done:
        cli.main(["--help"])
    assert done.value.code == 0
    assert load_gate().jobs >= 1


def test_undeclared_files_are_listed(ws, run, scope, monkeypatch, other_tests, capsys):
    """宣言の外を読むと挙がる。import だけのものも挙がり、宣言すれば挙がらない。"""
    other_tests(
        "def test_read():\n"
        f"    import sys; sys.path.insert(0, {PACKAGE!r})\n"
        "    import shapes.report\n"
        "    Path('README.md').read_text()\n"
        "    Path('.venv/bin/python').read_text()\n"
    )
    group = Group(OTHER, OTHER)
    for reads, code in (((), 1), ((f"{PACKAGE}/", "README.md"), 0)):
        declared = replace(scope, groups=(replace(group, reads=reads),))
        monkeypatch.setattr(cli, "load_scope", lambda declared=declared: declared)
        assert run("test", ws.id, OTHER, "--undeclared") == code
        out = capsys.readouterr().out
        for path in ("README.md", f"{PACKAGE}/shapes/report.py", f"{PACKAGE}/shapes/core.py"):
            assert (f"    {path}\n" in out) is bool(code)
        assert f"{OTHER}/test_other.py\n" not in out and ".venv" not in out
