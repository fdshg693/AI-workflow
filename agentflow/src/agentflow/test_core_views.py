"""コアごとの記録の読み方（core_views.py）のテスト。"""

import shlex

import pytest

from agentflow import core_views
from agentflow.common.registry import CORE_MODULES


def test_copilot_cli_transcript_paths(tmp_path):
    logs = tmp_path / "logs"

    result = {
        "core": "copilot_cli",
        "session_id": "session-1",
        "extra": {"copilot_home": str(tmp_path)},
    }
    transcript = core_views.transcript(result, logs)
    assert transcript["path"] == str(tmp_path / "session-state/session-1/events.jsonl")
    assert transcript["command"] is None
    result.pop("extra")
    assert core_views.transcript(result, logs)["path"] == str(
        logs / "copilot_cli_home/session-state/session-1/events.jsonl"
    )


def test_cline_transcript_paths(tmp_path):
    logs = tmp_path / "logs"

    result = {"core": "cline", "session_id": "session-1", "extra": {"cline_home": str(tmp_path)}}
    assert core_views.transcript(result, logs)["path"] == str(tmp_path / "session-1.jsonl")
    result.pop("extra")
    assert core_views.transcript(result, logs)["path"] == str(logs / "cline_home/session-1.jsonl")


def test_codex_transcript_quotes_home_and_falls_back(tmp_path):
    logs = tmp_path / "logs"

    home = tmp_path / "home with spaces"
    result = {"core": "codex", "session_id": "thread-1", "extra": {"codex_home": str(home)}}
    command = core_views.transcript(result, logs)["command"]
    assert shlex.split(command) == [
        f"AGENT_LOGS_CODEX_DIR={home}",
        "uv",
        "run",
        "--project",
        str(core_views.UMBRELLA_ROOT),
        "agent-logs",
        "show",
        "codex:thread-1",
    ]
    result.pop("extra")
    assert (
        shlex.split(core_views.transcript(result, logs)["command"])[0]
        == f"AGENT_LOGS_CODEX_DIR={logs / 'codex_home'}"
    )


def test_core_views_cover_all_cores():
    assert core_views.CORE_VIEWS.keys() == CORE_MODULES.keys()


AGY_USAGE = {
    "input_tokens": 100,
    "cache_read_tokens": 900,
    "output_tokens": 10,
    "total_tokens": 110,  # 0.2.30 以前の記録: キャッシュの読み取りを含まない
}


CLINE_USAGE = {
    "input_tokens": 1000,
    "cache_read_tokens": 900,
    "output_tokens": 10,
    "total_tokens": 1010,
}


@pytest.mark.parametrize(
    ("core", "usage", "expected"),
    [
        (
            "claude",
            {
                "input_tokens": 5,
                "cache_creation_input_tokens": 95,
                "cache_read_input_tokens": 900,
                "output_tokens": 10,
                "total_tokens": 1010,
            },
            core_views.Tokens(1010, (100, 900, 10)),
        ),
        (
            "codex",
            {
                "input_tokens": 1000,
                "cached_input_tokens": 900,
                "output_tokens": 10,
                "total_tokens": 1010,
            },
            core_views.Tokens(1010, (100, 900, 10)),
        ),
        ("cline", CLINE_USAGE, core_views.Tokens(1010, (100, 900, 10))),
        ("copilot_cli", CLINE_USAGE, core_views.Tokens(1010, (100, 900, 10))),
        ("agy", AGY_USAGE, core_views.Tokens(1010, (100, 900, 10))),
        # 入力にキャッシュを含むかが未確認のコア
        ("cursor", CLINE_USAGE, core_views.Tokens(1010)),
        ("copilot", CLINE_USAGE, core_views.Tokens(1010)),
        # 引き算が負になる記録・キーの欠けた記録
        ("cline", {**CLINE_USAGE, "cache_read_tokens": 2000}, core_views.Tokens(1010)),
        ("copilot_cli", {"output_tokens": 10, "total_tokens": 10}, core_views.Tokens(10)),
        ("agy", {}, core_views.Tokens(None)),
    ],
)
def test_tokens_split_per_core(core, usage, expected):
    assert core_views.tokens({"core": core, "usage": usage}) == expected
