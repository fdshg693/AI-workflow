from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
import yaml

from automation.runner import RunResult
from automation.triggers.github_issue import github, poll
from automation.triggers.github_issue.attempts import AttemptStore
from automation.triggers.github_issue.config import GithubIssueConfig, load_config


def write_config(
    tmp_path: Path,
    routes: list[dict],
    *,
    max_issues: int = 1,
    allowed: list[str] | None = None,
) -> GithubIssueConfig:
    data = {
        "repository": "owner/repo",
        "allowed_logins": ["operator"] if allowed is None else allowed,
        "routes": routes,
        "max_issues_per_cycle": max_issues,
        "state_db_path": "state.db",
        "log_dir": "logs",
    }
    path = tmp_path / "github-issue.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return load_config(path)


def echo_route(label: str, **extra) -> dict:
    return {
        "label": label,
        "command": [
            "example",
            {"trigger": "repository"},
            {"trigger": "issue_number"},
            {"trigger": "label"},
        ],
        "timeout_seconds": 10,
        **extra,
    }


@pytest.fixture
def calls(monkeypatch) -> list[tuple[list[str], Path | None, float | None]]:
    """run_command の代わりに呼び出しを記録する。"""
    recorded: list[tuple[list[str], Path | None, float | None]] = []

    def fake_run(argv, *, cwd=None, timeout_seconds=None, handle_sigterm=False):
        recorded.append((list(argv), cwd, timeout_seconds))
        return RunResult(returncode=0)

    monkeypatch.setattr(poll, "run_command", fake_run)
    return recorded


def stub_github(monkeypatch, issues: dict[str, list[int]], actors: dict[int, str]) -> None:
    monkeypatch.setattr(
        github,
        "list_issues_with_label",
        lambda owner, repo, label: [{"number": number} for number in issues.get(label, [])],
    )
    monkeypatch.setattr(
        github,
        "get_last_label_actor",
        lambda owner, repo, number, label: actors.get(number, "operator"),
    )
    monkeypatch.setattr(
        github,
        "get_collaborator_logins",
        lambda owner, repo: pytest.fail("allowed_logins is set, collaborators must not be read"),
    )


def test_cycle_authorizes_before_recording_and_respects_launch_limit(tmp_path, monkeypatch, calls):
    config = write_config(
        tmp_path,
        [echo_route("tool:other"), echo_route("tool:claude-code")],
        max_issues=2,
        allowed=["operator"],
    )
    store = AttemptStore(config.state_db_path)
    stub_github(
        monkeypatch,
        {"tool:other": [1, 2, 3], "tool:claude-code": [4, 5, 6]},
        {1: "outsider", 4: "outsider"},
    )

    poll.poll(config, store, base_dir=tmp_path)

    # 未認可（1, 4）は試行記録を作らず、起動数に数えない。上限 2 件で止まる。
    assert [argv for argv, _, _ in calls] == [
        ["example", "owner/repo", "2", "tool:other"],
        ["example", "owner/repo", "3", "tool:other"],
    ]
    for number in (1, 4, 5, 6):
        assert store.get_attempt(number) is None
    assert store.get_attempt(2)["success"] == 1
    assert store.get_attempt(3)["success"] == 1

    # 2 周期目: 試行済みの 2・3 は飛ばし、起動数に数えない。残りを上限まで起動する。
    poll.poll(config, store, base_dir=tmp_path)
    assert [argv[-1] for argv, _, _ in calls[2:]] == ["tool:claude-code", "tool:claude-code"]
    assert [argv[1:3] for argv, _, _ in calls[2:]] == [["owner/repo", "5"], ["owner/repo", "6"]]
    assert store.get_attempt(5)["success"] == 1
    assert store.get_attempt(6)["success"] == 1


def test_route_runs_in_order_with_trigger_values_cwd_and_timeout(tmp_path, monkeypatch, calls):
    config = write_config(
        tmp_path,
        [
            echo_route("tool:other", cwd="sub", timeout_seconds=12),
            echo_route("tool:claude-code", timeout_seconds=34),
        ],
        max_issues=5,
    )
    store = AttemptStore(config.state_db_path)
    stub_github(monkeypatch, {"tool:other": [7], "tool:claude-code": [8]}, {})

    poll.poll(config, store, base_dir=tmp_path)

    assert calls == [
        (
            ["example", "owner/repo", "7", "tool:other"],
            (tmp_path / "sub").resolve(),
            12,
        ),
        (
            ["example", "owner/repo", "8", "tool:claude-code"],
            tmp_path.resolve(),
            34,
        ),
    ]


