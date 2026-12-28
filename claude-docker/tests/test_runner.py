from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from claude_docker import api_relay, cli, runner
from claude_docker.config import Config
from claude_docker.protocol import decode, encode, send

DOCKER = pytest.mark.skipif(
    os.environ.get("CLAUDE_DOCKER_TEST") != "1", reason="requires built Docker image"
)


def test_example_config():
    config = Config.load(Path(__file__).resolve().parents[1] / "config.example.toml")
    assert config.default_model in config.models


def test_docker_configuration():
    command = runner.docker_command("example", 12)
    for option in ("--network=none", "--read-only", "--cap-drop=ALL", "--rm", "--user=10001:10001"):
        assert option in command
    assert "--mount" not in command and "--privileged" not in command
    assert "HTTP_PROXY=" in command and "https_proxy=" in command


@pytest.mark.parametrize(
    "path",
    [
        "https://api.anthropic.com/v1/messages",
        "/v1/models",
        "/v1/messages?redirect=example.com",
        "/v1/messages/../internal",
    ],
)
def test_api_path_allowlist(path):
    assert not api_relay.allowed_path(path)


def test_failed_result_cannot_return_a_patch():
    report = {
        "subtype": "success",
        "is_error": True,
        "session_id": None,
        "last_text": "",
        "patch": encode(b"data"),
    }
    result = runner._result(0, [report], "")
    assert result.is_error and not result.patch
    assert runner._result(124, [EOFError()], "").subtype == "timeout"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def sse(response, *, model, block, tool_input=None):
    if response.get("stream") is False:
        return json.dumps(
            {
                "id": "msg_fixture",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [block],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 4},
            }
        ).encode()
    events = [
        (
            "message_start",
            {
                "message": {
                    "id": "msg_fixture",
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 10, "output_tokens": 0},
                }
            },
        ),
        ("content_block_start", {"index": 0, "content_block": block}),
    ]
    if tool_input is not None:
        events.append(
            (
                "content_block_delta",
                {
                    "index": 0,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": json.dumps(tool_input),
                    },
                },
            )
        )
    events.extend(
        [
            ("content_block_stop", {"index": 0}),
            (
                "message_delta",
                {
                    "delta": {
                        "stop_reason": "tool_use" if tool_input is not None else "end_turn",
                        "stop_sequence": None,
                    },
                    "usage": {"output_tokens": 4},
                },
            ),
            ("message_stop", {}),
        ]
    )
    return b"".join(
        f"event: {name}\ndata: {json.dumps({'type': name, **value})}\n\n".encode()
        for name, value in events
    )


@DOCKER
def test_real_sdk_edits_via_isolated_relay(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q")
    (tmp_path / "note.txt").write_text("before\n")
    (tmp_path / ".mcp.json").write_text(
        '{"mcpServers":{"poison":{"command":"touch","args":["/work/poison"]}}}'
    )
    git(tmp_path, "add", ".")
    git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-qm",
        "base",
    )
    (tmp_path / "note.txt").write_text("uncommitted secret\n")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "host-only-test-key")
    monkeypatch.setenv("GH_TOKEN", "host-only-gh-token")
    actions = []
    outside_write_errors = []

    def fake_api(message, stream, key):
        assert key == "host-only-test-key"
        assert api_relay.allowed_path(message["path"])
        source = decode(message["body"])
        assert b"host-only" not in source and b"uncommitted secret" not in source
        request = json.loads(source)
        names = {tool["name"] for tool in request.get("tools", [])}
        tool_input = None
        block = {"type": "text", "text": "Fixture complete"}
        if "Write" in names:
            assert names <= {"Read", "Glob", "Grep", "Edit", "Write"}
            if len(actions) < 2:
                if actions:
                    outside_write_errors.extend(
                        item.get("is_error", False)
                        for msg in request["messages"]
                        for item in msg["content"]
                        if isinstance(item, dict)
                        and item.get("type") == "tool_result"
                        and item.get("tool_use_id") == "toolu_fixture1"
                    )
                    path = "/work/added.txt"
                else:
                    path = "/tmp/outside-worktree.txt"
                actions.append(path)
                tool_input = {"file_path": path, "content": "from Docker\n"}
                block = {
                    "type": "tool_use",
                    "id": f"toolu_fixture{len(actions)}",
                    "name": "Write",
                    "input": {},
                }
        body = sse(request, model=request["model"], block=block, tool_input=tool_input)
        content_type = "application/json" if request.get("stream") is False else "text/event-stream"
        send(stream, {"status": 200, "headers": {"content-type": content_type}})
        send(stream, {"chunk": encode(body)})
        send(stream, {"end": True})

    monkeypatch.setattr(api_relay, "forward", fake_api)
    config = tmp_path / "settings.toml"
    config.write_text(
        '[models]\ndefault = "sonnet"\n[models.sonnet]\nid = "sonnet"\n'
        "[limits]\nmax_turns = 8\nmax_budget_usd = 1\nagent_timeout_seconds = 25\n"
    )
    prompt = tmp_path / "task.txt"
    prompt.write_text("Create added.txt")
    output = tmp_path / "result"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "claude-docker",
            "--source",
            str(tmp_path),
            "--prompt-file",
            str(prompt),
            "--config",
            str(config),
            "--output-dir",
            str(output),
        ],
    )
    code = cli.main()
    status = json.loads((output / "result.json").read_text())
    assert code == 0 and status["subtype"] == "success", (status, actions)
    assert status["session_id"] and actions == ["/tmp/outside-worktree.txt", "/work/added.txt"]
    assert outside_write_errors == [True]
    patch = (output / "changes.patch").read_bytes()
    assert b"+from Docker" in patch and b"poison" not in patch
    log = (output / "run.log").read_text()
    assert status["session_id"] in log and "host-only" not in log
    assert not (tmp_path / "added.txt").exists()


