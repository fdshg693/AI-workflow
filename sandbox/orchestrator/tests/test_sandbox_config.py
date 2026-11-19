import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sandbox_config import load_config

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"

class ConfigTests(unittest.TestCase):
    def load(self, path=EXAMPLE):
        return load_config(path, require_secrets=False)

    def test_example_and_environment_precedence(self):
        with patch.dict(os.environ, {}, clear=True):
            config = self.load()
            self.assertEqual((config.model_alias, config.model), ("sonnet", "sonnet"))
            with patch.dict(os.environ, {"SANDBOX_MODEL": " ", "SANDBOX_MAX_TURNS": "7", "GITHUB_OWNER": "other"}):
                config = self.load()
                self.assertEqual((config.model, config.max_turns, config.owner), ("sonnet", 7, "other"))

    def test_invalid_overrides_and_missing_secrets(self):
        with patch.dict(os.environ, {}, clear=True):
            for name, value in [("SANDBOX_MODEL", "unknown"), ("SANDBOX_MAX_TURNS", "0"), ("SANDBOX_MAX_BUDGET_USD", "nan"), ("SANDBOX_AGENT_TIMEOUT_SECONDS", "1200"), ("SANDBOX_ALLOWED_AUTHOR_ASSOCIATIONS", "bogus")]:
                with self.subTest(name=name), patch.dict(os.environ, {name: value}):
                    with self.assertRaises(ValueError):
                        self.load()
            with self.assertRaises(ValueError):
                load_config(EXAMPLE)

    def test_alias_resolution_and_bad_toml(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            path = Path(directory) / "config.toml"
            path.write_text(EXAMPLE.read_text().replace('id = "sonnet"', 'id = "resolved-id"'))
            self.assertEqual(self.load(path).model, "resolved-id")
            path.write_text("[broken")
            with self.assertRaises(ValueError):
                self.load(path)
