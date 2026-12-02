"""UDF (User-Defined Function) registry for Agent Actions."""

import hashlib
import inspect
import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from agent_actions.config.types import Granularity
from agent_actions.errors import DuplicateFunctionError, FunctionNotFoundError
from agent_actions.record.tracking import is_input_position


class FileUDFResult:
    """Explicit provenance for N→M FILE tools.

    Tools return business data only.  The framework handles all metadata
    propagation (``source_guid``, lineage, ``node_id``) automatically —
    tools never need to think about it.

    Each output must declare ``source_index`` (which input produced it)
    and ``data`` (the business fields).
    """

    def __init__(self, outputs: list[dict[str, Any]]):
        for i, out in enumerate(outputs):
            if not isinstance(out, dict):
                raise ValueError(f"FileUDFResult output[{i}] must be a dict")
            if "source_index" not in out:
                raise ValueError(
                    f"FileUDFResult output[{i}] missing 'source_index'. "
                    f"Every output must declare which input produced it. "
                    f"Use None for synthetic records (aggregations, dedup results)."
                )
            src = out["source_index"]
            if src is not None and not isinstance(src, (int, list)):
                raise ValueError(
                    f"FileUDFResult output[{i}] source_index must be int, list[int], or None. "
                    f"Got {type(src).__name__}."
                )
            # Refused rather than read as None: a contributor list that came out empty is
            # as likely a filter that dropped everything as a row meant to be invented.
            if isinstance(src, list) and not src:
                raise ValueError(
                    f"FileUDFResult output[{i}] source_index is an empty list. "
                    f"Use None to declare that no single input produced this row, "
                    f"or list the inputs that contributed to it."
                )
            # Refused where the tool wrote it: only the tool knows which input it meant.
            # One past the end is still accepted — the tool may not know the count — but
            # a parent that does not resolve fails rather than being invented.
            if src is None:
                elements: list[tuple[str, Any]] = []
            elif isinstance(src, list):
                elements = [(f"[{j}]", element) for j, element in enumerate(src)]
            else:
                elements = [("", src)]
            for where, element in elements:
                if not is_input_position(element):
                    raise ValueError(
                        f"FileUDFResult output[{i}] source_index{where} must be a "
                        f"non-negative int naming an input position. Got {element!r}. "
                        f"Use source_index=None for a row no single input produced."
                    )
            if "data" not in out or not isinstance(out["data"], dict):
                raise ValueError(
                    f"FileUDFResult output[{i}] missing 'data' dict. "
                    f"Every output must have a 'data' dict with business fields."
                )
        self.outputs = outputs


logger = logging.getLogger(__name__)


def _source_digest(source_file: str) -> str | None:
    """A digest of the file a UDF was loaded from, as it is when the UDF registers."""
    try:
        return hashlib.sha256(Path(source_file).read_bytes()).hexdigest()[:16]
    except OSError:
        logger.debug("No source digest for %s", source_file, exc_info=True)
        return None


# Thread safety
_registry_lock = threading.RLock()

# Process-wide registry with cached compiled schemas.
# Assumes one workflow per process; concurrent workflows would share state.
UDF_REGISTRY: dict[str, dict[str, Any]] = {}

# Track which module names contributed UDFs (for sys.modules cleanup on clear)
_registered_modules: set[str] = set()

# Names of the check tools agac ships, registered beside the project's tools.
_shipped_tools: set[str] = set()

# Tool files discovery skipped because they failed to import: file -> error.
_skipped_tool_files: dict[str, str] = {}


def record_skipped_tool_files(files: dict[str, str]) -> None:
    with _registry_lock:
        _skipped_tool_files.update(files)


def user_udfs() -> dict[str, dict[str, Any]]:
    """The registered tools of the project: the registry without the check tools agac ships."""
    return {name: meta for name, meta in UDF_REGISTRY.items() if name not in _shipped_tools}


def _not_found(func_name: str) -> FunctionNotFoundError:
    available = sorted(meta["name"] for meta in user_udfs().values())
    context: dict[str, Any] = {"function_name": func_name, "available_functions": available}
    message = f"Function '{func_name}' not found"
    if _skipped_tool_files:
        context["skipped_tool_files"] = dict(_skipped_tool_files)
        message += ". These tool files failed to import and were skipped: " + "; ".join(
            f"{file} ({error})" for file, error in sorted(_skipped_tool_files.items())
        )
    return FunctionNotFoundError(message, context=context)


