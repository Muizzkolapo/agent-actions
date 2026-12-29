"""UDF discovery and validation."""

import ast
import importlib.util
import logging
import sys
from pathlib import Path
from typing import Any

from agent_actions.errors import DuplicateFunctionError, UDFLoadError, ValidationError
from agent_actions.guards.guard_parser import GuardParser, GuardType
from agent_actions.llm.providers.tools.builtin import BUILTIN_KEY
from agent_actions.traces.user_metrics import DuplicateMetricError
from agent_actions.traces.user_metrics import forget_file as forget_metrics_of
from agent_actions.utils.file_utils import read_python_source
from agent_actions.utils.udf_management.registry import UDF_REGISTRY, get_udf, user_udfs
from agent_actions.utils.udf_management.tooling import interrupted

logger = logging.getLogger(__name__)

# Decorators that register user tool code via import side effect.
_TOOL_DECORATORS = frozenset({"udf_tool", "expectation_check", "compare_metric"})


def _mentions_tool_decorator_bytes(py_file: Path) -> bool:
    """Whether the raw bytes mention a registering decorator, for undecodable files."""
    try:
        raw = py_file.read_bytes()
    except OSError:
        return False
    return any(name.encode("ascii") in raw for name in _TOOL_DECORATORS)


def _declares_tool_decorator(py_file: Path) -> bool:
    """True if the file declares a tool-registering decorated function, without executing it."""
    try:
        source = read_python_source(py_file)
    except OSError as e:
        logger.warning("Skipping %s: cannot read file (%s).", py_file, e)
        return False
    except (ValueError, SyntaxError) as e:
        # Same policy as the unparseable branch below — proving intent keeps
        # the file on the import path so the error names it. Checked in raw
        # bytes because decoding is what failed.
        if _mentions_tool_decorator_bytes(py_file):
            logger.warning(
                "%s declares a tool decorator but cannot be decoded (%s) — "
                "keeping it on the import path so the error is attributed.",
                py_file,
                e,
            )
            return True
        logger.warning(
            "Skipping %s: cannot decode as Python source (%s). If it registers "
            "UDFs they will not be available — fix its encoding declaration or "
            "move it out of the user-code directory.",
            py_file,
            e,
        )
        return False
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        # Unparseable: can't prove intent structurally. A decorator-name mention
        # keeps the file on the import path so its syntax error surfaces loudly.
        return any(name in source for name in _TOOL_DECORATORS)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                name = (
                    target.attr
                    if isinstance(target, ast.Attribute)
                    else getattr(target, "id", None)
                )
                if name in _TOOL_DECORATORS:
                    return True
    return False


def discover_tool_files(tool_dir: Path) -> list[Path]:
    """Discover Python files eligible for UDF registration.

    Searches *tool_dir* recursively for ``*.py`` files, excluding private
    (``_``-prefixed) and test (``test_``-prefixed) modules.  Returns a
    sorted list of paths.
    """
    if not tool_dir.exists() or not tool_dir.is_dir():
        return []
    return sorted(
        f
        for f in tool_dir.rglob("*.py")
        if not f.name.startswith("_") and not f.name.startswith("test_")
    )


