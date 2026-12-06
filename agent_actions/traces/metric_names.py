"""How a person names a metric of ``agac traces --stats``; light, so config code can use it."""

from __future__ import annotations

METRIC_PREFIXES = ("answer.", "rule.", "field.", "metric.")


def metric_name(name: str) -> str:
    """The full name of a metric as a person writes it: a bare field name is ``field.<name>``."""
    name = name.strip()
    return name if name.startswith(METRIC_PREFIXES) else f"field.{name}"
