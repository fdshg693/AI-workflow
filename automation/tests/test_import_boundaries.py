"""runner がトリガー・アクションを含む他のモジュールに依存しないことを検査する。"""

from __future__ import annotations

import ast
from pathlib import Path

import automation.runner

RUNNER_DIR = Path(automation.runner.__file__).parent


def test_runner_imports_only_itself_and_external_modules() -> None:
    violations = []
    for path in sorted(RUNNER_DIR.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""] if node.level == 0 else []
                if node.level > 1:
                    violations.append(f"{path.name}: from {'.' * node.level}{node.module or ''}")
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                if name.split(".")[0] == "automation" and not name.startswith("automation.runner"):
                    violations.append(f"{path.name}: {name}")
    assert not violations
