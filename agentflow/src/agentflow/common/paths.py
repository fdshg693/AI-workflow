"""workflow/agentflow/（pyproject.toml のある場所）基準のパス。"""

from pathlib import Path

# src/agentflow/common/paths.py → parents[3] が workflow/agentflow/
WRAPPER_ROOT = Path(__file__).resolve().parents[3]
CONFIG_FILE = WRAPPER_ROOT / "config.toml"
LOG_FILE = WRAPPER_ROOT / "logs" / "agent.jsonl"
ENV_FILE = WRAPPER_ROOT / ".env"
