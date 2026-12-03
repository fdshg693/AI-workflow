"""GitHub Copilot CLI（`copilot` コマンド）を `-p` の非対話モードで子プロセスとして 1 回起動する。

SDK コア（cores/copilot）と違い、extra を要らず、手元に入っている `copilot` とその認証を使う。
ユーザーの `~/.copilot` は使わず、専用の `COPILOT_HOME`（HOME_DIR）で動かす。
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from urllib.parse import urlsplit

from common.interface import AgentRequest, AgentResult, Core, CoreCapabilities
from common.paths import ENV_FILE, WRAPPER_ROOT
from common.validate import Checker

INSTALL_HINT = (
    "GitHub Copilot CLI を入れてください（`brew install --cask copilot-cli` または "
    "`pnpm add -g @github/copilot`）。別の場所にある場合は [cores.copilot_cli] command にパスを書いてください"
)
# ユーザーの ~/.copilot（MCP・指示・プラグイン・メモリ）から切り離した専用の home。logs/ と同じく gitignore 済み
HOME_DIR = WRAPPER_ROOT / "logs" / "copilot_cli_home"
PROVIDER_TYPES = ("openai", "azure", "anthropic", "google")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class CopilotCliConfig:
    command: str = "copilot"


@dataclass(frozen=True)
class CopilotCliLimits:
    max_turns: int
    max_total_tokens: int


@dataclass(frozen=True)
class CopilotCliProvider:
    """BYOK。CLI の `COPILOT_PROVIDER_*` 環境変数に対応づける（`copilot help providers-env`）。"""

    type: str
    base_url: str
    api_key_env: str | None = None
    wire_api: str | None = None
    azure_api_version: str | None = None

    def env(self) -> dict[str, str]:
        env = {"COPILOT_PROVIDER_TYPE": self.type, "COPILOT_PROVIDER_BASE_URL": self.base_url}
        if self.api_key_env:
            api_key = os.environ.get(self.api_key_env, "").strip()
            if not api_key:
                raise RuntimeError(f"環境変数 {self.api_key_env} を設定してください（{ENV_FILE}）")
            env["COPILOT_PROVIDER_API_KEY"] = api_key
        if self.wire_api:
            env["COPILOT_PROVIDER_WIRE_API"] = self.wire_api
        if self.azure_api_version:
            env["COPILOT_PROVIDER_AZURE_API_VERSION"] = self.azure_api_version
        return env


def resolve_command(command: str) -> str:
    """`copilot` の実体。無ければインストール方法を添えた RuntimeError（Windows の .cmd シムも which で解決する）。"""
    resolved = shutil.which(command)
    if resolved is None:
        raise RuntimeError(f"Copilot CLI が見つかりません: {command!r}。{INSTALL_HINT}")
    return resolved


class CopilotCliCore(Core[CopilotCliConfig, CopilotCliProvider, CopilotCliLimits, None]):
    name = "copilot_cli"
    capabilities = CoreCapabilities(
        can_disable_shell=True,
        protection="pre-deny",
        system_prompt="prepend",
        tool_guidance="ファイルは view / grep / glob で読み取り、書き込みは create / edit を使う。",
    )

    def parse_config(self, raw: dict, checker: Checker, key: str) -> CopilotCliConfig:
        checker.table(raw, key, {"command"})
        if "command" in raw:
            return CopilotCliConfig(command=checker.string(raw["command"], f"{key}.command"))
        return CopilotCliConfig()

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> CopilotCliProvider:
        checker.table(
            raw, key, {"type", "base_url", "wire_api", "api_key_env", "azure_api_version"}
        )
        provider_type = checker.string(raw.get("type"), f"{key}.type")
        if provider_type not in PROVIDER_TYPES:
            checker.fail(f"{key}.type", f"{' / '.join(PROVIDER_TYPES)} のいずれかが必要です")
        base_url = checker.string(raw.get("base_url"), f"{key}.base_url")
        try:
            url = urlsplit(base_url)
            valid_url = (
                url.scheme in {"http", "https"}
                and bool(url.hostname)
                and not any(char.isspace() for char in base_url)
                and url.username is None
                and url.port != 0
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            checker.fail(f"{key}.base_url", "HTTP(S) URL が必要です")
        wire_api = raw.get("wire_api")
        if wire_api is not None and (
            provider_type not in ("openai", "azure") or wire_api not in ("completions", "responses")
        ):
            checker.fail(
                f"{key}.wire_api", "openai / azure の completions または responses が必要です"
            )
        api_key_env = raw.get("api_key_env")
        if api_key_env is not None and (
            not isinstance(api_key_env, str) or not ENV_NAME.fullmatch(api_key_env)
        ):
            checker.fail(f"{key}.api_key_env", "環境変数名が必要です")
        azure_api_version = None
        if "azure_api_version" in raw:
            if provider_type != "azure":
                checker.fail(f"{key}.azure_api_version", "azure プロバイダ専用です")
            azure_api_version = checker.string(raw["azure_api_version"], f"{key}.azure_api_version")
        return CopilotCliProvider(provider_type, base_url, api_key_env, wire_api, azure_api_version)

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> CopilotCliLimits:
        checker.table(raw, key, {"max_turns", "max_total_tokens"})
        return CopilotCliLimits(
            max_turns=int(checker.positive(raw.get("max_turns"), f"{key}.max_turns", True)),
            max_total_tokens=int(
                checker.positive(raw.get("max_total_tokens"), f"{key}.max_total_tokens", True)
            ),
        )

    def parse_options(self, raw: dict, checker: Checker, key: str) -> None:
        checker.table(raw, key, set())

    async def run(self, request: AgentRequest) -> AgentResult:
        config: CopilotCliConfig = request.core_config or CopilotCliConfig()
        resolve_command(config.command)
        raise NotImplementedError("copilot_cli の実行は未実装です")


CORE = CopilotCliCore()
