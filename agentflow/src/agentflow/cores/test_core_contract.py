"""全コア共通の契約テスト（common.interface.Core の docstring にある決まりのうち、SDK なしで確かめられるもの）。

コアを足したら CORE_MODULES に足し、依存の区分を 1 つ決めるだけで、このテストが新しいコアにもかかる。
Python の SDK はコアの sdk_module / sdk_extra（SDK_MODULES はそこから作る）、Node のブリッジは NODE_BRIDGES、
子プロセスで起動する CLI のバイナリは CLI_BINARIES。
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import subprocess
import sys
import typing
from pathlib import Path

import pytest

from agentflow.common.config import ModelInfo, Resolved
from agentflow.common.interface import AgentRequest, Core, CoreCapabilities, check_core
from agentflow.common.registry import CORE_MODULES, Registry
from agentflow.common.run import run_agent
from agentflow.common.validate import Checker

PACKAGE = Path(__file__).resolve().parent.parent  # src/agentflow
# コア名 → run() の中で遅延 import する SDK のトップレベルモジュール名（コアの sdk_module が正）
SDK_MODULES = {
    name: core.sdk_module
    for name in sorted(CORE_MODULES)
    if (core := Registry().get(name)).sdk_module is not None
}
# コア名 → SDK が Node 専用で、子プロセスのブリッジ経由で使うコア（値は依存の有無を判定する bridge_client のモジュール）。
# extra の代わりに pnpm のパッケージで依存を入れるので、無いときのエラーには `pnpm install` が入る
NODE_BRIDGES = {
    "cline": "agentflow.cores.cline.bridge_client",
}
# コア名 → 子プロセスとして起動する CLI のバイナリの既定名（`[cores.<name>] command` で変えられる）。
# 依存は extra でも pnpm でもない手元の CLI なので、無いときのエラーにはインストール方法が入る
CLI_BINARIES = {
    "copilot_cli": "copilot",
    "agy": "agy",
}
NAMES = sorted(CORE_MODULES)
checker = Checker(Path("config.toml"))


@pytest.fixture(params=NAMES)
def core(request) -> Core:
    return Registry().get(request.param)


def test_registry_matches_folders():
    folders = {p.name for p in (PACKAGE / "cores").iterdir() if (p / "__init__.py").exists()}
    assert set(CORE_MODULES) == folders
    kinds = (set(SDK_MODULES), set(NODE_BRIDGES), set(CLI_BINARIES))
    assert set().union(*kinds) == folders, (
        "SDK_MODULES・NODE_BRIDGES・CLI_BINARIES のどれかに新しいコアの依存を足してください"
    )
    assert sum(len(k) for k in kinds) == len(folders), "コアは区分のどれか 1 つだけに入れてください"
    assert all(CORE_MODULES[n] == f"agentflow.cores.{n}" for n in NAMES)


def test_attributes(core):
    assert isinstance(core, Core)
    assert isinstance(core.capabilities, CoreCapabilities)
    assert (PACKAGE / "cores" / core.name).is_dir()


@pytest.mark.parametrize("method", ["parse_config", "parse_limits", "parse_options"])
def test_unknown_key_rejected(core, method):
    with pytest.raises(ValueError, match="未知のキーです"):
        getattr(core, method)({"no_such_key_xyz": 1}, checker, "k")


def test_provider_rejects_unknown_key_or_unsupported(core):
    with pytest.raises(ValueError, match=r"config\.toml: k"):
        core.parse_provider({"no_such_key_xyz": 1}, checker, "k")


def test_limits_required(core):
    with pytest.raises(ValueError, match=r"config\.toml: k\."):
        core.parse_limits({}, checker, "k")


def test_empty_config_and_options_accepted(core):
    core.parse_config({}, checker, "k")
    core.parse_options({}, checker, "k")


def test_limits_are_overridable(core):
    """with_limit が差し替えられるよう、parse_limits は dict か dataclass を返す。"""
    base = next(b for b in type(core).__orig_bases__ if typing.get_origin(b) is Core)  # type: ignore[attr-defined]
    limits_type = typing.get_args(base)[2]
    assert limits_type is dict or dataclasses.is_dataclass(limits_type)


@pytest.mark.parametrize("name", sorted(SDK_MODULES))
def test_import_without_sdk(name):
    """SDK が無くてもコアモジュールを import でき、run() は extra 名を添えた RuntimeError にする。"""
    code = f"""
import sys, asyncio
from pathlib import Path
sys.modules[{SDK_MODULES[name]!r}] = None  # import すると ImportError
from agentflow.common.interface import AgentRequest
from agentflow.common.registry import Registry
core = Registry().get({name!r})
req = AgentRequest(prompt="p", system_prompt=None, workdir=Path("."), access="read-only",
                   alias="a", model_id="m", limits=None)
assert core.missing_dependency() == core.sdk_extra, core.missing_dependency()
try:
    asyncio.run(core.run(req))
except RuntimeError as exc:
    assert f"--extra {{core.sdk_extra}}" in str(exc), exc