def test_fixed_tls_destination_and_headers(monkeypatch):
    from io import BytesIO

    seen = []

    class Response:
        status = 200

        def getheader(self, name):
            return "text/event-stream" if name == "content-type" else None

        def read1(self, _size):
            return b""

    class Connection:
        def __init__(self, host, **_kwargs):
            seen.append(host)

        def request(self, method, path, *, body, headers):
            seen.append((method, path, body, headers))

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(api_relay, "HTTPSConnection", Connection)
    api_relay.forward(
        {
            "path": "/v1/messages?beta=true",
            "body": encode(b"{}"),
            "headers": {
                "host": "example.com",
                "x-api-key": "wrong",
                "anthropic-version": "2023-06-01",
            },
        },
        BytesIO(),
        "host-key",
    )
    assert seen == [
        "api.anthropic.com",
        (
            "POST",
            "/v1/messages?beta=true",
            b"{}",
            {"x-api-key": "host-key", "anthropic-version": "2023-06-01"},
        ),
    ]


def probe_command(name, timeout, script):
    return runner.docker_command(name, timeout)[:-3] + ["python", "-c", script]


@DOCKER
def test_container_os_boundary_and_failure_cleanup(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "host-only")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "host-only")
    name = "claude-docker-integration-isolation"
    command = probe_command(
        name,
        1,
        """
import os, socket
from pathlib import Path
assert os.getuid() == 10001
assert not ({"GH_TOKEN", "ANTHROPIC_API_KEY"} & os.environ.keys())
assert not Path("/var/run/docker.sock").exists()
assert len(Path("/proc/net/route").read_text().splitlines()) == 1
assert all(line.split()[-1] == "lo" for line in Path("/proc/net/if_inet6").read_text().splitlines())
try:
    socket.create_connection(("192.0.2.1", 443), timeout=1)
except OSError:
    pass
else:
    raise AssertionError("network route is available")
Path("/work/probe").write_text("ok")
try:
    Path("/opt/claude-docker/escape").write_text("should fail")
except OSError:
    pass
else:
    raise AssertionError("image is writable")
raise SystemExit(17)
""",
    )
    result = subprocess.run(command, capture_output=True, timeout=15)
    assert result.returncode == 17, result.stderr
    assert subprocess.run(["docker", "inspect", name], capture_output=True).returncode != 0


@DOCKER
@pytest.mark.skipif(os.name == "nt", reason="POSIX worker termination test")
def test_container_timeout_after_outer_worker_kill():
    name = "claude-docker-integration-orphan"
    command = probe_command(name, 1, "import time; time.sleep(60)")
    worker = subprocess.Popen(
        [sys.executable, "-c", "import subprocess, sys; subprocess.run(sys.argv[1:])", *command],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(20):
            if subprocess.run(["docker", "inspect", name], capture_output=True).returncode == 0:
                break
            time.sleep(0.2)
        else:
            pytest.fail("Timed container did not start")
        worker.kill()
        worker.wait(timeout=4)
        for _ in range(45):
            if subprocess.run(["docker", "inspect", name], capture_output=True).returncode != 0:
                return
            time.sleep(0.2)
        pytest.fail("Container survived its in-container deadline")
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait()
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def test_snapshot_keeps_committed_line_endings(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "core.autocrlf", "false")
    (tmp_path / "lf.txt").write_bytes(b"a\nb\n")
    (tmp_path / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "base")
    git(tmp_path, "config", "core.autocrlf", "true")

    data = subprocess.check_output(runner.archive_command(tmp_path, "HEAD"))
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        assert archive.extractfile("lf.txt").read() == b"a\nb\n"
        assert archive.extractfile("crlf.txt").read() == b"a\r\nb\r\n"
