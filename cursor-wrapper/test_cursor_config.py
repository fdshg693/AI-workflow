from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace as NS
import json
import time

import pytest
from cursor_config import Model, Limits, load_config
from main import resolve_model, execute_run

EXAMPLE = Path(__file__).with_name('config.example.toml')


def test_example_and_selection():
    config = load_config(EXAMPLE)
    assert config.select(None, '')[0] == config.default
    assert config.select('', config.default)[0] == config.default
    with pytest.raises(ValueError, match='エイリアス'):
        config.select('unknown', None)


@pytest.mark.parametrize('old,new,key', [
    ('default = "grok"', 'default = "missing"', 'models.default'),
    ('max_turns = 30', 'max_turns = true', 'limits.max_turns'),
    ('max_total_tokens = 200000', 'max_total_tokens = 0', 'limits.max_total_tokens'),
    ('note = "通常のタスク"', 'api_key = "secret"', 'models.grok.api_key'),
    ('max_turns = 30', 'unknown = 1', 'limits.unknown'),
])
def test_invalid_config(tmp_path, old, new, key):
    path = tmp_path / 'config.toml'
    path.write_text(EXAMPLE.read_text().replace(old, new))
    with pytest.raises(ValueError, match=key.replace('.', r'\.')):
        load_config(path)


def test_resolve_variants():
    params = [NS(id='effort', value='medium'), NS(id='fast', value='false')]
    models = [NS(id='model', variants=[NS(params=params)])]
    assert resolve_model(models, Model('model', 'test', {})) == 'model'
    assert resolve_model(models, Model('model', 'test', {'effort': 'medium'})).params == params
    with pytest.raises(RuntimeError, match='variant'):
        resolve_model(models, Model('model', 'test', {'effort': 'high'}))
    with pytest.raises(RuntimeError, match='利用できません'):
        resolve_model(models, Model('missing', 'test', {}))


@dataclass
class Usage:
    total_tokens: int


class Run:
    id = 'run'
    status = 'running'
    usage = None
    def __init__(self, mode):
        self.mode = mode
        self.cancelled = False
    def messages(self):
        if self.mode == 'timeout':
            while not self.cancelled:
                time.sleep(0.005)
        else:
            self.usage = Usage(12)
            yield NS(type='usage')
    def cancel(self):
        self.cancelled = True
        self.status = 'cancelled'
    def wait(self):
        return NS(id=self.id, status=self.status if self.cancelled else 'finished', model=None, usage=self.usage, duration_ms=1)


class Agent:
    agent_id = 'agent'
    def __init__(self, run): self.run = run
    def send(self, prompt): return self.run
    def get_usage(self, **kwargs): raise RuntimeError('unavailable')


@pytest.mark.parametrize('mode,limits,reason', [
    ('turn', Limits(1, 2, 100), 'max_turns'),
    ('token', Limits(10, 2, 10), 'max_total_tokens'),
    ('timeout', Limits(10, 0.03, 100), 'timeout'),
])
def test_limits_cancel_and_log(tmp_path, monkeypatch, mode, limits, reason):
    import main
    monkeypatch.setattr(main, '__file__', str(tmp_path / 'main.py'))
    run = Run(mode)
    with pytest.raises(RuntimeError, match=reason):
        execute_run(Agent(run), 'prompt', 'alias', 'id', limits, 'planner')
    assert run.cancelled
    record = json.loads((tmp_path / 'logs/agent.jsonl').read_text())
    assert record['termination_reason'] == reason
    assert record['billed_usage'] is None
    assert record['run_id'] == 'run'


def test_success_log_preserves_missing_usage(tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(main, '__file__', str(tmp_path / 'main.py'))
    run = Run('timeout')
    run.messages = lambda: iter(())
    result = execute_run(Agent(run), 'prompt', 'alias', 'id', Limits(10, 2, 100), 'executor')
    assert result.status == 'finished'
    record = json.loads((tmp_path / 'logs/agent.jsonl').read_text())
    assert record['usage'] is None
    assert record['termination_reason'] is None


def test_stream_error_cancels_and_logs(tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(main, '__file__', str(tmp_path / 'main.py'))
    run = Run('turn')
    def broken():
        raise RuntimeError('stream failed')
        yield
    run.messages = broken
    with pytest.raises(RuntimeError, match='stream failed'):
        execute_run(Agent(run), 'prompt', 'alias', 'id', Limits(10, 2, 100), 'planner')
    assert run.cancelled
    record = json.loads((tmp_path / 'logs/agent.jsonl').read_text())
    assert record['termination_reason'] == 'stream_error'
