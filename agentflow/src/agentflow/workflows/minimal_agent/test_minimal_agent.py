"""minimal_agent を FakeCore で確かめる。実 API は呼ばない。"""

import anyio
from agentflow.common.config import load_config
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentResult
from agentflow.common.registry import Registry
from agentflow_workflows.entries import MINIMAL_AGENT
from agentflow.workflows.minimal_agent.minimal_agent import DEFAULT_PROMPT, run

CONFIG = """
[models]
default = "m"
[models.m]
core = "fake"
id = "fake-model"
note = "テスト"
[workflows.minimal_agent.components.agent]
limits.timeout_seconds = 5
limits.fake = { max_turns = 1 }
"""


def setup(tmp_path, steps):
    core = FakeCore(steps)
    path = tmp_path / "config.toml"
    path.write_text(CONFIG, encoding="utf-8")
    config = load_config(
        path,
        registry=Registry(modules={}, cores={"fake": core}),
        workflows={"minimal_agent": MINIMAL_AGENT.spec},
    )
    return config, core


def go(config, tmp_path, **kw):
    return anyio.run(
        lambda: run(
            config, workdir=tmp_path, on_event=None, log_file=tmp_path / "agent.jsonl", **kw
        )
    )


def test_success(tmp_path):
    config, core = setup(tmp_path, [FakeStep()])
    assert go(config, tmp_path) == 0
    req = core.requests[0]
    assert (req.prompt, req.access, req.system_prompt, req.limits) == (
        DEFAULT_PROMPT,
        "read-only",
        None,
        {"max_turns": 1},
    )


def test_failure(tmp_path):
    config, core = setup(tmp_path, [FakeStep(result=AgentResult(status="limit_exceeded"))])
    assert go(config, tmp_path, prompt="hi") == 1
