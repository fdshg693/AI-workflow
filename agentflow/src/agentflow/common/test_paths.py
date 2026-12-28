"""common/paths.py（設定・.env・ログの場所の解決）のテスト。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agentflow.common import paths
from agentflow.common.env import load_dotenv
from agentflow.common.git_step import check_commit_ready


@pytest.fixture
def env(tmp_path, monkeypatch):
    """作業先（Git の外の tmp）・ユーザー共通（XDG）・使う側のフォルダを tmp に分ける。"""
    project = tmp_path / "project"
    project.mkdir()
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    xdg = tmp_path / "xdg"
    monkeypatch.chdir(project)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.delenv(paths.CONFIG_ENV, raising=False)
    monkeypatch.delenv(paths.LOG_DIR_ENV, raising=False)
    monkeypatch.setattr(paths, "_app_dir", pkg)

    class Env:
        root = project.resolve()
        state = project.resolve() / ".agentflow"
        user = xdg / "agentflow"
        package = pkg

    return Env


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, encoding="utf-8"
    ).stdout


def init_repo(path: Path) -> None:
    git(path, "init", "-q", "-b", "dogfood/test")
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "t")
    write(path / "README.md", "x")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")


# --- project_root ---
def test_project_root_outside_git_is_cwd(env):
    assert paths.project_root() == env.root


def test_project_root_is_the_git_toplevel_from_a_subfolder(env, monkeypatch):
    init_repo(env.root)
    sub = env.root / "a" / "b"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    assert paths.project_root() == env.root


# --- 設定 ---
def test_config_order(env, monkeypatch):
    package = write(env.package / "config.toml")
    assert paths.resolve_config_path() == package.resolve()
    user = write(env.user / "config.toml")
    assert paths.resolve_config_path() == user.resolve()
    project = write(env.state / "config.toml")
    assert paths.resolve_config_path() == project.resolve()
    from_env = write(env.root / "env.toml")
    monkeypatch.setenv(paths.CONFIG_ENV, str(from_env))
    assert paths.resolve_config_path() == from_env.resolve()
    cli = env.root / "cli.toml"  # CLI の指定は無くてもそのまま返す（読み込みで止まる）
    assert paths.resolve_config_path(cli) == cli


def test_config_missing_lists_searched_places(env):
    with pytest.raises(FileNotFoundError) as exc:
        paths.resolve_config_path()
    for place in paths.config_candidates():
        assert str(place) in str(exc.value)


def test_xdg_defaults_to_dot_config(env, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert paths.user_config_dir() == Path.home() / ".config" / "agentflow"


# --- .env ---
def test_env_files_are_layered_with_the_project_first(env, monkeypatch):
    for key in ("AF_A", "AF_B", "AF_C"):
        monkeypatch.delenv(key, raising=False)
    write(env.state / ".env", "AF_A=project\n")
    write(env.user / ".env", "AF_A=user\nAF_B=user\n")
    write(env.package / ".env", "AF_A=pkg\nAF_B=pkg\nAF_C=pkg\n")
    assert sorted(load_dotenv()) == ["AF_A", "AF_B", "AF_C"]
    assert (os.environ["AF_A"], os.environ["AF_B"], os.environ["AF_C"]) == (
        "project",
        "user",
        "pkg",
    )


def test_env_hint_lists_every_place(env):
    hint = paths.env_hint()
    assert all(str(p) in hint for p in paths.env_files())


# --- ログ ---
def test_log_dir_order(env, monkeypatch):
    assert paths.resolve_log_dir() == env.state / "logs"
    monkeypatch.setenv(paths.LOG_DIR_ENV, str(env.root / "from-env"))
    assert paths.resolve_log_dir() == env.root / "from-env"
    assert paths.resolve_log_dir(env.root / "cli") == env.root / "cli"


def test_resolving_does_not_create_the_state_dir(env):
    paths.resolve_log_dir()
    with pytest.raises(FileNotFoundError):
        paths.resolve_config_path()
    assert not env.state.exists()


def test_prepare_log_dir_writes_the_gitignore(env):
    paths.prepare_log_dir(paths.resolve_log_dir())
    assert (env.state / "logs").is_dir()
    assert (env.state / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_prepare_log_dir_outside_the_state_dir_writes_nothing_else(env):
    paths.prepare_log_dir(env.root / "elsewhere")
    assert (env.root / "elsewhere").is_dir()
    assert not env.state.exists()


def test_ensure_state_dir_keeps_an_existing_gitignore(env):
    write(env.state / ".gitignore", "custom\n")
    paths.ensure_state_dir(env.root)
    assert (env.state / ".gitignore").read_text(encoding="utf-8") == "custom\n"


def test_state_dir_is_not_counted_by_the_commit_check(env):
    """`.agentflow/` は自分を ignore するので、--commit の起動時検査で未コミットの差分にならない。"""
    init_repo(env.root)
    write(env.state / ".env", "KEY=v\n")
    paths.prepare_log_dir(paths.resolve_log_dir())
    write(env.state / "logs" / "agent.jsonl", "{}\n")
    assert check_commit_ready(env.root) is None
    assert git(env.root, "status", "--porcelain", "--untracked-files=all") == ""


# --- 保護 ---
def test_state_protected_paths_when_related(env):
    expected = (
        env.state / "config.toml",
        env.state / ".env",
        env.state / ".gitignore",
    )
    assert paths.state_protected_paths(env.root / "todo") == expected  # workdir が作業先の中
    assert paths.state_protected_paths(env.root) == expected
    assert paths.state_protected_paths(env.root.parent) == expected  # workdir が作業先を含む


def test_state_protected_paths_for_an_unrelated_workdir(env, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    assert paths.state_protected_paths(other) == ()


def test_core_home_is_under_the_log_dir(env):
    assert paths.core_home(env.root / "logs", "codex_home") == env.root / "logs" / "codex_home"
    assert paths.core_home(None, "codex_home") == env.state / "logs" / "codex_home"


def test_project_root_with_non_ascii_path(tmp_path):
    repo = tmp_path / "表示"
    (repo / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert paths.project_root(repo / "sub") == repo.resolve()


def test_only_the_registered_app_dir_is_searched(env):
    """使う側が登録しなければ、コア自身のフォルダは探さない。"""
    paths.use_app_dir(None)
    assert paths.config_candidates() == [env.state / "config.toml", env.user / "config.toml"]
    assert paths.env_files() == [env.state / ".env", env.user / ".env"]
    paths.use_app_dir(env.package)
    assert paths.config_candidates()[-1] == env.package / "config.toml"
    assert paths.env_files()[-1] == env.package / ".env"
