"""The record counts of an action, under the names ``agac dispositions --json`` prints."""

from typing import Any

from agent_actions.record.reasons import EXPECTATIONS_FAILED, GUARD_SKIP_REASONS, SENT_ELSEWHERE
from agent_actions.storage.backend import (
    DISPOSITION_DEFERRED,
    DISPOSITION_EXHAUSTED,
    DISPOSITION_FAILED,
    DISPOSITION_FILTERED,
    DISPOSITION_PASSTHROUGH,
    DISPOSITION_SKIPPED,
    DISPOSITION_SUCCESS,
    DISPOSITION_UNPROCESSED,
    NODE_LEVEL_RECORD_ID,
)


def sent_elsewhere(row: dict) -> bool:
    """Whether a guard sent the record of *row* to another branch."""
    return row.get("disposition") == DISPOSITION_FILTERED and row.get("reason") == SENT_ELSEWHERE


def record_counts(rows: list[dict]) -> dict[str, int]:
    """Disposition rows under each count name; the counts add up to the rows."""
    held: dict[str, int] = {}
    for row in rows:
        disposition = row.get("disposition", "unknown")
        held[disposition] = held.get(disposition, 0) + 1
    guard_skipped = sum(
        1
        for row in rows
        if row.get("disposition") == DISPOSITION_UNPROCESSED
        and row.get("reason") in GUARD_SKIP_REASONS
    )
    failed_checks = sum(
        1
        for row in rows
        if row.get("disposition") == DISPOSITION_SUCCESS
        and row.get("reason") == EXPECTATIONS_FAILED
    )
    return {
        "success": held.get(DISPOSITION_SUCCESS, 0) - failed_checks,
        "failed_checks": failed_checks,
        "failed": held.get(DISPOSITION_FAILED, 0),
        "exhausted": held.get(DISPOSITION_EXHAUSTED, 0),
        "guard_skipped": guard_skipped,
        "unprocessed": held.get(DISPOSITION_UNPROCESSED, 0) - guard_skipped,
        "passthrough": held.get(DISPOSITION_PASSTHROUGH, 0),
        "filtered": held.get(DISPOSITION_FILTERED, 0),
        "skipped": held.get(DISPOSITION_SKIPPED, 0),
        "deferred": held.get(DISPOSITION_DEFERRED, 0),
    }


def action_record_counts(backend: Any, action: str) -> dict[str, int]:
    """The counts of *action*'s records; its own row and records sent elsewhere are left out."""
    rows = backend.get_disposition(action, snapshots=False)
    return record_counts(
        [
            row
            for row in rows
            if row.get("record_id") != NODE_LEVEL_RECORD_ID and not sent_elsewhere(row)
        ]
    )
