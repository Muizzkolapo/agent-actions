"""Metrics a project adds to ``agac traces --stats`` with ``@compare_metric``.

agac pairs the records and runs the statistics; the function only scores one record. It
gets ``{"answer": ..., "context": ...}``, the parsed answer and the observed inputs of
the trace, and must be pure: it calls no model, so it costs nothing and gives the same
value every time.
"""

from __future__ import annotations

import inspect
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

KINDS = ("boolean", "label", "number", "text")
DIRECTIONS = ("higher_is_better", "lower_is_better", "none")
PREFIX = "metric."
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")

Measure = Callable[[dict[str, Any]], Any]


class DuplicateMetricError(ValueError):
    """Two functions claim one metric name; discovery stops on it, as on a duplicate tool."""


@dataclass(frozen=True)
class UserMetric:
    name: str
    kind: str
    description: str
    direction: str
    measure: Measure
    source: str
    # The resolved file that defines it, so a tools path selects it and a broken file
    # can take it back.
    file: str = ""
    # The file's modification time when it registered: a long-running server keeps the
    # first import of a tool file.
    mtime_ns: int = 0

    def edited(self) -> bool:
        """Whether the file changed on disk after this metric was registered from it."""
        return bool(self.file) and _mtime_ns(self.file) != self.mtime_ns


_REGISTRY: dict[str, UserMetric] = {}


def compare_metric(
    kind: str,
    description: str,
    direction: str = "none",
    name: str | None = None,
) -> Callable[[Measure], Measure]:
    """Register a function as the metric ``metric.<name>`` (the function's name by default).

    An action uses it by naming ``metric.<name>`` in its ``compare: metrics:``. The same
    function decorated again (a module imported twice) is harmless; another function
    under the same name raises.
    """
    if kind not in KINDS:
        raise ValueError(f"compare_metric kind must be one of {', '.join(KINDS)}; got {kind!r}")
    if direction not in DIRECTIONS:
        raise ValueError(
            f"compare_metric direction must be one of {', '.join(DIRECTIONS)}; got {direction!r}"
        )
    if not isinstance(description, str) or not description.strip():
        raise ValueError("compare_metric needs a description: plain words for the table")
    if kind == "label" and direction != "none":
        raise ValueError(
            "compare_metric of kind label takes no direction: a label's shares have no "
            "better or worse way to move"
        )
    if name is not None and not _NAME.fullmatch(name):
        raise ValueError(
            f"compare_metric name {name!r} must be a word of letters, digits, _ and -, "
            f"without the {PREFIX} prefix, which agac adds"
        )

    def decorate(fn: Measure) -> Measure:
        metric = name or fn.__name__
        try:
            file = str(Path(inspect.getfile(fn)).resolve())
        except TypeError:
            file = ""
        # The line tells two lambdas, or two nested functions of one name, apart; a module
        # imported again defines the same function at the same place.
        line = getattr(getattr(fn, "__code__", None), "co_firstlineno", 0)
        source = f"{file or fn.__module__}:{fn.__qualname__}:{line}"
        held = _REGISTRY.get(metric)
        if held is not None and held.source != source:
            raise DuplicateMetricError(
                f"compare_metric '{metric}' is defined twice: {held.source} and {source}"
            )
        _REGISTRY[metric] = UserMetric(
            metric, kind, description.strip(), direction, fn, source, file, _mtime_ns(file)
        )
        return fn

    return decorate


def _mtime_ns(file: str) -> int:
    try:
        return os.stat(file).st_mtime_ns if file else 0
    except OSError:
        return 0


def registered() -> dict[str, UserMetric]:
    """The metrics registered so far, by their full name (``metric.<name>``)."""
    return {f"{PREFIX}{name}": metric for name, metric in _REGISTRY.items()}


def tool_folders(declared: Any, root: Path | None) -> list[Path]:
    """An action's ``tool_path`` (one path or a list) as folders, relative ones under *root*."""
    paths = [declared] if isinstance(declared, str | Path) else list(declared or [])
    base = root or Path.cwd()
    return [base / str(path) for path in paths]


def defined_under(folders: Iterable[Path]) -> dict[str, UserMetric]:
    """The registered metrics whose file is under one of *folders*: one workflow's tools."""
    roots = [Path(folder).resolve() for folder in folders]
    return {
        name: metric
        for name, metric in registered().items()
        if metric.file and any(Path(metric.file).is_relative_to(root) for root in roots)
    }


def forget_file(path: Path) -> None:
    """Drop the metrics a file registered before its import failed."""
    file = str(Path(path).resolve())
    for name in [name for name, metric in _REGISTRY.items() if metric.file == file]:
        del _REGISTRY[name]
