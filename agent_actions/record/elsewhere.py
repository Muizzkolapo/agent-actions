"""A record sent to another branch: filtered where it left, not dead below."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent_actions.record.reasons import GUARD_FILTER, SENT_ELSEWHERE

# Internal action keys, written by the renderer: a record this action's guard filters
# went to another branch; records sent elsewhere above this action come back here.
SENDS_ELSEWHERE_KEY = "_sends_elsewhere"
GATHERS_KEY = "_gathers"
# How the guard starts that a loop writes on each later iteration: `NOT (<until>)`.
_LOOP_GUARD = "NOT ("


def loop_guard(until: str) -> str:
    """The condition that runs an iteration for a record: *until* does not hold for it."""
    return f"{_LOOP_GUARD}{until})"


def until_of(guard: str) -> str:
    """The *until* of a condition that :func:`loop_guard` wrote."""
    return guard.removeprefix(_LOOP_GUARD).removesuffix(")")


def sends_elsewhere(config: Mapping[str, Any] | None) -> bool:
    return config is not None and config.get(SENDS_ELSEWHERE_KEY) is True


def runs_again(config: Mapping[str, Any]) -> bool:
    """Whether the guard of this action is the one a loop wrote (:func:`loop_guard`)."""
    guard = config.get("guard")
    clause = guard.get("clause") if isinstance(guard, dict) else None
    return sends_elsewhere(config) and str(clause).startswith(_LOOP_GUARD)


def gathers(config: Mapping[str, Any] | None) -> bool:
    return config is not None and config.get(GATHERS_KEY) is True


def guard_filter_reason(config: Mapping[str, Any] | None) -> str:
    """The reason a record this action's guard filters is recorded with."""
    return SENT_ELSEWHERE if sends_elsewhere(config) else GUARD_FILTER
