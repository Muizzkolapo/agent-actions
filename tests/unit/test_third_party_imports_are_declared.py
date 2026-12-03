"""Every third-party package that `agent_actions` imports is declared in pyproject.toml.

A package installed only as another dependency's dependency can vanish when that
dependency changes, and then `agac` fails on import. An import in a ``try`` that handles
ImportError cannot fail so, and is not counted.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


# An extra's driver that is imported under another name than it is distributed under.
_DISTRIBUTION_OF_AN_EXTRA_S_MODULE = {
    "databricks": "databricks-sql-connector",
    "snowflake": "snowflake-connector-python",
}


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _names(requirements: list[str]) -> set[str]:
    return {_normalise(re.split(r"[<>=!~\[;\s]", spec, maxsplit=1)[0]) for spec in requirements}


def _declared() -> set[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = _names(project["dependencies"])
    for extra in project.get("optional-dependencies", {}).values():
        declared |= _names(extra)
    return declared


def _handles_import_error(handler: ast.ExceptHandler) -> bool:
    caught = handler.type
    names = caught.elts if isinstance(caught, ast.Tuple) else [caught]
    return any(
        isinstance(name, ast.Name) and name.id in {"ImportError", "ModuleNotFoundError"}
        for name in names
    )


def _guarded_imports(tree: ast.AST) -> set[int]:
    """Imports in a ``try`` that handles ImportError: a missing package cannot fail them."""
    guarded: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(map(_handles_import_error, node.handlers)):
            for statement in node.body:
                guarded |= {id(inner) for inner in ast.walk(statement)}
    return guarded


def _imported_top_level_modules() -> dict[str, set[str]]:
    imported: dict[str, set[str]] = {}
    for path in (ROOT / "agent_actions").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        guarded = _guarded_imports(tree)
        for node in ast.walk(tree):
            if id(node) in guarded:
                continue
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            for module in modules:
                top = module.split(".")[0]
                if top in sys.stdlib_module_names or top in {"agent_actions", "__future__"}:
                    continue
                imported.setdefault(top, set()).add(str(path.relative_to(ROOT)))
    return imported


def _undeclared() -> dict[str, set[str]]:
    declared = _declared()
    distributions = packages_distributions()
    undeclared = {}
    for module, files in _imported_top_level_modules().items():
        # A module of an optional extra that is not installed maps to no distribution.
        owners = {_normalise(d) for d in distributions.get(module, [])} or {
            _DISTRIBUTION_OF_AN_EXTRA_S_MODULE.get(module, _normalise(module))
        }
        if not owners & declared:
            undeclared[module] = files
    return undeclared


def test_httpx_is_declared():
    assert "httpx" in _declared()


def test_click_and_werkzeug_are_declared():
    assert {"click", "werkzeug"} <= _declared()


def test_no_undeclared_third_party_import():
    assert _undeclared() == {}


def test_an_import_guarded_against_import_error_is_not_counted():
    tree = ast.parse(
        "try:\n    import optional_pkg\nexcept ImportError:\n    pass\n"
        "try:\n    import other_pkg\nexcept (ValueError, ModuleNotFoundError):\n    pass\n"
        "try:\n    import needed_pkg\nexcept ValueError:\n    pass\n"
    )
    guarded = _guarded_imports(tree)

    imports = [node for node in ast.walk(tree) if isinstance(node, ast.Import)]
    assert [node.names[0].name for node in imports if id(node) in guarded] == [
        "optional_pkg",
        "other_pkg",
    ]
