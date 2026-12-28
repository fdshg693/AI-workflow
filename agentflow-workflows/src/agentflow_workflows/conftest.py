"""ワークフロー横断テストの FakeCore の実行環境。"""

import re
from dataclasses import fields
from functools import partial

import anyio
import pytest

from agentflow.common import paths
from agentflow.common.config import load_config
from agentflow.common.fake_core import FakeCore
from agentflow.common.loop import LoopOptions, resolve_loop_options, run_loop
from agentflow.common.registry import Registry
from agentflow_workflows import entries
from agentflow_workflows.plan_runner import plan_runner
from agentflow_workflows.todo_detail_runner import todo_detail_runner
from agentflow_workflows.todo_runner import todo_runner

_MODELS = """
[models]
default = "standard"
[models.standard]
core = "claude"
id = "fake-standard"
note = "既定モデル"
[models.override]
core = "claude"
id = "fake-override"
note = "CLI 指定モデル"
"""
_LOOP_SETTINGS = {"max_iterations": 10, "max_stagnant": 2}


def with_loop_options(config, workflow, kwargs):
    """反復するワークフローの run() に渡す引数。LoopOptions の項目を抜き出して options にまとめる。"""
    names = {f.name for f in fields(LoopOptions)}
    chosen = {name: value for name, value in kwargs.items() if name in names}
    rest = {name: value for name, value in kwargs.items() if name not in names}
    return {**rest, "options": resolve_loop_options(config, workflow, **chosen)}


@pytest.fixture(autouse=True)
def restore_app_dir(monkeypatch):
    """use_app_dir() の登録（プロセスに 1 つ）をテストの後に戻す。"""
    monkeypatch.setattr(paths, "_app_dir", None)


@pytest.fixture
def workdir(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def log_file(tmp_path):
    return tmp_path / "logs" / "agent.jsonl"


_RUN_ID = re.compile(r"\d{8}T\d{6}Z-[a-z_]+-[0-9a-f]{4}")


@pytest.fixture
def capture_stdout(capsys, workdir, log_file):
    """標準出力を読み、workdir・todo.json のパスと、実行記録の run_id・実行ディレクトリを置き換える。"""

    def read():
        stdout = capsys.readouterr().out
        stdout = _RUN_ID.sub("<run_id>", stdout)
        stdout = stdout.replace(str(log_file.parent / "runs" / "<run_id>"), "<run_dir>")
        return stdout.replace(str(workdir / "todo.json"), "<todo.json>").replace(
            str(workdir), "<workdir>"
        )

    return read


@pytest.fixture
def run_workflow(tmp_path, workdir, log_file):
    def invoke(workflow, run, steps, *, config_extra="", **options):
        """config_extra は config.toml の先頭に足す TOML（[git] など）。"""
        spec = getattr(entries, workflow.upper()).spec
        config_lines = [config_extra, _MODELS, f"[workflows.{workflow}]"]
        config_lines.extend(f"{key} = {_LOOP_SETTINGS[key]}" for key in sorted(spec.settings))
        for component in sorted(spec.components):
            config_lines.extend(
                [
                    f"[workflows.{workflow}.components.{component}]",
                    "limits.timeout_seconds = 5",
                    "limits.claude.max_turns = 3",
                ]
            )
        path = tmp_path / "config.toml"
        path.write_text("\n".join(config_lines) + "\n", encoding="utf-8")
        core = FakeCore(steps, name="claude")
        config = load_config(
            path,
            registry=Registry(modules={}, cores={"claude": core}),
            workflows={workflow: spec},
        )
        if spec.settings:  # 反復の上限を持つ = 反復するワークフロー
            options = with_loop_options(config, workflow, options)
        code = anyio.run(lambda: run(config=config, workdir=workdir, log_file=log_file, **options))
        return code, core.requests

    return invoke


@pytest.fixture
def no_sleep(monkeypatch):
    """やり直しの待ち（--wait）を、実際には眠らず、時計だけを進めるものに替える。"""
    now = [0.0]

    async def sleep(seconds):
        now[0] += seconds

    fast = partial(run_loop, clock=lambda: now[0], sleep=sleep)
    for module in (todo_runner, todo_detail_runner, plan_runner):
        monkeypatch.setattr(module, "run_loop", fast)