def test_issue_with_several_route_labels_runs_only_the_first_route(tmp_path, monkeypatch, calls):
    config = write_config(
        tmp_path, [echo_route("tool:first"), echo_route("tool:second")], max_issues=5
    )
    store = AttemptStore(config.state_db_path)
    stub_github(monkeypatch, {"tool:first": [9], "tool:second": [9]}, {})

    poll.poll(config, store, base_dir=tmp_path)

    assert [argv[-1] for argv, _, _ in calls] == ["tool:first"]


def test_unauthorized_label_is_skipped_and_a_later_authorized_route_runs(
    tmp_path, monkeypatch, calls
):
    config = write_config(
        tmp_path, [echo_route("tool:first"), echo_route("tool:second")], max_issues=5
    )
    store = AttemptStore(config.state_db_path)
    stub_github(monkeypatch, {"tool:first": [9], "tool:second": [9]}, {})
    monkeypatch.setattr(
        github,
        "get_last_label_actor",
        lambda owner, repo, number, label: "outsider" if label == "tool:first" else "operator",
    )

    poll.poll(config, store, base_dir=tmp_path)

    assert [argv[-1] for argv, _, _ in calls] == ["tool:second"]


@pytest.mark.parametrize("number", [None, True, "12", 0, -1, 2**63])
def test_invalid_issue_number_is_skipped_before_authorization(tmp_path, monkeypatch, number):
    config = write_config(tmp_path, [echo_route("tool:claude-code")])
    store = AttemptStore(config.state_db_path)
    monkeypatch.setattr(
        github, "get_last_label_actor", lambda *args: pytest.fail("looked up actor")
    )
    route = config.routes[0]

    assert not poll._process_issue(store, config, route, {"number": number}, tmp_path)


def test_command_failure_is_recorded_with_log(tmp_path, monkeypatch):
    failure_cases = {
        "launch": (str(tmp_path / "missing-program"), 10),
        "timeout": (sys.executable, 1),
        "nonzero": (sys.executable, 10),
    }
    for failure, (executable, timeout) in failure_cases.items():
        script = "import sys, time; sys.stdout.buffer.write(b'partial\\xff'); sys.stdout.flush(); "
        script += "time.sleep(30)" if failure == "timeout" else "sys.exit(7)"
        route = {
            "label": "tool:claude-code",
            "command": [executable, "-c", script],
            "timeout_seconds": timeout,
        }
        case_dir = tmp_path / failure
        case_dir.mkdir()
        config = write_config(case_dir, [route], max_issues=5)
        monkeypatch.setattr(github, "get_last_label_actor", lambda *args: "operator")
        store = AttemptStore(config.state_db_path)

        issue = {"number": 12}
        assert poll._process_issue(store, config, config.routes[0], issue, case_dir)
        assert not poll._process_issue(store, config, config.routes[0], issue, case_dir)

        attempt = store.get_attempt(12)
        assert attempt["finished_at"]
        assert attempt["success"] == 0
        log = Path(attempt["log_file"]).read_bytes()
        if failure == "launch":
            assert "command launch failed" in attempt["detail"]
            assert b"command launch failed" in log
        elif failure == "timeout":
            assert attempt["detail"] == "command timed out after 1s"
            assert log.startswith(b"partial\xff")
        else:
            assert attempt["detail"] == "command exited with code 7"
            assert log == b"partial\xff"


def test_simultaneous_cycles_run_a_real_command_once(tmp_path, monkeypatch):
    marker = tmp_path / "invocations.txt"
    script = "import sys; open(sys.argv[1], 'a').write(' '.join(sys.argv[2:]) + chr(10))"
    route = {
        "label": "tool:claude-code",
        "command": [
            sys.executable,
            "-c",
            script,
            str(marker),
            {"trigger": "repository"},
            {"trigger": "issue_number"},
        ],
        "timeout_seconds": 30,
    }
    config = write_config(tmp_path, [route])
    db_path = config.state_db_path
    stores = [AttemptStore(db_path), AttemptStore(db_path)]
    barrier = Barrier(2)

    def authorized(*args):
        barrier.wait(timeout=10)
        return "operator"

    monkeypatch.setattr(github, "get_last_label_actor", authorized)
    monkeypatch.setattr(
        github,
        "list_issues_with_label",
        lambda owner, repo, label: [{"number": 12}],
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda store: poll.poll(config, store, tmp_path), stores))

    assert marker.read_text() == "owner/repo 12\n"
    assert stores[0].get_attempt(12)["success"] == 1


