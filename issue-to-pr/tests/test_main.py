from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import replace

import pytest

from issue_to_pr import __main__ as entry
from issue_to_pr.config import ISSUE_TO_PR_ROOT, PLACES, Config


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch):
    # Never read a developer's real .env while testing the entry point.
    monkeypatch.setattr(entry, "load_environment", lambda: None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


@pytest.fixture(autouse=True)
def places(monkeypatch, tmp_path):
    """端末と clone の本物の設定を使わない。"""
    clone = tmp_path / "clone"
    clone.mkdir()
    shutil.copy(ISSUE_TO_PR_ROOT / "config.example.toml", clone)
    for name in [name for name in os.environ if name.startswith("ISSUE_TO_PR_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(entry, "PLACES", replace(PLACES, project=clone))
    return tmp_path


def _result(success: bool) -> dict:
    return {
        "issue_number": 7,
        "success": success,
        "session_id": None,
        "commit_count": 0,
        "pr_url": None,
        "detail": "",
    }


@pytest.mark.parametrize("repository", ["fdshg693/AI", "o/r.name", "A-b/c_d.e"])
def test_accepts_owner_repo(repository) -> None:
    args = entry.build_parser().parse_args(["--repository", repository, "--issue-number", "7"])
    assert args.repository == repository
    assert args.issue_number == 7


@pytest.mark.parametrize(
    "repository",
    ["AI", "a/b/c", "../x", "o/r;rm -rf", "o/", "/r", "o/r\n"],
)
def test_rejects_malformed_repository(repository, capsys) -> None:
    with pytest.raises(SystemExit) as excinfo:
        entry.build_parser().parse_args(["--repository", repository, "--issue-number", "7"])
    assert excinfo.value.code == 2
    assert "owner/repo" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "-3", "abc", "1.5"])
def test_rejects_bad_issue_number(value) -> None:
    with pytest.raises(SystemExit):
        entry.build_parser().parse_args(["--repository", "o/r", "--issue-number", value])


@pytest.mark.parametrize(
    "argv",
    [
        ["--issue-number", "7"],
        ["--repository", "o/r"],
        [],
    ],
)
def test_both_arguments_are_required(argv) -> None:
    with pytest.raises(SystemExit):
        entry.build_parser().parse_args(argv)


def test_main_passes_arguments_to_pipeline(monkeypatch, tmp_path) -> None:
    entry.main(["init"])
    config = Config.from_env(ISSUE_TO_PR_ROOT / "config.example.toml")
    monkeypatch.setattr(Config, "from_env", classmethod(lambda cls, path=None: config))
    calls = []

    def fake_run(*args):
        calls.append(args)
        return _result(True)

    monkeypatch.setattr(entry, "run", fake_run)

    assert entry.main(["--repository", "o/r", "--issue-number", "7"]) == entry.EXIT_OK
    argv = ["--repository", "o/r", "--issue-number", "7", "--checkout", str(tmp_path)]
    assert entry.main(argv) == entry.EXIT_OK
    assert calls == [(config, "o/r", 7, None), (config, "o/r", 7, tmp_path)]


@pytest.mark.parametrize(("success", "code"), [(True, 0), (False, 1)])
def test_exit_code_follows_result(monkeypatch, capsys, success, code) -> None:
    entry.main(["init"])
    config = Config.from_env(ISSUE_TO_PR_ROOT / "config.example.toml")
    monkeypatch.setattr(Config, "from_env", classmethod(lambda cls, path=None: config))
    monkeypatch.setattr(entry, "run", lambda *args: _result(success))

    assert entry.main(["--repository", "o/r", "--issue-number", "7"]) == code
    assert '"success": ' + ("true" if success else "false") in capsys.readouterr().out


def test_invalid_configuration_exits_with_usage_code(monkeypatch, capsys) -> None:
    entry.main(["init"])

    def broken(cls, path=None):
        raise ValueError("config.toml: invalid configuration")

    monkeypatch.setattr(Config, "from_env", classmethod(broken))
    monkeypatch.setattr(entry, "run", lambda *args: pytest.fail("pipeline must not run"))

    assert entry.main(["--repository", "o/r", "--issue-number", "7"]) == entry.EXIT_USAGE
    assert "invalid configuration" in capsys.readouterr().err


def test_runs_as_module_without_automation_configuration() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "issue_to_pr", "--help"],
        cwd=ISSUE_TO_PR_ROOT,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert completed.returncode == 0
    assert "--repository" in completed.stdout
    assert "--issue-number" in completed.stdout


ARGS = ["--repository", "o/r", "--issue-number", "7"]


def test_init_then_run_uses_the_user_config(places, monkeypatch, capsys) -> None:
    assert entry.main(["init"]) == entry.EXIT_OK
    path = places / "xdg" / "issue-to-pr" / "config.toml"
    assert str(path) in capsys.readouterr().out
    monkeypatch.setattr(entry, "run", lambda *args: _result(True))
    assert entry.main(ARGS) == entry.EXIT_OK
    captured = capsys.readouterr()
    assert f"設定: {path}" in captured.err
    assert "設定" not in captured.out

    path.write_text("直した", encoding="utf-8")
    assert entry.main(["init"]) == entry.EXIT_USAGE
    assert path.read_text(encoding="utf-8") == "直した"


def test_missing_config_or_key_stops_before_github(monkeypatch, capsys) -> None:
    monkeypatch.setattr(entry, "run", lambda *args: pytest.fail("pipeline must not run"))
    assert entry.main(ARGS) == entry.EXIT_USAGE
    assert "issue-to-pr init" in capsys.readouterr().err

    def no_key(env_files):
        raise ValueError("Set ANTHROPIC_API_KEY")

    entry.main(["init"])
    monkeypatch.setattr(entry, "api_key", no_key)
    assert entry.main(ARGS) == entry.EXIT_USAGE
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_missing_checkout_folder_is_a_usage_error(tmp_path, capsys) -> None:
    with pytest.raises(SystemExit) as excinfo:
        entry.main([*ARGS, "--checkout", str(tmp_path / "missing")])
    assert excinfo.value.code == 2