def discover_udfs(
    user_code_path: Path, skipped: list[UDFLoadError] | None = None
) -> dict[str, dict[str, Any]]:
    """Discover and register all UDFs in the user code directory; returns the project's tools.

    Only files that declare a tool-registering decorator (``udf_tool``,
    ``expectation_check`` or ``compare_metric``) are imported; other
    ``.py`` files under the tree (helper scripts, notes) are skipped so a
    broken non-UDF file cannot block discovery.

    Raises:
        UDFLoadError: If the user-code directory is missing or invalid
            (``module == UDFLoadError.DISCOVERY_SENTINEL``), if path-to-module
            derivation fails for a discovered file (also routed through the
            sentinel), or if a UDF-declaring file fails to import (module set
            to the failing dotted import name). Given *skipped*, such a file is
            appended to it instead and discovery goes on without the UDFs it
            registered before failing.
        DuplicateFunctionError: If duplicate function names are detected.
    """
    user_code_path = Path(user_code_path)
    if not user_code_path.exists():
        error_context = {"user_code_path": str(user_code_path), "operation": "discover_udfs"}
        raise UDFLoadError(
            module=UDFLoadError.DISCOVERY_SENTINEL,
            file=str(user_code_path),
            error="User code directory not found",
            context=error_context,
        )
    if not user_code_path.is_dir():
        error_context = {"user_code_path": str(user_code_path), "operation": "discover_udfs"}
        raise UDFLoadError(
            module=UDFLoadError.DISCOVERY_SENTINEL,
            file=str(user_code_path),
            error="User code path is not a directory",
            context=error_context,
        )

    python_files = discover_tool_files(user_code_path)

    for py_file in python_files:
        # Own try so relative_to() ValueError doesn't leave module_name
        # unbound for the import-time except block below.
        try:
            relative_path = py_file.relative_to(user_code_path)
            module_name = str(relative_path.with_suffix("")).replace("/", ".").replace("\\", ".")
        except ValueError as e:
            # Discovery-level failure — sentinel, not a per-module import.
            raise UDFLoadError(
                module=UDFLoadError.DISCOVERY_SENTINEL,
                file=str(py_file),
                error=f"Could not derive module name from path: {e}",
                context={"error_type": type(e).__name__},
                cause=e,
            ) from e

        if not _declares_tool_decorator(py_file):
            logger.debug("Skipping %s: no tool-registering decorator declared", py_file)
            continue

        if f"agent_actions._udfs.{module_name}" in sys.modules:
            continue

        try:
            # Keep original module loading logic to preserve exception behavior
            # (DuplicateFunctionError must bubble up directly)
            spec = importlib.util.spec_from_file_location(module_name, py_file)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                sys.modules[f"agent_actions._udfs.{module_name}"] = module
                spec.loader.exec_module(module)

        except (DuplicateFunctionError, DuplicateMetricError):
            raise
        except (Exception, SystemExit) as e:
            if interrupted(e):
                raise
            error_context = {"error_type": type(e).__name__}
            said = f"the file calls sys.exit({e.code!r})" if isinstance(e, SystemExit) else str(e)
            failure = UDFLoadError(
                module=module_name,
                file=str(py_file),
                error=said,
                context=error_context,
                cause=e if isinstance(e, Exception) else None,
            )
            if skipped is None:
                raise failure from e
            _forget_a_broken_file(py_file, module_name)
            skipped.append(failure)

    return user_udfs()


def _forget_a_broken_file(py_file: Path, module_name: str) -> None:
    """Drop what a file that failed partway through its import registered."""
    sys.modules.pop(f"agent_actions._udfs.{module_name}", None)
    for name in [n for n, meta in UDF_REGISTRY.items() if meta.get("file") == str(py_file)]:
        del UDF_REGISTRY[name]
    forget_metrics_of(py_file)


def guard_udf_name(guard: Any) -> str | None:
    """The UDF a guard names, or None for a SQL guard, no guard, or a malformed one.

    Classification is ``GuardParser``'s rather than a second copy of it, which also
    settles what a malformed name means here: it is the structural check's to report,
    and naming it as a missing function would answer the wrong question — a dotted name
    would be met with "did you forget the decorator?" instead of "drop the module
    prefix" (#1191). Both spellings a raw config can hold are covered, since the parser
    reads the condition either way.
    """
    condition = guard.get("condition") if isinstance(guard, dict) else guard
    try:
        parsed = GuardParser.parse(condition)
    except ValidationError:
        return None
    return parsed.expression if parsed.type is GuardType.UDF else None


def validate_udf_references(config: dict[str, Any]) -> None:
    """Validate that every UDF a config references exists in the registry.

    Covers ``impl:`` and a guard's ``udf:`` condition. A guard UDF is caught at run time
    too, but only when the action runs — which is what this command exists to avoid
    (#1191).

    Raises:
        FunctionNotFoundError: If a referenced function is not in the registry.
    """
    references: list[str] = []

    def extract_refs(obj: Any, path: str = "") -> None:
        """Recursively extract every 'impl' value and every guard's UDF name."""
        if isinstance(obj, dict):
            for key, value in obj.items():
                current_path = f"{path}.{key}" if path else key
                if key == "impl" and isinstance(value, str):
                    if BUILTIN_KEY not in obj:
                        references.append(value)
                elif key == "guard" and (name := guard_udf_name(value)):
                    references.append(name)
                else:
                    extract_refs(value, current_path)
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                current_path = f"{path}[{idx}]"
                extract_refs(item, current_path)

    extract_refs(config)
    for reference in references:
        get_udf(reference)