def test_log_file_is_saved_under_log_dir(tmp_path, monkeypatch, calls):
    config = write_config(tmp_path, [echo_route("tool:claude-code")])
    store = AttemptStore(config.state_db_path)
    monkeypatch.setattr(github, "get_last_label_actor", lambda *args: "operator")

    assert poll._process_issue(store, config, config.routes[0], {"number": 3}, tmp_path)

    log_file = Path(store.get_attempt(3)["log_file"])
    assert log_file.parent == config.log_dir
    assert log_file.name.startswith("issue-3-")
    assert store.get_attempt(3)["detail"] == "command exited with code 0"


def planned(config: GithubIssueConfig) -> list[tuple[int | None, str, str]]:
    return [(item.issue_number, item.label, item.outcome) for item in poll.preview(config)]


def test_preview_matches_the_following_poll(tmp_path, monkeypatch, calls):
    config = write_config(
        tmp_path, [echo_route("tool:first"), echo_route("tool:second")], max_issues=2
    )
    AttemptStore(config.state_db_path).record_attempt_start(2)
    stub_github(monkeypatch, {"tool:first": [1, 2, 3], "tool:second": [1, 3, 4, 5]}, {})
    monkeypatch.setattr(
        github,
        "get_last_label_actor",
        lambda owner, repo, number, label: (
            "outsider" if number == 1 and label == "tool:first" else "operator"
        ),
    )
    before = config.state_db_path.read_bytes()

    items = planned(config)

    assert items == [
        (1, "tool:first", "unauthorized"),
        (2, "tool:first", "attempted"),
        (3, "tool:first", "launch"),
        (1, "tool:second", "launch"),
        (4, "tool:second", "limit"),
        (5, "tool:second", "limit"),
    ]
    assert calls == []
    assert config.state_db_path.read_bytes() == before

    poll.poll(config, AttemptStore(config.state_db_path), base_dir=tmp_path)

    assert [(int(argv[2]), argv[3]) for argv, _, _ in calls] == [
        (number, label) for number, label, outcome in items if outcome == "launch"
    ]


def test_preview_keeps_judging_after_the_limit_and_creates_nothing(tmp_path, monkeypatch, calls):
    config = write_config(tmp_path, [echo_route("tool:first"), echo_route("tool:second")])
    stub_github(monkeypatch, {"tool:first": [1, 2], "tool:second": [1, 2, 3]}, {3: "outsider"})

    items = list(poll.preview(config))

    # 起動・上限と決まった 1・2 は後の route で返さない。上限の後でも未認可は区別する。
    assert [(item.issue_number, item.outcome, item.actor) for item in items] == [
        (1, "launch", "operator"),
        (2, "limit", "operator"),
        (3, "unauthorized", "outsider"),
    ]
    assert calls == []
    assert not config.state_db_path.exists()
    assert not config.log_dir.exists()


def test_preview_reports_an_unauthorized_issue_for_each_label(tmp_path, monkeypatch):
    config = write_config(tmp_path, [echo_route("tool:first"), echo_route("tool:second")])
    stub_github(monkeypatch, {"tool:first": [9], "tool:second": [9]}, {9: "outsider"})

    assert planned(config) == [
        (9, "tool:first", "unauthorized"),
        (9, "tool:second", "unauthorized"),
    ]


def test_preview_marks_invalid_numbers_without_looking_up_the_actor(tmp_path, monkeypatch):
    config = write_config(tmp_path, [echo_route("tool:first")])
    monkeypatch.setattr(github, "list_issues_with_label", lambda *args: [{"number": "12"}])
    monkeypatch.setattr(
        github, "get_last_label_actor", lambda *args: pytest.fail("looked up actor")
    )

    assert planned(config) == [(None, "tool:first", "invalid")]
