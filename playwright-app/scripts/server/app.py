"""FastAPI app: the network-server cut of Step1's CliExecutor boundary.

Keeps one playwright-cli session alive per session_id and exposes the
operations docs/roadmap/02-server-skeleton.md (snapshot/command, human-driven)
and docs/roadmap/03-task-orchestration.md (`/run`, AI-driven) call for.
`/command` passes `command`/`args` straight through to `CliExecutor.execute`
without going through the tool-schema layer in vertical_slice/tools.py.
"""

from __future__ import annotations

import uuid

from fastapi import FastAPI, HTTPException
from openai import OpenAI

from scripts.vertical_slice import config
from scripts.vertical_slice.cli_executor import CliError, DisallowedNavigationError

from . import orchestrator
from .schemas import (
    CommandRequest,
    CommandResponse,
    ResumeRequest,
    ResumeResponse,
    RunResponse,
    SnapshotResponse,
    StartSessionRequest,
    StartSessionResponse,
    StopResponse,
)
from .session_manager import SessionLimitExceededError, SessionManager, SessionNotFoundError

app = FastAPI(title="playwright-app session server")
sessions = SessionManager(
    max_sessions=config.get_max_sessions(),
    idle_timeout_seconds=config.get_idle_timeout_seconds(),
    allowed_domains=config.get_allowed_domains(),
)


def _open_model() -> tuple[str, OpenAI]:
    """Model ID and a new client for one request; the caller closes the client.

    config.toml is read on every call, so a client is never reused across a
    provider change. Nothing here runs at import time: AI-free endpoints
    (/snapshot, /command) work without config.toml or an API key.
    """
    try:
        model = config.resolve_model()
    except config.ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from None
    return model.id, OpenAI(api_key=model.api_key, base_url=model.base_url)


@app.post("/sessions", status_code=201)
def start_session(body: StartSessionRequest) -> StartSessionResponse:
    session_id = uuid.uuid4().hex
    try:
        cli = sessions.create(session_id, story=body.story)
    except SessionLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None
    try:
        open_result = cli.open(body.target_url)
    except DisallowedNavigationError as exc:
        sessions.close(session_id)
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except CliError as exc:
        sessions.close(session_id)
        raise HTTPException(status_code=502, detail=str(exc)) from None
    sessions.set_seed_code(session_id, open_result.generated_code)
    return StartSessionResponse(session_id=session_id)


@app.get("/sessions/{session_id}/snapshot")
def get_snapshot(session_id: str) -> SnapshotResponse:
    cli = _get_cli(session_id)
    try:
        return SnapshotResponse(snapshot=cli.snapshot_text())
    except CliError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.post("/sessions/{session_id}/command")
def run_command(session_id: str, body: CommandRequest) -> CommandResponse:
    cli = _get_cli(session_id)
    try:
        result = cli.execute(body.command, body.args)
    except DisallowedNavigationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except CliError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return CommandResponse(generated_code=result.generated_code, raw_output=result.raw_output)


@app.post("/sessions/{session_id}/run")
def run_session(session_id: str) -> RunResponse:
    cli = _get_cli(session_id)
    story = sessions.get_story(session_id)
    if story is None:
        raise HTTPException(status_code=400, detail=f"session {session_id} has no story to run")

    out_path = f"tests/generated/{story.name}.spec.ts"
    model, client = _open_model()
    with client:
        passed, spec_path, failure_notes, run_id = orchestrator.run_story(
            cli,
            client,
            model,
            story,
            out_path,
            seed_code=sessions.get_seed_code(session_id),
            should_stop=lambda: sessions.is_stop_requested(session_id),
        )
    return RunResponse(
        passed=passed, spec_path=spec_path, failure_notes=failure_notes, run_id=run_id
    )


@app.post("/sessions/resume", status_code=201)
def resume_session(body: ResumeRequest) -> ResumeResponse:
    # Mirrors start_session's create-then-drive shape, but the new session is
    # never navigated: resume_story fast-forwards it from tasks_log itself
    # (docs/roadmap/05-recording-and-resume.md), same as a fresh CliExecutor
    # never having called open() until resume_story does.
    # The model is resolved before create(), so a configuration error leaves no
    # session behind.
    model, client = _open_model()
    with client:
        session_id = uuid.uuid4().hex
        try:
            cli = sessions.create(session_id, story=body.story)
        except SessionLimitExceededError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from None
        story = sessions.get_story(session_id)
        if story is None:
            sessions.close(session_id)
            raise HTTPException(status_code=400, detail="resume requires a story")

        out_path = f"tests/generated/{story.name}.spec.ts"
        try:
            passed, spec_path, failure_notes, run_id = orchestrator.resume_story(
                cli,
                client,
                model,
                story,
                out_path,
                body.tasks_log,
                body.resume_before_step,
                should_stop=lambda: sessions.is_stop_requested(session_id),
            )
        except DisallowedNavigationError as exc:
            sessions.close(session_id)
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except CliError as exc:
            sessions.close(session_id)
            raise HTTPException(status_code=502, detail=str(exc)) from None
        return ResumeResponse(
            session_id=session_id,
            passed=passed,
            spec_path=spec_path,
            failure_notes=failure_notes,
            run_id=run_id,
        )


@app.post("/sessions/{session_id}/stop")
def stop_session(session_id: str) -> StopResponse:
    # Sets the stop flag and returns immediately -- doesn't wait for a
    # running /run or /sessions/resume to observe it (Step7).
    _get_cli(session_id)  # 404s before signaling if the id is unknown
    sessions.request_stop(session_id)
    return StopResponse(session_id=session_id)


@app.delete("/sessions/{session_id}", status_code=204)
def end_session(session_id: str) -> None:
    _get_cli(session_id)  # 404s before closing if the id is unknown
    sessions.close(session_id)


def _get_cli(session_id: str):
    try:
        return sessions.get(session_id)
    except SessionNotFoundError:
        raise HTTPException(status_code=404, detail=f"unknown session_id: {session_id}") from None
