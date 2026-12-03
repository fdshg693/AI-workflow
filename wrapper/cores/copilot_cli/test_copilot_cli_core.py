"""copilot_cli コアの単体テスト。本物の `copilot` は起動せず、API も呼ばない。"""

from __future__ import annotations

from pathlib import Path

import pytest

from common.validate import Checker
from cores.copilot_cli import CORE
from cores.copilot_cli.core import CopilotCliConfig, CopilotCliLimits, CopilotCliProvider

checker = Checker(Path("config.toml"))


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
