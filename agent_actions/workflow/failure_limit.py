"""The failure limit: a run stops when too many checked records of one action are bad."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_actions.config.schema import FailureLimitConfig
from agent_actions.errors import AgentActionsError
from agent_actions.storage.disposition_counts import action_record_counts

# The counts of records the action answered. Unprocessed, guard-skipped, filtered, skipped
# and deferred records got no answer of the action, so they are not checked.
CHECKED_COUNTS = ("success", "failed_checks", "failed", "exhausted", "passthrough")


@dataclass(frozen=True)
class FailureLimitBreach:
    """An action whose share of bad records is above its ``failure_limit.max_share``."""

    action: str
    bad: int
    checked: int
    counted: tuple[str, ...]
    max_share: float

    def message(self) -> str:
        return f"Run stopped by the failure limit of '{self.action}': {self.share()}."

    def share(self) -> str:
        return (
            f"{self.bad} of its {self.checked} checked records are "
            f"{' or '.join(self.counted)} ({self.bad / self.checked:.1%}), above max_share "
            f"{self.max_share:g} ({self.max_share:.1%})"
        )


class FailureLimitRefusal(AgentActionsError):
    """A ``--rerun`` refused before it changed anything: a kept action is over its limit."""


def breach(
    action: str, counts: dict[str, int], limit: FailureLimitConfig
) -> FailureLimitBreach | None:
    """The breach *counts* make of *limit*, or None while the action is within it."""
    checked = sum(counts.get(name, 0) for name in CHECKED_COUNTS)
    if checked < limit.min_records:
        return None
    counted = tuple(dict.fromkeys(limit.count))
    bad = sum(counts.get(name, 0) for name in counted)
    if bad / checked <= limit.max_share:
        return None
    return FailureLimitBreach(action, bad, checked, counted, limit.max_share)


def failure_limit_breach(
    backend: Any, action: str, setting: dict[str, Any]
) -> FailureLimitBreach | None:
    """The breach of *action*'s ``failure_limit`` by the dispositions it holds, or None."""
    limit = FailureLimitConfig.model_validate(setting)
    return breach(action, action_record_counts(backend, action), limit)
