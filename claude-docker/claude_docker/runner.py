"""Host entry point shared by the CLI and ISSUE worker."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from time import monotonic
from uuid import uuid4

from . import api_relay
from .config import CLEANUP_MARGIN, IMAGE, AgentLimits, api_key
from .protocol import MAX_ARCHIVE, MAX_PATCH, decode, receive, send

logger = logging.getLogger(__name__)


class DockerRunError(RuntimeError):
    pass


@dataclass(frozen=True)
class Result:
    returncode: int
    subtype: str
    session_id: str | None
    last_text: str
    patch: bytes
    log: str

    @property
    def is_error(self) -> bool:
        return self.returncode != 0 or self.subtype != "success"


def docker_command(name: str, timeout: int) -> list[str]:
    # Docker can inject proxy settings from its client config unless explicitly overridden.
    proxies = ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "NO_PROXY", "ALL_PROXY")
    proxy_overrides = [
        item for name in proxies for key in (name, name.lower()) for item in ("--env", f"{key}=")
    ]
    return [
        "docker",
        "run",
        "--rm",
        "--init",
        "--interactive",
        "--pull=never",
        "--name",
        name,
        "--label",
        "workflow=claude-docker",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=10001:10001",
        "--cpus=2",
        "--memory=768m",
        "--memory-swap=768m",
        "--pids-limit=128",
        "--log-driver=none",
        "--tmpfs",
        "/work:rw,nosuid,nodev,noexec,size=384m,uid=10001,gid=10001,mode=0700",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,noexec,size=512m,mode=1777",
        *proxy_overrides,
        IMAGE,
        f"{timeout + 5}s",
        "python",
        "-m",
        "claude_docker.container",
    ]


def archive_command(source: Path, commit: str) -> list[str]:
    """Archive the blobs as committed. With core.autocrlf=true (the Git for Windows default),
    git archive writes CRLF, and the returned patch no longer applies to the commit."""
    config = ["-c", "core.autocrlf=false", "-c", "core.eol=lf"]
    return ["git", "-C", str(source), *config, "archive", "--format=tar", commit]


def _exchange(process: subprocess.Popen, archive, request: dict, key: str, outcome: list) -> None:
    try:
        send(process.stdin, request)
        shutil.copyfileobj(archive, process.stdin)
        process.stdin.flush()
        while True:
            message = receive(process.stdout)
            if message.get("type") == "result":
                outcome.append(message)
                return
            if message.get("type") != "api":
                raise ValueError("Unknown Docker protocol message")
            api_relay.forward(message, process.stdin, key)
    except (EOFError, OSError, ValueError, TypeError, KeyError) as exc:
        outcome.append(exc)


def _remove(name: str, env: dict) -> None:
    try:
        cleanup = subprocess.run(
            ["docker", "rm", "--force", name],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=4,
        )
        if cleanup.returncode and b"No such container" not in cleanup.stderr:
            logger.warning("Docker cleanup could not confirm removal of %s", name)
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("Docker cleanup could not confirm removal of %s", name)


def _result(code: int, outcome: list, log: str) -> Result:
    if code in (124, 137) and (not outcome or not isinstance(outcome[0], dict)):
        return Result(code, "timeout" if code == 124 else "killed", None, "", b"", log)
    if not outcome or not isinstance(outcome[0], dict):
        if code:
            raise DockerRunError(f"Docker exited with code {code}: {log.strip()}")
        raise DockerRunError("Docker returned no valid result")
    message = outcome[0]
    try:
        subtype = message["subtype"]
        session = message["session_id"]
        last_text = message["last_text"]
        error = message["is_error"]
        patch = decode(message["patch"])
        if not (
            isinstance(subtype, str)
            and (session is None or isinstance(session, str))
            and isinstance(last_text, str)
            and type(error) is bool
            and len(patch) <= MAX_PATCH
        ):
            raise ValueError
    except (KeyError, ValueError, TypeError) as exc:
        raise DockerRunError("Docker returned an invalid result") from exc
    status = code or int(error or subtype != "success")
    return Result(status, subtype, session, last_text, patch if not status else b"", log)


def run(
    source: Path,
    *,
    prompt: str,
    alias: str,
    model: str,
    limits: AgentLimits,
    revision: str = "HEAD",
    deadline: float | None = None,
    env_files: Sequence[Path] = (),
) -> Result:
    if not prompt.strip():
        raise ValueError("The prompt must not be empty")
    key = api_key(env_files)
    env = os.environ.copy()
    env.pop("ANTHROPIC_API_KEY", None)
    name = f"claude-docker-{uuid4().hex}"
    with TemporaryFile() as archive, TemporaryFile() as stderr:
        try:
            commit = (
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(source),
                        "rev-parse",
                        "--verify",
                        "--end-of-options",
                        f"{revision}^{{commit}}",
                    ],
                    capture_output=True,
                    check=True,
                    timeout=5,
                )
                .stdout.decode("ascii")
                .strip()
            )
            top = subprocess.run(
                ["git", "-C", str(source), "rev-parse", "--show-prefix"],
                capture_output=True,
                check=True,
                timeout=5,
            ).stdout.strip()
            if top:
                raise DockerRunError("The source must be a Git worktree root")
            subprocess.run(
                archive_command(source, commit),
                stdout=archive,
                stderr=stderr,
                check=True,
                timeout=15,
            )
            size = archive.tell()
            if not 0 < size <= MAX_ARCHIVE:
                raise DockerRunError("Git snapshot exceeds the size limit")
            archive.seek(0)
            timeout = limits.agent_timeout_seconds
            if deadline is not None:
                timeout = min(timeout, int(deadline - monotonic()) - CLEANUP_MARGIN)
            if timeout <= 0:
                raise DockerRunError("Worker deadline leaves no time to run Docker")
            request = {
                "archive_bytes": size,
                "prompt": prompt,
                "alias": alias,
                "model": model,
                "max_turns": limits.max_turns,
                "max_budget_usd": limits.max_budget_usd,
                "timeout": timeout,
            }
            process = subprocess.Popen(
                docker_command(name, timeout),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise DockerRunError(
                f"Could not prepare snapshot or start Docker ({type(exc).__name__})"
            ) from exc

        outcome: list = []
        exchange = threading.Thread(
            target=_exchange,
            args=(process, archive, request, key, outcome),
            daemon=True,
        )
        exchange.start()
        try:
            code = process.wait(timeout=timeout + 12)
        except subprocess.TimeoutExpired:
            code = 124
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            _remove(name, env)
            exchange.join(timeout=1)
            if not exchange.is_alive():
                process.stdin.close()
                process.stdout.close()
        stderr.seek(0)
        log = stderr.read(512 * 1024).decode("utf-8", errors="replace").replace(key, "[redacted]")
        return _result(code, outcome, log)
