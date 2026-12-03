"""``agent_actions.traces`` depends on nothing else in agac, so a store or a CLI can change
around it without changing it."""

import ast
from pathlib import Path

import agent_actions.traces

PACKAGE = Path(agent_actions.traces.__file__).parent


def _agac_imports(path: Path) -> list[str]:
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return [name for name in names if name.split(".")[0] == "agent_actions"]


def test_the_trace_engine_imports_no_other_agac_package():
    outside = {
        f"{path.name}: {name}"
        for path in PACKAGE.rglob("*.py")
        for name in _agac_imports(path)
        if not name.startswith("agent_actions.traces")
    }

    assert not outside
