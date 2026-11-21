import tempfile
import unittest
from pathlib import Path

from codex_config import load_config

EXAMPLE = Path(__file__).with_name("config.example.toml")

class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.original = EXAMPLE.read_text(encoding="utf-8")

    def check_invalid(self, text, key):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, key):
                load_config(path)

    def test_example_and_alias(self):
        config = load_config(EXAMPLE)
        alias, model = config.resolve(None)
        self.assertEqual(alias, config.default)
        self.assertTrue(model.id)
        with self.assertRaises(ValueError):
            config.resolve("missing")

    def test_invalid_default(self):
        self.check_invalid(self.original.replace('default = "standard"', 'default = "missing"'), "models.default")

    def test_invalid_limits(self):
        for value in ("0", "true", "inf", '"3"'):
            with self.subTest(value=value):
                self.check_invalid(self.original.replace("max_items = 30", f"max_items = {value}"), "limits.max_items")
        self.check_invalid(self.original.replace("timeout_seconds = 1800", "timeout_seconds = nan"), "limits.timeout_seconds")

    def test_unknown_and_secrets(self):
        self.check_invalid(self.original + '\nunknown = 1\n', "limits.unknown")
        self.check_invalid(self.original + '\napi_key = "secret"\n', "limits.api_key")

    def test_duplicate_id(self):
        self.check_invalid(self.original + '\n[models.other]\nid = "gpt-5.6-luna"\nnote = "other"\n', "models.other.id")

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(FileNotFoundError, "config.example.toml"):
                load_config(Path(directory) / "missing.toml")

if __name__ == "__main__":
    unittest.main()
