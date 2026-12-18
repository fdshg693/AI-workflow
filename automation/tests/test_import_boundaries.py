"""runner とトリガーの import の向きを AST で検査する。

- ``automation.runner`` は automation の他のモジュールを import しない。
- ``automation.triggers.<name>`` は ``automation.runner`` と自分自身だけを import する。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import automation

PACKAGE_DIR = Path(automation.__file__).parent
TRIGGERS = sorted(
    path.name for path in (PACKAGE_DIR / "triggers").iterdir() if (path / "__init__.py").exists()
)


def _module_name(path: Path) -> str:
    parts = path.relative_to(PACKAGE_DIR.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imported_modules(path: Path) -> list[str]:
    """``path`` が import する automation 配下のモジュール名を、相対 import も絶対名にして返す。"""
    package = _module_name(path)
    if path.name != "__init__.py":
        package = package.rpartition(".")[0]
    modules = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1])
            else:
                base = ""
            if node.module:
                modules.append(f"{base}.{node.module}" if base else node.module)
            else:
                modules.extend(f"{base}.{alias.name}" for alias in node.names)
    return [name for name in modules if name.split(".")[0] == "automation"]


def _violations(directory: Path, allowed: tuple[str, ...]) -> list[str]:
    violations = []
    for path in sorted(directory.rglob("*.py")):
        violations.extend(
            f"{path.relative_to(PACKAGE_DIR)}: {name}"
            for name in _imported_modules(path)
            if not any(name == prefix or name.startswith(prefix + ".") for prefix in allowed)
        )
    return violations


def test_runner_imports_only_itself() -> None:
    assert not _violations(PACKAGE_DIR / "runner", ("automation.runner",))


def test_triggers_exist() -> None:
    assert "timer" in TRIGGERS


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_trigger_imports_only_runner_and_itself(trigger: str) -> None:
    allowed = ("automation.runner", f"automation.triggers.{trigger}")
    assert not _violations(PACKAGE_DIR / "triggers" / trigger, allowed)


def test_relative_imports_are_resolved() -> None:
    path = PACKAGE_DIR / "triggers" / "timer" / "backends" / "launchd.py"
    modules = _imported_modules(path)
    assert "automation.triggers.timer.config" in modules  # from ..config import …
    assert "automation.triggers.timer.backends.Change" in modules  # from . import Change
