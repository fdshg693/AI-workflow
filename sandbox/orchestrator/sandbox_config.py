"""Host-only configuration loader for the sandbox orchestrator."""
import math
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent

@dataclass(frozen=True)
class Config:
    github_app_id: str
    github_app_private_key_path: str
    github_app_installation_id: str
    anthropic_api_key: str
    image: str
    owner: str
    repo: str
    base_branch: str
    model_alias: str
    model: str
    max_turns: int
    poll_interval_seconds: int
    max_issues_per_cycle: int
    container_memory: str
    container_cpus: str
    container_pids_limit: int
    container_timeout_seconds: int
    agent_timeout_seconds: int
    max_budget_usd: float
    state_db_path: str
    allowed_author_associations: frozenset[str]
    log_level: str
    log_dir: str
    log_retention_days: int


def load_config(path: Path | None = None, *, require_secrets: bool = True) -> Config:
    path = path or ROOT / "config.toml"
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"設定 {path} を読めません: {exc}") from exc

    def value(section, key, env=None):
        override = os.environ.get(env, "").strip() if env else ""
        if override:
            return override
        try:
            return data[section][key]
        except (KeyError, TypeError) as exc:
            raise ValueError(f"[{section}].{key} が必要です") from exc

    def string(section, key, env=None):
        v = value(section, key, env)
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"[{section}].{key} は空でない文字列が必要です")
        return v.strip()

    def number(section, key, env=None, *, integer=True):
        v = value(section, key, env)
        try:
            if isinstance(v, bool) or (integer and not isinstance(v, (int, str))):
                raise ValueError()
            n = int(v) if integer else float(v)
            if not math.isfinite(n) or n <= 0:
                raise ValueError()
            return n
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"[{section}].{key} は正の{'整数' if integer else '数値'}が必要です") from exc

    def secret(name):
        v = os.environ.get(name, "").strip()
        if require_secrets and not v:
            raise ValueError(f"{name} が設定されていません（.env または環境変数を確認）")
        return v

    alias = string("models", "default", "SANDBOX_MODEL")
    models = data.get("models")
    providers = data.get("providers")
    if not isinstance(models, dict) or not isinstance(providers, dict):
        raise ValueError("models と providers はテーブルで指定してください")
    entry = models.get(alias)
    if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"].strip():
        raise ValueError(f"モデルエイリアス {alias!r} が未定義、または id が不正です")
    provider = entry.get("provider")
    if not isinstance(provider, str) or provider not in providers or not isinstance(providers[provider], dict):
        raise ValueError(f"モデル {alias!r} の provider が未定義です")
    allowed = value("github", "allowed_author_associations", "SANDBOX_ALLOWED_AUTHOR_ASSOCIATIONS")
    if isinstance(allowed, str):
        allowed = allowed.split(",")
    if not isinstance(allowed, list) or not allowed or any(not isinstance(x, str) or not x.strip() for x in allowed):
        raise ValueError("allowed_author_associations は空でない文字列の配列が必要です")
    allowed = frozenset(x.strip().upper() for x in allowed)
    valid = {"OWNER", "COLLABORATOR", "MEMBER", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE"}
    if not allowed <= valid:
        raise ValueError("allowed_author_associations に未知の値があります")
    agent_timeout = number("limits", "agent_timeout_seconds", "SANDBOX_AGENT_TIMEOUT_SECONDS")
    container_timeout = number("limits", "container_timeout_seconds", "SANDBOX_CONTAINER_TIMEOUT_SECONDS")
    if agent_timeout >= container_timeout:
        raise ValueError("agent_timeout_seconds は container_timeout_seconds より短くしてください")
    level = string("logging", "level", "SANDBOX_LOG_LEVEL").upper()
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError("ログレベルが不正です")
    return Config(
        secret("GITHUB_APP_ID"), secret("GITHUB_APP_PRIVATE_KEY_PATH"), secret("GITHUB_APP_INSTALLATION_ID"), secret("ANTHROPIC_API_KEY"),
        string("container", "image", "SANDBOX_IMAGE"), string("github", "owner", "GITHUB_OWNER"), string("github", "repo", "GITHUB_REPO"), string("github", "base_branch", "SANDBOX_BASE_BRANCH"), alias, entry["id"].strip(),
        number("limits", "max_turns", "SANDBOX_MAX_TURNS"), number("limits", "poll_interval_seconds", "SANDBOX_POLL_INTERVAL_SECONDS"), number("limits", "max_issues_per_cycle", "SANDBOX_MAX_ISSUES_PER_CYCLE"),
        string("container", "memory", "SANDBOX_CONTAINER_MEMORY"), string("container", "cpus", "SANDBOX_CONTAINER_CPUS"), number("container", "pids_limit", "SANDBOX_CONTAINER_PIDS_LIMIT"), container_timeout, agent_timeout,
        number("limits", "max_budget_usd", "SANDBOX_MAX_BUDGET_USD", integer=False), string("paths", "state_db_path", "SANDBOX_STATE_DB_PATH"), allowed, level,
        string("paths", "log_dir", "SANDBOX_LOG_DIR"), number("logging", "retention_days", "SANDBOX_LOG_RETENTION_DAYS"),
    )
