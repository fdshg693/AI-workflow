"""Entry point: run the session server.

    python -m scripts.server.main --host 127.0.0.1 --port 8000

Loads `.env` (so `/run`'s OpenAI client can pick up OPENAI_API_KEY), parses
CLI args, checks `config.toml`, sets up logging, and starts uvicorn against
`app.app`. No wiring beyond that --
request handling lives in `app.py`, session lifecycle in
`session_manager.py`, AI orchestration in `orchestrator.py`.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from scripts.vertical_slice import config

APP_ROOT = Path(__file__).resolve().parents[2]

logger = logging.getLogger("session_server")


def _check_config() -> None:
    """Stop on a broken config.toml. A missing one is only a warning, because
    /snapshot and /command work without it."""
    if not config.CONFIG_PATH.exists():
        logger.warning(
            "%s not found: /run and /sessions/resume fail until it exists (`just env`)",
            config.CONFIG_PATH,
        )
        return
    try:
        config.load_config()
    except config.ConfigError as exc:
        raise SystemExit(f"error: {exc}") from None


def main() -> None:
    # Fixed path (workflow/playwright-app/.env), independent of the cwd.
    load_dotenv(APP_ROOT / ".env")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    # uvicorn's own config covers only its loggers; without this the app's
    # INFO lines (model picked, idle sessions closed) are dropped.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    _check_config()

    uvicorn.run("scripts.server.app:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
