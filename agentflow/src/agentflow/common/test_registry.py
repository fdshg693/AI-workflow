import sys
import types

import pytest

from agentflow.common.fake_core import FakeCore
from agentflow.common.registry import Registry


def test_unknown_core():
    with pytest.raises(KeyError, match="登録済み: なし"):
        Registry(modules={}).get("claude")


def test_lazy_module_import(monkeypatch):
    module = types.ModuleType("fake_core_mod")
    module.CORE = FakeCore(name="x")
    monkeypatch.setitem(sys.modules, "fake_core_mod", module)
    reg = Registry(modules={"x": "fake_core_mod"})
    assert reg.names() == ("x",) and reg.get("x") is module.CORE


def test_module_without_core(monkeypatch):
    monkeypatch.setitem(sys.modules, "broken_mod", types.ModuleType("broken_mod"))
    with pytest.raises(TypeError, match="CORE"):
        Registry(modules={"x": "broken_mod"}).get("x")
