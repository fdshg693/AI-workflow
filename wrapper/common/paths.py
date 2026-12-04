"""wrapper/ 基準のパス。"""

from pathlib import Path

WRAPPER_ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = WRAPPER_ROOT / "config.toml"
LOG_FILE = WRAPPER_ROOT / "logs" / "agent.jsonl"
ENV_FILE = WRAPPER_ROOT / ".env"
