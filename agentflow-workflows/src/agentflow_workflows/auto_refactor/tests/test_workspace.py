from __future__ import annotations

import json
import sys

import pytest

from agentflow_workflows.auto_refactor import guard, workspace
from agentflow_workflows.auto_refactor.proc import git
from agentflow_workflows.auto_refactor.workspace import WorkspaceError

from .conftest import PACKAGE, write


def test_clone_is_complete_and_cannot_push(ws, origin):
    assert (ws.root / PACKAGE / "shapes/core.py").is_file()
    assert ws.repos() == [".", "libs"]
    for repo in ws.repos():
        directory = ws.repo_dir(repo)
        assert git(directory, "branch", "--show-current").strip() == "auto-refactor/t1"
        assert git(directory, "remote", "get-url", "--push", "origin").strip() == "DISABLED"
        assert ws.commits[repo] == ws.rev(repo)
    assert workspace.open_workspace(ws.home) == ws
    with pytest.raises(WorkspaceError, match="すでに"):
        workspace.create(origin, "t1", base=ws.home.parent, install=False)


def test_failed_creation_leaves_nothing(tmp_path, origin, monkeypatch):
    def fail(root):
        raise RuntimeError("no network")

    monkeypatch.setattr(workspace, "_install", fail)
    with pytest.raises(RuntimeError, match="no network"):
        workspace.create(origin, "x", base=tmp_path)
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("name", ["", "..", "../x", "a/b", ".hidden", "-x"])
def test_bad_ids(name, tmp_path):
    with pytest.raises(WorkspaceError):
        workspace.resolve_home(name, tmp_path)


def test_destructive_operations_need_the_marker(tmp_path, ws):
    precious = tmp_path / "precious"
    write(precious, {"repo/.git/HEAD": "x", "file": "keep"})
    for action in (workspace.remove, workspace.open_workspace):
        with pytest.raises(WorkspaceError, match="目印"):
            action(precious)
    # 別の場所へ写した目印では動かない。
    (precious / "workspace.json").write_text((ws.home / "workspace.json").read_text())
    with pytest.raises(WorkspaceError, match="場所が違います"):
        workspace.remove(precious)
    assert (precious / "file").read_text() == "keep"
    workspace.remove(ws.home)
    assert not ws.home.exists()


def test_reset_restores_every_repository(ws, edit):
    edit("shapes/core.py", "value > 3", "value > 4")
    write(ws.root, {"libs/new.txt": "x", "junk.txt": "x"})
    assert sorted(ws.dirty("libs")) == ["libs/new.txt", f"{PACKAGE}/shapes/core.py"]
    assert ws.dirty(".") == ["junk.txt"]
    ws.reset()
    assert ws.dirty("libs") == ws.dirty(".") == []
    assert ws.python.is_file()  # gitignore されたものは残す


def test_at_tree_swaps_and_restores(ws, edit):
    path = ws.root / PACKAGE / "shapes/core.py"
    edit("shapes/core.py", "value > 3", "value > 4")
    write(ws.root, {f"{PACKAGE}/shapes/added.py": "A = 1\n"})
    (ws.root / PACKAGE / "shapes/report.py").unlink()
    before = ws.tree_key()
    with pytest.raises(ValueError, match="inside"):
        with ws.at_tree("libs", "HEAD"):
            assert "value > 3" in path.read_text()
            assert (ws.root / PACKAGE / "shapes/report.py").is_file()
            assert not (ws.root / PACKAGE / "shapes/added.py").exists()
            raise ValueError("inside")
    assert ws.tree_key() == before
    assert "value > 4" in path.read_text()
    assert not (ws.root / PACKAGE / "shapes/report.py").exists()


def test_recover_after_a_kill(ws, edit):
    edit("shapes/core.py", "value > 3", "value > 4")
    tree = ws.stage("libs")
    (ws.home / "restore.json").write_text(json.dumps({"repo": "libs", "tree": tree}))
    git(ws.repo_dir("libs"), "read-tree", "-u", "--reset", "HEAD")
    workspace.open_workspace(ws.home)
    assert "value > 4" in (ws.root / PACKAGE / "shapes/core.py").read_text()
    assert not (ws.home / "restore.json").exists()


def test_origin_fingerprint_and_not_included(origin):
    clean = workspace.fingerprint(origin)
    assert workspace.not_included(origin) == []
    extra = origin / "libs" / "note.txt"
    try:
        extra.write_text("a")
        first = workspace.fingerprint(origin)
        extra.write_text("b")
        assert clean != first != workspace.fingerprint(origin)
        assert workspace.not_included(origin) == ["libs: 未コミットの変更 1 件"]
    finally:
        extra.unlink()
    assert workspace.fingerprint(origin) == clean


def test_copied_venv_is_independent_of_the_clone(tmp_path):
    """写しの中の ``uv run`` が venv を書き換えても、クローンの venv は変わらない。"""
    clone, copy = tmp_path / "clone", tmp_path / "copy"
    (clone / ".venv" / "bin").mkdir(parents=True)
    copy.mkdir()
    installed = clone / ".venv" / "package.pth"
    installed.write_text("clone", encoding="utf-8")
    (clone / ".venv" / "bin" / "python").symlink_to(sys.executable)
    guard.copy_venv(clone, copy)
    copied = copy / ".venv" / "package.pth"
    assert copied.read_text(encoding="utf-8") == "clone"
    assert (copy / ".venv" / "bin" / "python").is_symlink()
    copied.write_text("copy", encoding="utf-8")
    assert installed.read_text(encoding="utf-8") == "clone"


def test_no_uv_setting_reaches_the_clone(ws, monkeypatch):
    """``UV_NO_SYNC`` があると ``uv version --frozen`` が失敗し、無関係なテストが落ちる。"""
    monkeypatch.setenv("UV_NO_SYNC", "1")
    assert "UV_NO_SYNC" not in ws.env()


def test_fresh_clone_is_the_start_and_is_removed(ws, edit):
    """採用が進んだ後でも開始時の内容で作り、前回の残りがあっても作り直して、終わったら消す。"""
    edit("shapes/core.py", "value > 3", "value > 4")
    head = ws.commit("libs", "x")
    write(ws.home / "fresh", {"t1/half-made": "x"})
    with pytest.raises(RuntimeError, match="stop"), ws.fresh() as clone:
        assert clone.root != ws.root and clone.commits == ws.commits
        assert "value > 3" in clone.read(f"{PACKAGE}/shapes/core.py") and clone.python.is_file()
        raise RuntimeError("stop")
    assert not (ws.home / "fresh").exists() and ws.rev("libs") == head


def test_at_start_returns_even_after_an_error(ws, edit):
    edit("shapes/core.py", "value > 3", "value > 4")
    head = ws.commit("libs", "x")
    with pytest.raises(RuntimeError), ws.at_start():
        assert ws.rev("libs") == ws.commits["libs"]
        raise RuntimeError
    assert ws.rev("libs") == head and "value > 4" in ws.read(f"{PACKAGE}/shapes/core.py")
