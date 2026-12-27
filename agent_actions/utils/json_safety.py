"""JSON serialisation safety utilities.

Provides sanitisation of Python objects so that ``json.dumps()``
never produces invalid JSON (NaN, Infinity) or raises ``TypeError`` on
non-serialisable types (bytes, sets, datetime).

Applied at serialisation boundaries — just before data is handed to
provider SDKs or written to JSONL files.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any

from agent_actions.utils import deep_json

logger = logging.getLogger(__name__)


def whole_characters(text: str) -> str:
    """The text with each half of a character (a lone surrogate) as U+FFFD, so it is UTF-8."""
    if text.isascii():
        return text
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


HALF_A_CHARACTER = "half a character (a lone surrogate)"


def not_json(value: Any) -> tuple[str, str] | None:
    """Where *value* holds what strict JSON has no form for, and what it is; None without one.

    ``json`` writes and reads half a character, NaN and Infinity (which ``1e400`` becomes).
    No store, database, provider or browser takes them.
    """
    text = deep_json.dumps(value, ensure_ascii=False, default=str)
    if whole_characters(text) == text and "NaN" not in text and "Infinity" not in text:
        return None
    stack: list[tuple[str, Any]] = [("", value)]
    while stack:
        path, held = stack.pop()
        if isinstance(held, str) and whole_characters(held) != held:
            return whole_characters(path), HALF_A_CHARACTER
        if isinstance(held, float) and not math.isfinite(held):
            what = "NaN" if math.isnan(held) else "Infinity or a number above 1.8e308"
            return whole_characters(path), f"{what}, which is no number in JSON"
        if isinstance(held, dict):
            half = [str(key) for key in held if whole_characters(str(key)) != str(key)]
            if half:
                return whole_characters(".".join(filter(None, (path, half[0])))), HALF_A_CHARACTER
            members = [(".".join(filter(None, (path, str(k)))), v) for k, v in held.items()]
            stack.extend(reversed(members))
        elif isinstance(held, (list, tuple)):
            stack.extend((f"{path}[{i}]", v) for i, v in reversed(list(enumerate(held))))
    return None


def ensure_json_safe(obj: Any) -> Any:
    """Convert non-JSON-serialisable types to safe representations, at any nesting depth.

    Handles types that ``json.dumps()`` either rejects (``TypeError``) or
    serialises into tokens that are invalid JSON (``NaN``, ``Infinity``).

    Type conversions:
        * ``float('nan')`` / ``float('inf')`` → ``None``
        * ``bytes`` → UTF-8 decoded ``str``
        * ``set`` / ``frozenset`` → ``list``
        * ``tuple`` → ``list``
        * ``datetime`` / ``date`` → ISO-8601 ``str``
        * Non-string dict keys → ``str(key)``
        * Other non-serialisable objects → ``str(obj)``

    Warnings are logged for NaN/Infinity replacements and unknown-type
    fallbacks so that upstream producers can be fixed. A value nested past the
    interpreter's recursion limit is converted again on an explicit stack, with
    the same result; a container that holds itself raises ``ValueError``.
    """
    try:
        return _convert_recursively(obj)
    except RecursionError:
        return _convert_without_recursion(obj)


def _convert_recursively(obj: Any) -> Any:
    safe, members = _convert(obj)
    if members is None:
        return safe
    if isinstance(safe, dict):
        for key, value in members:
            safe[key] = _convert_recursively(value)
    else:
        for _, value in members:
            safe.append(_convert_recursively(value))
    return safe


def _convert_without_recursion(obj: Any) -> Any:
    root: list[Any] = []
    open_containers: set[int] = set()
    stack: list[tuple[Iterator[tuple[Any, Any]], dict[str, Any] | list[Any], int]] = [
        (iter(((None, obj),)), root, -1)
    ]
    while stack:
        members, target, marker = stack[-1]
        for key, value in members:
            safe, children = _convert(value)
            if isinstance(target, dict):
                target[key] = safe
            else:
                target.append(safe)
            if children is not None:
                if id(value) in open_containers:
                    raise ValueError("Circular reference detected")
                open_containers.add(id(value))
                stack.append((children, safe, id(value)))
                break
        else:
            stack.pop()
            open_containers.discard(marker)
    return root[0]


def _convert(obj: Any) -> tuple[Any, Iterator[tuple[Any, Any]] | None]:
    """A leaf's safe value, or an empty container plus the members still to convert into it."""
    if obj is None or isinstance(obj, (bool, str)):
        # bool before int: bool is a subclass of int in Python
        return obj, None
    if isinstance(obj, int):
        return obj, None
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            logger.warning("Replacing non-finite float %r with null for JSON safety", obj)
            return None, None
        return obj, None
    if isinstance(obj, dict):
        return {}, ((str(k), v) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return [], ((None, item) for item in obj)
    if isinstance(obj, bytes):
        return obj.decode("utf-8", errors="replace"), None
    if isinstance(obj, (set, frozenset)):
        return [], ((None, item) for item in obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat(), None
    logger.warning(
        "Converting non-serialisable type %s to string for JSON safety",
        type(obj).__name__,
    )
    return str(obj), None
