"""全コア共通の契約テスト（common.interface.Core の docstring にある決まりのうち、SDK なしで確かめられるもの）。

コアを足したら CORE_MODULES と、SDK_MODULES（Python の SDK）・NODE_BRIDGES（Node のブリッジ）・
CLI_CORES（外部 CLI バイナリ）のいずれかに足すだけで、このテストが新しいコアにもかかる。
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import typing
from pathlib import Path

import pytest

from common.interface import AgentRequest, Core, CoreCapabilities, check_core
from common.registry import CORE_MODULES, Registry
from common.validate import Checker

WRAPPER = Path(__file__).resolve().parent.parent
# コア名 → run() の中で遅延 import する SDK のトップレベルモジュール名
SDK_MODULES = {
    "claude": "claude_agent_sdk",
    "codex": "openai_codex",
    "cursor": "cursor_sdk",
    "copilot": "copilot",
}
# コア名 → SDK が Node 専用で、子プロセスのブリッジ経由で使うコア（値は依存の有無を判定する bridge_client のモジュール）。
# extra の代わりに pnpm のパッケージで依存を入れるので、無いときのエラーには `pnpm install` が入る
NODE_BRIDGES = {
    "cline": "cores.cline.bridge_client",
}
# コア名 → 外部 CLI バイナリを子プロセス実行するコア（値は未導入時のエラーに含まれるべきインストール案内の文字列）。
CLI_CORES = {
    "agy": "https://antigravity.google/docs/install",
}
NAMES = sorted(CORE_MODULES)
checker = Checker(Path("config.toml"))


@pytest.fixture(params=NAMES)
def core(request) -> Core:
    return Registry().get(request.param)


def test_registry_matches_folders():
    folders = {p.name for p in (WRAPPER / "cores").iterdir() if (p / "__init__.py").exists()}
    assert set(CORE_MODULES) == folders
    all_categories = set(SDK_MODULES) | set(NODE_BRIDGES) | set(CLI_CORES)
    assert all_categories == folders, (
        "SDK_MODULES / NODE_BRIDGES / CLI_CORES のいずれかに新しいコアを足してください"
    )
    assert len(SDK_MODULES) + len(NODE_BRIDGES) + len(CLI_CORES) == len(all_categories)
    assert all(CORE_MODULES[n] == f"cores.{n}" for n in NAMES)


def test_attributes(core):
    assert isinstance(core, Core)
    assert isinstance(core.capabilities, CoreCapabilities)
    assert (WRAPPER / "cores" / core.name).is_dir()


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
sys.path.insert(0, {str(WRAPPER)!r})
sys.modules[{SDK_MODULES[name]!r}] = None  # import すると ImportError
from common.interface import AgentRequest
from common.registry import Registry
core = Registry().get({name!r})
req = AgentRequest(prompt="p", system_prompt=None, workdir=Path("."), access="read-only",
                   alias="a", model_id="m", limits=None)
try:
    asyncio.run(core.run(req))
except RuntimeError as exc:
    assert "--extra {name}" in str(exc), exc
else:
    raise SystemExit("RuntimeError が出ませんでした")
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("name", sorted(NODE_BRIDGES))
def test_node_core_without_dependencies(name):
    """ブリッジの依存（node_modules）が無くても import でき、run() は `pnpm install` を添えた RuntimeError にする。"""
    code = f"""
import sys, asyncio
from pathlib import Path
sys.path.insert(0, {str(WRAPPER)!r})
import importlib
importlib.import_module({NODE_BRIDGES[name]!r}).SDK_MARKER = Path("/nonexistent/package.json")
from common.interface import AgentRequest
from common.registry import Registry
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


@pytest.mark.parametrize("name", sorted(CLI_CORES))
def test_cli_core_without_binary(name):
    """外部 CLI バイナリが無くても import でき、run() はインストール案内入りの RuntimeError にする。"""
    code = f"""
import sys, asyncio, shutil
from pathlib import Path
sys.path.insert(0, {str(WRAPPER)!r})
shutil.which = lambda *a, **kw: None
from common.interface import AgentRequest
from common.registry import Registry
core = Registry().get({name!r})
req = AgentRequest(prompt="p", system_prompt=None, workdir=Path("."), access="read-only",
                   alias="a", model_id="m", limits=None)
try:
    asyncio.run(core.run(req))
except RuntimeError as exc:
    assert {CLI_CORES[name]!r} in str(exc), exc
else:
    raise SystemExit("RuntimeError が出ませんでした")
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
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
    from common.fake_core import FakeCore

    with pytest.raises(TypeError, match="登録名と違います"):
        check_core(FakeCore(name="fake"), "other")
    with pytest.raises(TypeError, match="識別子"):
        check_core(FakeCore(name=""))
