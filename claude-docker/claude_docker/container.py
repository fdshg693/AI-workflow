"""Claude SDK entry point. Runs only in the Docker image."""

import asyncio
import json
import logging
import os
import subprocess
import sys
import tarfile
import threading
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import BinaryIO

from .api_relay import local_server
from .protocol import CHUNK, MAX_ARCHIVE, MAX_PATCH, encode, receive, send

WORK = Path("/work")
TOOLS = ["Read", "Glob", "Grep", "Edit", "Write"]
logger = logging.getLogger(__name__)


def copy_snapshot(size: int, archive: BinaryIO) -> None:
    if type(size) is not int or not 0 < size <= MAX_ARCHIVE:
        raise ValueError("Invalid snapshot size")
    while size:
        chunk = sys.stdin.buffer.read(min(size, CHUNK))
        if not chunk:
            raise EOFError("Incomplete git snapshot")
        archive.write(chunk)
        size -= len(chunk)


def unpack(archive: BinaryIO, destination: Path) -> None:
    archive.seek(0)
    with tarfile.open(fileobj=archive, mode="r:") as file:
        file.extractall(destination, filter="data")


def make_patch(archive: BinaryIO) -> bytes | None:
    # Initialize Git only after the SDK exits so file tools never see Git metadata.
    with TemporaryDirectory() as directory:
        scratch = Path(directory)
        metadata = scratch / "git"
        original = scratch / "original"
        original.mkdir()
        unpack(archive, original)

        def git(workdir: Path, *args: str, output=subprocess.PIPE) -> bytes:
            return subprocess.run(
                [
                    "git",
                    "-C",
                    str(workdir),
                    f"--git-dir={metadata}",
                    f"--work-tree={workdir}",
                    *args,
                ],
                stdin=subprocess.DEVNULL,
                stdout=output,
                check=True,
            ).stdout

        for _, directories, files in os.walk(WORK):
            if any(name.lower() == ".git" for name in (*directories, *files)):
                raise ValueError("The artifact contains Git metadata")
        git(original, "init", "--quiet")
        git(original, "add", "--force", "--all")
        baseline = git(original, "write-tree").decode("ascii").strip()
        git(WORK, "add", "--all")
        with TemporaryFile() as diff:
            git(
                WORK,
                "diff",
                "--cached",
                "--binary",
                "--no-renames",
                "--no-ext-diff",
                "--no-textconv",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                baseline,
                "--",
                output=diff,
            )
            if diff.tell() > MAX_PATCH:
                return None
            diff.seek(0)
            return diff.read()


async def invoke(request: dict, port: int) -> dict:
    from anyio import fail_after
    from claude_agent_sdk import (
        AssistantMessage,
        ClaudeAgentOptions,
        ResultMessage,
        SystemMessage,
        TextBlock,
        query,
    )

    options = ClaudeAgentOptions(
        cwd=str(WORK),
        model=request["model"],
        max_turns=request["max_turns"],
        max_budget_usd=request["max_budget_usd"],
        tools=TOOLS,
        allowed_tools=TOOLS,
        permission_mode="dontAsk",
        setting_sources=[],
        strict_mcp_config=True,
        mcp_servers={},
        extra_args={"no-session-persistence": None},
        env={
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{port}",
            "ANTHROPIC_API_KEY": "relay-placeholder",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            # Without MCP there is nothing to defer; otherwise the CLI adds a placeholder tool.
            "ENABLE_TOOL_SEARCH": "false",
        },
    )
    record = {
        "provider": "anthropic",
        "model": request["model"],
        "requested_alias": request["alias"],
        "init_model": None,
        "canonical_models": [],
        "session_id": None,
        "num_turns": None,
        "total_cost_usd": None,
        "subtype": "no_result",
        "terminal_reason": "failed",
        "is_error": True,
        "last_text": "",
    }
    try:
        with fail_after(request["timeout"]):
            async for message in query(prompt=request["prompt"], options=options):
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    record["init_model"] = message.data.get("model")
                    record["session_id"] = message.data.get("session_id")
                elif isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            record["last_text"] = block.text[-4000:]
                elif isinstance(message, ResultMessage):
                    record.update(
                        subtype=message.subtype,
                        is_error=message.is_error,
                        session_id=message.session_id or record["session_id"],
                        num_turns=message.num_turns,
                        total_cost_usd=message.total_cost_usd,
                        canonical_models=list((getattr(message, "model_usage", None) or {}).keys()),
                        terminal_reason=getattr(message, "terminal_reason", None),
                    )
    except TimeoutError:
        record.update(subtype="timeout", terminal_reason="timeout", is_error=True)
    except Exception as exc:
        logger.error("Claude Agent SDK failed (%s)", type(exc).__name__)
        if not record["is_error"] or record["subtype"] == "no_result":
            record.update(subtype="failed", terminal_reason="failed", is_error=True)
    return record


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    Path(os.environ["HOME"]).mkdir(mode=0o700, exist_ok=True)
    request = receive(sys.stdin.buffer)
    patch = b""
    with TemporaryFile() as archive:
        copy_snapshot(request["archive_bytes"], archive)
        unpack(archive, WORK)
        server = local_server(sys.stdout.buffer, sys.stdin.buffer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        result = asyncio.run(invoke(request, server.server_port))
        if result["subtype"] == "success" and not result["is_error"]:
            try:
                artifact = make_patch(archive)
                if artifact is None:
                    result.update(subtype="artifact_too_large", is_error=True)
                else:
                    patch = artifact
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                logger.error("Could not produce a Git artifact (%s)", type(exc).__name__)
                result.update(subtype="artifact_failed", is_error=True)
    logger.info("%s", json.dumps({k: v for k, v in result.items() if k != "last_text"}))
    send(
        sys.stdout.buffer,
        {
            "type": "result",
            **{k: result[k] for k in ("subtype", "is_error", "session_id", "last_text")},
            "patch": encode(patch),
        },
    )
    return 124 if result["subtype"] == "timeout" else int(result["is_error"])


if __name__ == "__main__":
    sys.exit(main())
