"""minimal_agent を FakeCore で確かめる。実 API は呼ばない。"""

import anyio
import pytest
from agentflow.common.config import load_config
from agentflow.common.fake_core import FakeCore, FakeStep
from agentflow.common.interface import AgentResult
from agentflow.common.registry import Registry
from agentflow_workflows.entries import MINIMAL_AGENT
from agentflow_workflows.minimal_agent import minimal_agent
from agentflow_workflows.minimal_agent.minimal_agent import DEFAULT_PROMPT, main, run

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


@pytest.fixture
def run_main(tmp_path, monkeypatch):
    def invoke(step, *options):
        config, _ = setup(tmp_path, [step])
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(minimal_agent, "load_config_or_exit", lambda *a, **kw: config)
        monkeypatch.setattr(minimal_agent, "check_core_dependencies", lambda *a: None)
        return main(["hi", "--config", "config.toml", "--log-dir", "logs", *options])

    return invoke


ANSWER = FakeStep(
    events=[("text", "読みます"), ("tool", "Read")],
    result=AgentResult(status="success", text="答え"),
)


def test_show_final_leaves_only_the_answer_on_stdout(run_main, capsys):
    assert run_main(ANSWER, "--show", "final") == 0
    out, err = capsys.readouterr()
    assert out == "答え\n"
    assert err.startswith("設定: ")


def test_default_show_prints_the_progress(run_main, capsys):
    assert run_main(ANSWER) == 0
    assert capsys.readouterr().out == "  agent: 読みます\n  [tool] Read\n"


def test_show_results_adds_only_the_result_lines(run_main, capsys):
    def act(request):
        request.emit("tool", "Read", input={"path": "a"})
        request.emit("tool_result", "Read", output="1 行目\n2 行目", is_error=False)

    lines = {}
    for show in ("tools", "results"):
        assert run_main(FakeStep(action=act), "--show", show) == 0
        lines[show] = capsys.readouterr().out.splitlines()
    assert lines["tools"] == ['  [tool] Read {"path": "a"}']
    assert lines["results"] == [*lines["tools"], "  [tool_result] Read: 1 行目 2 行目"]


def test_failure_is_reported_on_stderr(run_main, capsys):
    failed = FakeStep(result=AgentResult(status="failed", terminal_reason="error"))
    assert run_main(failed, "--show", "final") == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "status=failed reason=error" in err
