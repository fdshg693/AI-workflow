import tempfile
import unittest
from pathlib import Path
from config import load_config, normalize_model, invalid_tasks_model_error

EXAMPLE = Path(__file__).resolve().parents[1] / 'config.example.toml'

class ConfigTest(unittest.TestCase):
    def test_example_and_aliases(self):
        config = load_config(EXAMPLE)
        catalog = config.catalog
        self.assertEqual(catalog.default_id, 'haiku')
        self.assertTrue(catalog.is_allowed('sonnet[1m]'))
        self.assertEqual(catalog.get('haiku').id, 'haiku')
        self.assertIn('`opus`', catalog.prompt_block())
        self.assertEqual(normalize_model(' sonnet ', 'haiku', catalog), ('sonnet', None))
        self.assertIn('id=2', invalid_tasks_model_error([{'id': 2, 'model': 'bad'}], catalog))
        self.assertEqual(config.limits['todo_runner'].max_turns, 15)

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'config.toml'
            with self.assertRaisesRegex(FileNotFoundError, 'cp config.example.toml config.toml') as cm:
                load_config(path)
            self.assertIn(str(path), str(cm.exception))

    def test_invalid_config(self):
        original = EXAMPLE.read_text()
        cases = [
            ('default = "haiku"', 'default = "missing"', 'models.default'),
            ('note = "軽い作業"', 'note = ""', 'models.haiku.note'),
            ('provider = "anthropic"', 'provider = "missing"', 'models.haiku.provider'),
            ('max_turns = 1', 'max_turns = true', 'limits.minimal_agent.max_turns'),
            ('max_budget_usd = 5.0', 'max_budget_usd = 0', 'limits.minimal_agent.max_budget_usd'),
            ('[providers.anthropic]', '[providers.anthropic]\napi_key = "secret"', 'providers.anthropic.api_key'),
            ('role = "simple"', 'role = "simple"\nunknown = 1', 'models.haiku.unknown'),
            ('id = "sonnet"', 'id = "haiku"', 'models.sonnet.id'),
        ]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'config.toml'
            for old, new, key in cases:
                with self.subTest(key=key):
                    path.write_text(original.replace(old, new, 1))
                    with self.assertRaises(ValueError) as cm:
                        load_config(path)
                    self.assertIn(str(path), str(cm.exception))
                    self.assertIn(key, str(cm.exception))
