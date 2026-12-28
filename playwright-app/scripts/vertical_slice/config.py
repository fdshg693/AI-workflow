"""Settings for the CLI runner and the session server.

Models and providers come from `config.toml` next to this app (the committed
sample is `config.example.toml`), and are picked by alias. API keys come from
the environment (`.env`). The session-server guardrails are plain environment
variables.
"""

from __future__ import annotations

import logging
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

APP_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = APP_ROOT / "config.toml"
ENV_PATH = APP_ROOT / ".env"

SECRET_SUFFIXES = ("_key", "_token", "_secret")

DEFAULT_MAX_SESSIONS = 5
DEFAULT_IDLE_SESSION_TIMEOUT_SECONDS = 1800.0

logger = logging.getLogger("vertical_slice")


class ConfigError(RuntimeError):
    """config.toml, the requested model alias, or the API key is unusable."""


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key_env: str


@dataclass(frozen=True)
class Model:
    alias: str
    id: str
    provider: Provider


@dataclass(frozen=True)
class Catalog:
    path: Path
    default: str
    models: dict[str, Model]


@dataclass(frozen=True)
class ResolvedModel:
    """Everything one run needs to call the AI API."""

    id: str
    base_url: str
    api_key: str = field(repr=False)


def load_config(path: Path | None = None) -> Catalog:
    """Read and validate the model catalog. Does not need any API key."""
    path = (path or CONFIG_PATH).resolve()

    def fail(key: str, message: str) -> NoReturn:
        raise ConfigError(f"{path}: {key}: {message}")

    def table(value: Any, key: str, allowed: set[str] | None = None) -> dict:
        if not isinstance(value, dict):
            fail(key, "must be a table")
        if allowed is not None:
            for name in sorted(value.keys() - allowed):
                fail(f"{key}.{name}" if key else name, "unknown key")
        return value

    def string(value: Any, key: str) -> str:
        if not isinstance(value, str) or not value.strip():
            fail(key, "must be a non-empty string")
        return value.strip()

    def reject_secrets(value: Any, key: str) -> None:
        if isinstance(value, dict):
            for name, child in value.items():
                child_key = f"{key}.{name}" if key else name
                if name.lower().endswith(SECRET_SUFFIXES):
                    fail(
                        child_key,
                        "secrets do not belong here; put the value in .env and name the "
                        "variable with api_key_env",
                    )
                reject_secrets(child, child_key)
        elif isinstance(value, list):
            for child in value:
                reject_secrets(child, key)

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"{path} not found. Create it with `just env` (copies config.example.toml)."
        ) from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: cannot read: {exc}") from None

    reject_secrets(data, "")
    table(data, "", {"models", "providers"})

    providers: dict[str, Provider] = {}
    for name, raw in table(data.get("providers"), "providers").items():
        key = f"providers.{name}"
        raw = table(raw, key, {"base_url", "api_key_env"})
        providers[name] = Provider(
            name=name,
            base_url=string(raw.get("base_url"), f"{key}.base_url"),
            api_key_env=string(raw.get("api_key_env"), f"{key}.api_key_env"),
        )

    raw_models = dict(table(data.get("models"), "models"))
    default = string(raw_models.pop("default", None), "models.default")
    models: dict[str, Model] = {}
    for alias, raw in raw_models.items():
        key = f"models.{alias}"
        raw = table(raw, key, {"provider", "id", "note"})
        provider_name = string(raw.get("provider"), f"{key}.provider")
        if provider_name not in providers:
            fail(f"{key}.provider", f"no [providers.{provider_name}]")
        if not isinstance(raw.get("note", ""), str):
            fail(f"{key}.note", "must be a string")
        models[alias] = Model(
            alias=alias, id=string(raw.get("id"), f"{key}.id"), provider=providers[provider_name]
        )
    if default not in models:
        fail("models.default", f"no [models.{default}]")

    return Catalog(path=path, default=default, models=models)


def resolve_model(requested: str | None = None, path: Path | None = None) -> ResolvedModel:
    """Pick the model for one run: `requested` (--model), then AI_MODEL, then
    `models.default` -- all aliases. Reads config.toml on every call, and logs
    what was picked."""
    catalog = load_config(path)
    if requested:
        alias, source = requested, "--model"
    elif os.environ.get("AI_MODEL"):
        alias, source = os.environ["AI_MODEL"], "AI_MODEL"
    else:
        alias, source = catalog.default, "models.default"
    model = catalog.models.get(alias)
    if model is None:
        raise ConfigError(
            f"{source}: unknown model alias {alias!r}. Available aliases in {catalog.path}: "
            f"{', '.join(sorted(catalog.models))}"
        )

    provider = model.provider
    api_key = os.environ.get(provider.api_key_env)
    if not api_key:
        raise ConfigError(
            f"{provider.api_key_env} is not set. Put it in {ENV_PATH} or export it before running."
        )

    # The value is not logged: a proxy URL may carry credentials.
    env_base_url = os.environ.get("OPENAI_BASE_URL")
    if env_base_url and env_base_url.rstrip("/") != provider.base_url.rstrip("/"):
        logger.warning(
            "OPENAI_BASE_URL is ignored: requests go to providers.%s.base_url in %s",
            provider.name,
            catalog.path,
        )
    logger.info("model alias=%s id=%s provider=%s", model.alias, model.id, provider.name)
    return ResolvedModel(id=model.id, base_url=provider.base_url, api_key=api_key)


def get_allowed_domains() -> list[str] | None:
    """Comma-separated ALLOWED_DOMAINS (e.g. "localhost,*.example.com"). Unset
    or empty means unrestricted (None) -- unlike get_max_sessions/
    get_idle_timeout_seconds, this guardrail defaults to off (opt-in), so the
    existing demo stories (scripts/stories/*.yaml) keep working without any
    new environment variable (docs/roadmap/08-safety-guardrails.md decision table).
    """
    raw = os.environ.get("ALLOWED_DOMAINS")
    if not raw or not raw.strip():
        return None
    return [entry.strip().lower() for entry in raw.split(",") if entry.strip()]


def get_max_sessions() -> int:
    return int(os.environ.get("MAX_CONCURRENT_SESSIONS", DEFAULT_MAX_SESSIONS))


def get_idle_timeout_seconds() -> float:
    return float(
        os.environ.get("IDLE_SESSION_TIMEOUT_SECONDS", DEFAULT_IDLE_SESSION_TIMEOUT_SECONDS)
    )
