"""依存の向き（使う側 → agentflow、common は cores を import しない）と、コマンドを持たないことのテスト。"""

import ast
import tomllib
from pathlib import Path

PACKAGE = Path(__file__).parent
PYPROJECT = PACKAGE.parents[1] / "pyproject.toml"


def imported_modules(path: Path) -> set[str]:
    """関数の中の遅延 import も含めた、絶対 import のモジュール名。"""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def violations(root: Path, forbidden: str) -> list[str]:
    return [
        f"{path.relative_to(PACKAGE)}: {module}"
        for path in sorted(root.rglob("*.py"))
        if "node_modules" not in path.parts
        for module in sorted(imported_modules(path))
        if module == forbidden or module.startswith(f"{forbidden}.")
    ]


def test_core_does_not_import_workflows():
    """テストも含める。実物のワークフローが要るテストは agentflow-workflows に置く。"""
    assert violations(PACKAGE, "agentflow_workflows") == []


def test_common_does_not_import_cores():
    assert violations(PACKAGE / "common", "agentflow.cores") == []


def test_core_has_no_commands():
    """起動するコマンドとワークフローの一覧は、使う側のパッケージが持つ。"""
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert project.keys().isdisjoint({"scripts", "gui-scripts", "entry-points"})