def udf_tool(
    func: Callable | None = None,
    *,
    granularity: Granularity = Granularity.RECORD,
) -> Callable:
    """Decorator to register a UDF with optional granularity (RECORD or FILE)."""

    def decorator(f: Callable) -> Callable:
        with _registry_lock:
            func_name_lower = f.__name__.lower()

            if func_name_lower in UDF_REGISTRY:
                existing = UDF_REGISTRY[func_name_lower]
                try:
                    new_file = inspect.getfile(f)
                except TypeError:
                    new_file = f"<builtin:{f.__module__}>"
                if existing["file"] == new_file:
                    return cast(Callable, existing["function"])
                raise DuplicateFunctionError(
                    function_name=f.__name__,
                    existing_location=f"{existing['module']}.{existing['name']}",
                    existing_file=existing["file"],
                    new_location=f"{f.__module__}.{f.__name__}",
                    new_file=new_file,
                )

            try:
                source_file = inspect.getfile(f)
            except TypeError:
                source_file = f"<builtin:{f.__module__}>"

            UDF_REGISTRY[func_name_lower] = {
                "function": f,
                "module": f.__module__,
                "name": f.__name__,
                "file": source_file,
                "source_digest": _source_digest(source_file),
                "docstring": f.__doc__,
                "signature": inspect.signature(f),
                "granularity": granularity,
            }
            _registered_modules.add(f.__module__)

        return f

    # Support @udf_tool() with no arguments
    if func is not None:
        # Called as @udf_tool without parentheses
        return decorator(func)
    return decorator


def get_udf(func_name: str) -> Callable:
    """Retrieve a registered UDF by name (case-insensitive).

    Raises:
        FunctionNotFoundError: If function not found in registry.
    """
    with _registry_lock:
        func_name_lower = func_name.lower()
        if func_name_lower not in UDF_REGISTRY:
            raise _not_found(func_name)
        return cast(Callable, UDF_REGISTRY[func_name_lower]["function"])


def get_udf_metadata(func_name: str) -> dict[str, Any]:
    """Get complete UDF metadata (shallow copy to prevent registry mutation).

    Raises:
        FunctionNotFoundError: If function not found.
    """
    with _registry_lock:
        func_name_lower = func_name.lower()
        if func_name_lower not in UDF_REGISTRY:
            raise _not_found(func_name)
        return UDF_REGISTRY[func_name_lower].copy()


def list_udfs() -> list[dict[str, Any]]:
    """List the registered user-defined functions with their metadata; not the shipped checks."""
    with _registry_lock:
        return [
            {
                "name": meta["name"],
                "module": meta["module"],
                "file": meta["file"],
                "docstring": meta["docstring"],
                "signature": str(meta["signature"]),
            }
            for meta in sorted(user_udfs().values(), key=lambda x: x["name"].lower())
        ]


def _register_check_tools() -> None:
    """Register the check tools agac ships under their reserved ``agac.`` names."""
    from agent_actions.utils.udf_management.checks import CHECK_TOOLS

    for name, function in CHECK_TOOLS.items():
        _shipped_tools.add(name)
        source_file = inspect.getfile(function)
        UDF_REGISTRY[name] = {
            "function": function,
            "module": function.__module__,
            "name": name,
            "file": source_file,
            "source_digest": _source_digest(source_file),
            "docstring": function.__doc__,
            "signature": inspect.signature(function),
            "granularity": Granularity.FILE,
        }


def clear_registry() -> None:
    """Clear the UDF registry (testing only, thread-safe); the shipped check tools stay."""
    with _registry_lock:
        UDF_REGISTRY.clear()
        for module_name in _registered_modules:
            sys.modules.pop(module_name, None)
            # Discovery files a tool module under this prefixed name too.
            sys.modules.pop(f"agent_actions._udfs.{module_name}", None)
        _register_check_tools()
        _registered_modules.clear()
        _skipped_tool_files.clear()


_register_check_tools()
