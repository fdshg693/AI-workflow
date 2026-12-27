"""copilot_cli コアの単体テスト。本物の `copilot` は起動せず、API も呼ばない。"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import anyio
import pytest

from agentflow.common.interface import AgentRequest
from agentflow.common.validate import Checker
from agentflow.cores.copilot_cli import CORE
from agentflow.cores.copilot_cli import core as core_module
from agentflow.cores.copilot_cli.core import (
    CopilotCliConfig,
    CopilotCliLimits,
    CopilotCliProvider,
    build_argv,
    build_env,
    secret_env_names,
)

checker = Checker(Path("config.toml"))
FAKE_COPILOT = Path(__file__).resolve().parent / "testdata" / "fake_copilot.py"
posix_only = pytest.mark.skipif(os.name == "nt", reason="偽の CLI をシェルスクリプトで起動する")


def test_parse_config_command():
    assert CORE.parse_config({}, checker, "k") == CopilotCliConfig()
    assert CORE.parse_config({"command": " /opt/copilot "}, checker, "k").command == "/opt/copilot"
    with pytest.raises(ValueError, match=r"k\.command"):
        CORE.parse_config({"command": ""}, checker, "k")


def test_parse_limits():
    limits = CORE.parse_limits({"max_turns": 3, "max_total_tokens": 1000}, checker, "k")
    assert limits == CopilotCliLimits(3, 1000)
    with pytest.raises(ValueError, match=r"k\.max_total_tokens"):
        CORE.parse_limits({"max_turns": 3}, checker, "k")


def test_parse_provider_maps_to_env(monkeypatch):
    raw = {
        "type": "azure",
        "base_url": "https://example.openai.azure.com",
        "api_key_env": "CLI_TEST_KEY",
        "wire_api": "responses",
        "azure_api_version": "2025-01-01",
    }
    provider = CORE.parse_provider(raw, checker, "p")
    assert provider == CopilotCliProvider(
        "azure", "https://example.openai.azure.com", "CLI_TEST_KEY", "responses", "2025-01-01"
    )
    with pytest.raises(RuntimeError, match="CLI_TEST_KEY"):
        provider.env()
    monkeypatch.setenv("CLI_TEST_KEY", "sk-test")
    assert provider.env() == {
        "COPILOT_PROVIDER_TYPE": "azure",
        "COPILOT_PROVIDER_BASE_URL": "https://example.openai.azure.com",
        "COPILOT_PROVIDER_API_KEY": "sk-test",
        "COPILOT_PROVIDER_WIRE_API": "responses",
        "COPILOT_PROVIDER_AZURE_API_VERSION": "2025-01-01",
    }


@pytest.mark.parametrize(
    "raw, key",
    [
        ({"type": "ollama", "base_url": "http://localhost:11434"}, "p.type"),
        ({"type": "openai", "base_url": "localhost:11434"}, "p.base_url"),
        (
            {"type": "anthropic", "base_url": "https://x.test", "wire_api": "responses"},
            "p.wire_api",
        ),
        ({"type": "openai", "base_url": "https://x.test", "api_key_env": "a-b"}, "p.api_key_env"),
        (
            {"type": "openai", "base_url": "https://x.test", "azure_api_version": "v"},
            "p.azure_api_version",
        ),
    ],
)
def test_parse_provider_rejects(raw, key):
    with pytest.raises(ValueError, match=key.replace(".", r"\.")):
        CORE.parse_provider(raw, checker, "p")


# --- 引数と環境変数 ---


def _request(workdir: Path, **kwargs) -> AgentRequest:
    fields = dict(
        prompt="-p looks like a flag",
        system_prompt=None,
        workdir=workdir,
        access="read-only",
        alias="cli",
        model_id="claude-haiku-4.5",
        limits=CopilotCliLimits(max_turns=10, max_total_tokens=100000),
    )
    return AgentRequest(**{**fields, **kwargs})


def test_build_argv_read_only(tmp_path):
    argv = build_argv("/bin/copilot", _request(tmp_path), "sid", tmp_path / "logs", ["A_KEY"])
    assert argv[:2] == ["/bin/copilot", "--prompt=-p looks like a flag"]
    for flag in (
        "--no-custom-instructions",
        "--disable-builtin-mcps",
        "--no-auto-update",
        "--sync-session=off",
        "--no-ask-user",
        "--allow-all-tools",
    ):
        assert flag in argv
    assert argv[argv.index("-C") + 1] == str(tmp_path)
    assert argv[argv.index("--session-id") + 1] == "sid"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--model") + 1] == "claude-haiku-4.5"
    assert "--secret-env-vars=A_KEY" in argv
    assert argv[argv.index("--available-tools") :] == ["--available-tools", "view", "glob"]
    assert "--deny-tool" not in argv
    for forbidden in (
        "--allow-all",
        "--yolo",
        "--allow-all-paths",
        "--allow-all-urls",
        "--add-dir",
        "--share",
        "--share-gist",
        "--remote",
        "--resume",
    ):
        assert forbidden not in argv


def test_build_argv_write_and_protected(tmp_path):
    request = _request(
        tmp_path,
        access="workspace-write",
        protected_paths=(
            tmp_path / "todo.json",
            tmp_path / "sub" / "a b.txt",
            Path("/elsewhere/x"),
        ),
    )
    argv = build_argv("copilot", request, "sid", tmp_path, [])
    assert not any(a.startswith("--secret-env-vars") for a in argv)
    deny = argv.index("--deny-tool")
    tools = argv.index("--available-tools")
    assert argv[deny + 1 : tools] == [
        "read(todo.json)",
        "write(todo.json)",
        "read(sub/a b.txt)",
        "write(sub/a b.txt)",
        "read(/elsewhere/x)",
        "write(/elsewhere/x)",
    ]
    assert argv[tools + 1 :] == ["view", "glob", "create", "edit", "apply_patch"]


@pytest.mark.parametrize("access", ["read-only", "workspace-write"])
def test_build_argv_hides_search_and_shell_tools(tmp_path, access):
    """検索ツールは保護ファイルの中身を返し、シェルは read / write の拒否をすり抜けるので見せない。"""
    argv = build_argv("copilot", _request(tmp_path, access=access), "sid", tmp_path, [])
    tools = argv[argv.index("--available-tools") + 1 :]
    for hidden in ("grep", "rg", "bash", "shell", "powershell"):
        assert hidden not in tools
    assert ("apply_patch" in tools) == (access == "workspace-write")


def test_build_env_isolates_user_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("COPILOT_HOME", "/user/.copilot")
    monkeypatch.setenv("COPILOT_ALLOW_ALL", "true")
    monkeypatch.setenv("COPILOT_PROVIDER_BASE_URL", "http://implicit")
    monkeypatch.setenv("COPILOT_MODEL", "x")
    monkeypatch.setenv("GH_TOKEN", "gho_test")
    env = build_env(tmp_path, None)
    assert env["COPILOT_HOME"] == str(tmp_path)
    assert env["GH_TOKEN"] == "gho_test"
    for key in ("COPILOT_ALLOW_ALL", "COPILOT_PROVIDER_BASE_URL", "COPILOT_MODEL"):
        assert key not in env
    monkeypatch.setenv("CLI_TEST_KEY", "sk-test")
    provider = CopilotCliProvider("openai", "http://localhost:11434/v1", "CLI_TEST_KEY")
    env = build_env(tmp_path, provider)
    assert env["COPILOT_PROVIDER_BASE_URL"] == "http://localhost:11434/v1"
    assert env["COPILOT_PROVIDER_API_KEY"] == "sk-test"


def test_secret_env_names():
    env = {
        "ANTHROPIC_API_KEY": "1",
        "GH_TOKEN": "2",
        "DB_PASSWORD": "3",
        "PATH": "4",
        "KEYBOARD": "5",
    }
    assert secret_env_names(env) == ["ANTHROPIC_API_KEY", "DB_PASSWORD", "GH_TOKEN"]


# --- 偽の CLI を子プロセスとして起動する ---


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """偽の CLI を起動するコマンドと、記録・home の場所。本物の copilot は起動しない。"""
    script = tmp_path / "copilot"
    script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_COPILOT}" "$@"\n')
    script.chmod(0o755)
    home = tmp_path / "home"
    record = tmp_path / "record.json"
    workdir = tmp_path / "work"
    workdir.mkdir()
    monkeypatch.setattr(core_module, "core_home", lambda log_dir, name: home)
    monkeypatch.setenv("FAKE_COPILOT_RECORD", str(record))

    class Fake:
        def __init__(self):
            self.home, self.workdir, self.events = home, workdir, []

        def run(self, scenario, **kwargs):
            monkeypatch.setenv("FAKE_COPILOT_SCENARIO", scenario)
            request = _request(
                workdir.resolve(),
                core_config=CopilotCliConfig(command=str(script)),
                on_event=self.events.append,
                **kwargs,
            )
            return anyio.run(CORE.run, request)

        def record(self):
            return json.loads(record.read_text())

    return Fake()


def _gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@posix_only
def test_run_real_output(fake):
    result = fake.run("read_only")
    record = fake.record()
    assert result.status == "success" and result.terminal_reason == "completed"
    assert result.text == "alpha"
    assert result.model == "claude-haiku-4.5"
    assert result.num_turns == 2
    # input は session-state の usage_record から（stdout には出ない）
    assert result.usage == {
        "input_tokens": 3956 + 4135,
        "output_tokens": 164 + 4,
        "cache_read_tokens": 0,
        "cache_write_tokens": 4129,
        "reasoning_tokens": 85,
        "total_tokens": 3956 + 4135 + 164 + 4,
    }
    sent = record["argv"][record["argv"].index("--session-id") + 1]
    assert result.session_id == sent and uuid.UUID(sent).version == 4
    assert result.extra["cli_version"] == "1.0.119"
    assert result.extra["premium_requests"] == 0.33
    assert result.extra["exit_code"] == 0
    assert Path(result.extra["session_events"]).is_file()
    assert Path(record["cwd"]).resolve() == fake.workdir.resolve()
    assert record["env"]["COPILOT_HOME"] == str(fake.home)
    assert record["stdin"] == ""  # stdin はパイプにしない（プロンプトに足されるため）
    assert [e.data["session_id"] for e in fake.events if e.kind == "session"] == [sent, sent]
    kinds = [(e.kind, e.text) for e in fake.events if e.kind != "session"]
    assert kinds[:3] == [("tool", "view"), ("tool_result", "view"), ("text", "alpha")]
    assert [e.data for e in fake.events if e.kind == "tool"] == [
        {"input": {"path": "/work/input.txt"}}
    ]
    assert [e.data for e in fake.events if e.kind == "tool_result"] == [
        {"output": "alpha beta\n", "is_error": False}
    ]
    assert kinds[-1][0] == "result" and kinds[-1][1].startswith("success turns=2")
    assert fake.events[-1].data == {"status": "success"}


def test_tool_results_are_matched_by_id_and_prefer_the_error(tmp_path):
    """並行した呼び出しは違う順で終わり、失敗でも result が付く（どちらも CLI 1.0.129 の実機で確認）。"""
    events = []
    request = AgentRequest(
        prompt="p",
        system_prompt=None,
        workdir=tmp_path,
        access="read-only",
        alias="a",
        model_id="m",
        limits=CopilotCliLimits(5, 1000),
        on_event=events.append,
    )
    state = core_module._RunState(request, core_module.SessionUsage(tmp_path / "none"))
    failure = {"content": "Path /x does not exist. Please provide a valid path."}
    for kind, data in [
        ("start", {"toolCallId": "1", "toolName": "view"}),
        ("start", {"toolCallId": "2", "toolName": "glob"}),
        (
            "complete",
            {
                "toolCallId": "2",
                "success": False,
                "result": failure,
                "error": {"message": "Path does not exist", "code": "failure"},
            },
        ),
        ("complete", {"toolCallId": "1", "success": True, "result": {"content": "body"}}),
        ("complete", {"toolCallId": "9", "success": False, "result": failure}),
        ("complete", {}),
    ]:
        state.feed(json.dumps({"type": f"tool.execution_{kind}", "data": data}).encode())
    assert [
        (e.text, e.data["output"], e.data["is_error"]) for e in events if e.kind == "tool_result"
    ] == [
        ("glob", "Path does not exist", True),
        ("view", "body", False),
        ("（不明なツール）", failure["content"], True),
        ("（不明なツール）", "", False),
    ]
    assert state.tool_failures == 2


@posix_only
def test_each_run_gets_new_session(fake):
    first = fake.run("read_only").session_id
    assert fake.run("read_only").session_id != first


@posix_only
def test_non_json_lines_and_large_stderr(fake):
    result = fake.run("noise")
    assert result.status == "success"
    assert result.extra["non_json_lines"] == 1
    assert "stderr_tail" not in result.extra


@posix_only
def test_exit_without_result(fake):
    result = fake.run("auth_error")
    assert result.status == "failed" and result.terminal_reason == "no_result"
    assert "No authentication information" in result.extra["stderr_tail"]
    assert "gh auth login" in result.extra["hint"]
    assert result.extra["returncode"] == 1
    assert "stderr=Error: No authentication" in fake.events[-1].text
    assert fake.events[-1].data == {"status": "failed"}


@posix_only
def test_nonzero_exit_code(fake):
    result = fake.run("exit_error")
    assert result.status == "failed" and result.terminal_reason == "exit_code_1"


@posix_only
def test_max_turns(fake):
    result = fake.run("loop", limits=CopilotCliLimits(max_turns=3, max_total_tokens=10**9))
    assert result.status == "limit_exceeded" and result.terminal_reason == "max_turns"
    assert result.num_turns == 4
    assert _gone(fake.record()["pid"])


@posix_only
def test_max_total_tokens(fake):
    result = fake.run("loop", limits=CopilotCliLimits(max_turns=100, max_total_tokens=2500))
    assert result.status == "limit_exceeded" and result.terminal_reason == "max_total_tokens"
    assert result.num_turns == 3  # 1010 トークン/ターン。3 ターン目で 3030 >= 2500
    assert result.usage["total_tokens"] >= 3030
    assert _gone(fake.record()["pid"])


@posix_only
def test_cancel_stops_process_group(fake, monkeypatch):
    monkeypatch.setenv("FAKE_COPILOT_SCENARIO", "hang")
    script = Path(os.environ["FAKE_COPILOT_RECORD"]).parent / "copilot"
    request = _request(fake.workdir.resolve(), core_config=CopilotCliConfig(command=str(script)))

    async def main():
        with anyio.move_on_after(1.5) as scope:
            await CORE.run(request)
        return scope.cancelled_caught

    assert anyio.run(main) is True  # キャンセルを握りつぶさず再送出した
    record = fake.record()
    assert _gone(record["pid"]) and _gone(record["grandchild"])


@posix_only
def test_cancel_kills_process_ignoring_sigterm(fake, monkeypatch):
    monkeypatch.setattr(core_module, "STOP_SECONDS", 0.3)
    monkeypatch.setenv("FAKE_COPILOT_SCENARIO", "stubborn")
    script = Path(os.environ["FAKE_COPILOT_RECORD"]).parent / "copilot"
    request = _request(fake.workdir.resolve(), core_config=CopilotCliConfig(command=str(script)))

    async def main():
        with anyio.move_on_after(1.5):
            await CORE.run(request)

    started = time.monotonic()
    anyio.run(main)
    assert time.monotonic() - started < 4
    record = fake.record()
    assert _gone(record["pid"]) and _gone(record["grandchild"])


@posix_only
def test_prompt_too_long_is_explicit(fake):
    with pytest.raises(RuntimeError, match="プロンプトが長すぎて"):
        fake.run("read_only", prompt="x" * 4_000_000)


@posix_only
def test_provider_env_reaches_cli_and_is_masked(fake, monkeypatch):
    monkeypatch.setenv("FAKE_SECRET_KEY", "sk-test")
    provider = CopilotCliProvider("anthropic", "https://llm.test", "FAKE_SECRET_KEY")
    fake.run("read_only", provider=provider)
    record = fake.record()
    assert record["env"]["COPILOT_PROVIDER_TYPE"] == "anthropic"
    assert record["env"]["COPILOT_PROVIDER_API_KEY"] == "sk-test"
    secret = next(a for a in record["argv"] if a.startswith("--secret-env-vars="))
    assert "COPILOT_PROVIDER_API_KEY" in secret and "FAKE_SECRET_KEY" in secret
