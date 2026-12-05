"""Metrics a project adds to ``agac traces --stats`` with ``@compare_metric``.

agac pairs the records and runs the statistics; the function only scores one record. It
gets ``{"answer": ..., "context": ...}``, the parsed answer and the observed inputs of
the trace, and must be pure: it calls no model, so it costs nothing and gives the same
value every time.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

KINDS = ("boolean", "label", "number", "text")
DIRECTIONS = ("higher_is_better", "lower_is_better", "none")
PREFIX = "metric."

Measure = Callable[[dict[str, Any]], Any]


@dataclass(frozen=True)
class UserMetric:
    name: str
    kind: str
    description: str
    direction: str
    measure: Measure
    source: str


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

    def decorate(fn: Measure) -> Measure:
        metric = name or fn.__name__
        try:
            source = f"{inspect.getfile(fn)}:{fn.__qualname__}"
        except TypeError:
            source = f"{fn.__module__}.{fn.__qualname__}"
        held = _REGISTRY.get(metric)
        if held is not None and held.source != source:
            raise ValueError(
                f"compare_metric '{metric}' is defined twice: {held.source} and {source}"
            )
        _REGISTRY[metric] = UserMetric(metric, kind, description.strip(), direction, fn, source)
        return fn

    return decorate


def registered() -> dict[str, UserMetric]:
    """The metrics registered so far, by their full name (``metric.<name>``)."""
    return {f"{PREFIX}{name}": metric for name, metric in _REGISTRY.items()}
