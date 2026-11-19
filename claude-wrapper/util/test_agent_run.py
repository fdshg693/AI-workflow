import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from claude_agent_sdk import ResultMessage, SystemMessage
from util.agent_run import run_query
from util.config import Limits, ModelInfo

class AgentRunTest(unittest.TestCase):
    def test_result_and_timeout_are_logged(self):
        async def success(**kwargs):
            yield SystemMessage('init', {'model': 'resolved', 'session_id': 'session'})
            yield ResultMessage(subtype='success', duration_ms=1, duration_api_ms=1,
                is_error=True, num_turns=2, session_id='session', terminal_reason='end_turn',
                total_cost_usd=0.1, model_usage={'canonical': {}})
        async def timeout(**kwargs):
            yield SystemMessage('init', {'model': 'resolved', 'session_id': 'session'})
            await asyncio.sleep(1)
        async def failed(**kwargs):
            yield SystemMessage('init', {'model': 'resolved', 'session_id': 'session'})
            raise RuntimeError('failure')
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'log.jsonl'
            with patch('util.agent_run.LOG_FILE', path):
                model = ModelInfo('alias', 'model-id', 'provider', 'note')
                for factory, expected in [(success, 'failed'), (timeout, 'timeout')]:
                    with patch('util.agent_run.query', factory):
                        self.assertEqual(asyncio.run(run_query('p', None, 'alias', model, Limits(1, .01, 1))), expected)
                with patch('util.agent_run.query', failed), self.assertRaises(RuntimeError):
                    asyncio.run(run_query('p', None, 'alias', model, Limits(1, 1, 1)))
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                self.assertEqual([r['terminal_reason'] for r in rows], ['end_turn', 'timeout', 'failed'])
                self.assertTrue(rows[0]['is_error'])
                self.assertEqual(rows[0]['canonicalModel'], ['canonical'])
                self.assertTrue(all(r['session_id'] == 'session' for r in rows))
