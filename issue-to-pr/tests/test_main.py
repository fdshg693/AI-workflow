from __future__ import annotations

import subprocess
import sys

import pytest

from issue_to_pr import __main__ as entry
from issue_to_pr.config import ISSUE_TO_PR_ROOT, Config


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch):
    # Never read a developer's real .env while testing the entry point.
    monkeypatch.setattr(entry, "load_environment", lambda: None)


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


def test_main_passes_arguments_to_pipeline(monkeypatch) -> None:
    config = Config.from_env(ISSUE_TO_PR_ROOT / "config.example.toml")
    monkeypatch.setattr(Config, "from_env", classmethod(lambda cls, path=None: config))
    calls = []

    def fake_run(cfg, repository, issue_number):
        calls.append((cfg, repository, issue_number))
        return _result(True)

    monkeypatch.setattr(entry, "run", fake_run)

    assert entry.main(["--repository", "o/r", "--issue-number", "7"]) == entry.EXIT_OK
    assert calls == [(config, "o/r", 7)]


@pytest.mark.parametrize(("success", "code"), [(True, 0), (False, 1)])
def test_exit_code_follows_result(monkeypatch, capsys, success, code) -> None:
    config = Config.from_env(ISSUE_TO_PR_ROOT / "config.example.toml")
    monkeypatch.setattr(Config, "from_env", classmethod(lambda cls, path=None: config))
    monkeypatch.setattr(entry, "run", lambda cfg, repo, number: _result(success))

    assert entry.main(["--repository", "o/r", "--issue-number", "7"]) == code
    assert '"success": ' + ("true" if success else "false") in capsys.readouterr().out


def test_invalid_configuration_exits_with_usage_code(monkeypatch, capsys) -> None:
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
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0
    assert "--repository" in completed.stdout
    assert "--issue-number" in completed.stdout
