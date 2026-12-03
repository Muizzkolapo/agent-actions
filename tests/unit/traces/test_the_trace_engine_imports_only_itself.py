"""``agent_actions.traces`` depends on nothing else in agac, so a store or a CLI can change
around it without changing it."""

import ast
from pathlib import Path

import agent_actions.traces

PACKAGE = Path(agent_actions.traces.__file__).parent


def _outside_imports(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level > 1:
                found.append(f"{path.name}: {'.' * node.level}{node.module or ''}")
            names = [node.module] if node.module and node.level == 0 else []
        else:
            continue
        found += [
            f"{path.name}: {name}"
            for name in names
            if name.split(".")[0] == "agent_actions"
            and not name.startswith("agent_actions.traces")
        ]
    return found


def test_the_trace_engine_imports_no_other_agac_package():
    assert [found for path in PACKAGE.rglob("*.py") for found in _outside_imports(path)] == []