else:
    raise SystemExit("RuntimeError が出ませんでした")
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_missing_dependency(core, monkeypatch):
    """SDK コアは find_spec で見つからなければ extra 名を返す。ほかのコアは常に None（依存は run() で確かめる）。"""
    import importlib.util

    if core.sdk_module is None:
        assert core.sdk_extra is None
        assert core.missing_dependency() is None
        return
    looked_up = []

    def fake_find_spec(name, *args):
        looked_up.append(name)
        return None

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)
    assert core.missing_dependency() == core.sdk_extra
    assert looked_up == [core.sdk_module]
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *args: object())
    assert core.missing_dependency() is None


@pytest.mark.parametrize("name", sorted(NODE_BRIDGES))
def test_node_core_without_dependencies(name):
    """ブリッジの依存（node_modules）が無くても import でき、run() は `pnpm install` を添えた RuntimeError にする。"""
    code = f"""
import sys, asyncio
from pathlib import Path
import importlib
importlib.import_module({NODE_BRIDGES[name]!r}).SDK_MARKER = Path("/nonexistent/package.json")
from agentflow.common.interface import AgentRequest
from agentflow.common.registry import Registry
core = Registry().get({name!r})
req = AgentRequest(prompt="p", system_prompt=None, workdir=Path("."), access="read-only",
                   alias="a", model_id="m", limits=None)
try:
    asyncio.run(core.run(req))
except RuntimeError as exc:
    assert "pnpm install" in str(exc), exc
else:
    raise SystemExit("RuntimeError が出ませんでした")
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("name", sorted(CLI_BINARIES))
def test_cli_core_without_binary(name, tmp_path):
    """CLI のバイナリが無くても import でき、run() はインストール方法を添えた RuntimeError にする。

    PATH を空のディレクトリだけにし、command にも存在しない名前を入れるので、本物の CLI は決して起動しない
    （起動すると API を呼んでクレジットを使う）。
    """
    code = f"""
import sys, asyncio, os
from pathlib import Path
from agentflow.common.interface import AgentRequest
from agentflow.common.registry import Registry
from agentflow.common.validate import Checker
core = Registry().get({name!r})
missing = core.parse_config({{"command": "no-such-cli-xyz"}}, Checker(Path("c.toml")), "k")
for config in (missing, None):  # None は既定のバイナリ名（PATH が空なので見つからない）
    req = AgentRequest(prompt="p", system_prompt=None, workdir=Path("."), access="read-only",
                       alias="a", model_id="m", limits=None, core_config=config)
    try:
        asyncio.run(core.run(req))
    except RuntimeError as exc:
        assert "インストール" in str(exc) or "入れてください" in str(exc), exc
    else:
        raise SystemExit("RuntimeError が出ませんでした")
"""
    env = {**os.environ, "PATH": str(tmp_path)}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr


# --- 契約そのものの強制（Core の __init_subclass__ / check_core） ---


def test_signature_drift_rejected():
    with pytest.raises(TypeError, match="parse_limits の引数が契約と違います"):

        class Bad(Core[dict, None, dict, dict]):  # noqa: F841
            def parse_limits(self, raw, checker, key, extra): ...


def test_sync_run_rejected():
    with pytest.raises(TypeError, match="async def"):

        class Bad(Core[dict, None, dict, dict]):  # noqa: F841
            def run(self, request: AgentRequest): ...


def test_missing_method_rejected():
    class Partial(Core[dict, None, dict, dict]):
        name = "partial"
        capabilities = CoreCapabilities(
            can_disable_shell=True, protection="post-check", system_prompt="native"
        )

    with pytest.raises(TypeError, match="abstract"):
        Partial()  # type: ignore[abstract]


def test_check_core_rejects_non_core_and_bad_name():
    class Duck:
        name = "duck"

    with pytest.raises(TypeError, match="継承していません"):
        check_core(Duck())
    from agentflow.common.fake_core import FakeCore

    with pytest.raises(TypeError, match="登録名と違います"):
        check_core(FakeCore(name="fake"), "other")
    with pytest.raises(TypeError, match="識別子"):
        check_core(FakeCore(name=""))
    half = FakeCore(name="fake")
    half.sdk_module = "some_sdk"
    with pytest.raises(TypeError, match="sdk_extra"):
        check_core(half)


@pytest.mark.parametrize(
    ("capability", "kw"),
    [("full_access", {"access": "full"}), ("answer_schema", {"answer_schema": {"type": "object"}})],
)
def test_unsupported_request_is_rejected_before_running(core, tmp_path, capability, kw):
    """対応を宣言していないコアは、狭い権限や自由文で黙って動く前に、共通層が止める。"""
    if getattr(core.capabilities, capability):
        pytest.skip("対応しているコア")
    model = ModelInfo(alias="a", core=core.name, id="m", note="n")
    resolved = Resolved(
        workflow="w",
        component="c",
        model=model,
        core=core,
        timeout_seconds=5,
        limits=None,
        options=None,
        core_config=None,
        provider=None,
    )
    kw = {"access": "read-only", **kw}
    with pytest.raises(ValueError, match="対応していません"):
        asyncio.run(
            run_agent(
                resolved,
                prompt="p",
                system_prompt=None,
                workdir=tmp_path,
                log_file=tmp_path / "agent.jsonl",
                **kw,
            )
        )
