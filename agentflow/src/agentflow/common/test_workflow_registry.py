"""entry points からのワークフローの探索・読み込みと、設定の検証とのつながりのテスト。"""

from importlib.metadata import EntryPoint

import pytest

from agentflow.common import workflow_registry
from agentflow.common.config import load_config
from agentflow.common.fake_core import FakeCore
from agentflow.common.registry import Registry
from agentflow.common.workflow_registry import (
    GROUP,
    WorkflowEntry,
    WorkflowLoadError,
    WorkflowSpec,
    discover,
    load_entry,
    load_main,
)

FLOW = WorkflowEntry(f"{__name__}:NOT_CALLABLE", "説明", spec=WorkflowSpec(frozenset({"agent"})))
NOT_CALLABLE = 1
HERE = f"{__name__}:FLOW"
CONFIG = """
[models]
default = "m"
[models.m]
core = "fake"
id = "x"
note = "n"
[workflows.{name}.components.agent]
limits.timeout_seconds = 5
limits.fake = {{ max_turns = 1 }}
"""


def install(monkeypatch, *pairs):
    points = [EntryPoint(name, value, GROUP) for name, value in pairs]
    monkeypatch.setattr(workflow_registry, "entry_points", lambda group: points)


def load(tmp_path, name):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG.format(name=name), encoding="utf-8")
    return load_config(path, registry=Registry(modules={}, cores={"fake": FakeCore(name="fake")}))


def test_discover_sorts_without_importing(monkeypatch):
    install(monkeypatch, ("b", HERE), ("a", "no_such_module_xyz:X"))
    assert list(discover()) == ["a", "b"]


@pytest.mark.parametrize(
    ("pairs", "message"),
    [([("list", HERE)], "予約語"), ([("a", HERE), ("a", "other:X")], "二重に登録")],
)
def test_discover_rejects_invalid_names(monkeypatch, pairs, message):
    install(monkeypatch, *pairs)
    with pytest.raises(WorkflowLoadError, match=message):
        discover()


@pytest.mark.parametrize(
    "value", ["no_such_module_xyz:X", f"{__name__}:MISSING", f"{__name__}:NOT_CALLABLE"]
)
def test_load_entry_wraps_every_failure(value):
    with pytest.raises(WorkflowLoadError, match="'a'"):
        load_entry(EntryPoint("a", value, GROUP))


def test_load_main_requires_a_callable():
    with pytest.raises(TypeError, match="呼び出せません"):
        load_main(FLOW)


def test_config_uses_the_spec_of_an_external_workflow(monkeypatch, tmp_path):
    """別のパッケージのワークフローも、コアを変えずに [workflows.<name>] を書ける。"""
    install(monkeypatch, ("external", HERE))
    config = load(tmp_path, "external")
    assert config.resolve_component("external", "agent").alias == "m"


def test_config_ignores_broken_workflows_it_does_not_mention(monkeypatch, tmp_path):
    install(monkeypatch, ("external", HERE), ("bad", "no_such_module_xyz:X"))
    assert set(load(tmp_path, "external").workflows) == {"external"}
    with pytest.raises(WorkflowLoadError, match="no_such_module_xyz"):
        load(tmp_path, "bad")


def test_config_rejects_unregistered_workflow(monkeypatch, tmp_path):
    install(monkeypatch, ("external", HERE))
    with pytest.raises(ValueError, match=r"workflows\.typo: .*登録済み: external"):
        load(tmp_path, "typo")
