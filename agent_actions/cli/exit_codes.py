"""How `agac run` and `agac retry` end: the outcome of the workflow and its exit code."""

from __future__ import annotations

from enum import Enum
from typing import Any

import click

from agent_actions.config import sandbox
from agent_actions.errors import ProviderQuotaStop
from agent_actions.workflow.failure_limit import FailureLimitBreach

EXIT_SUCCESS = 0
EXIT_FAILED = 1
EXIT_RECORD_FAILURES = 3
EXIT_PAUSED = 4
EXIT_QUOTA_STOP = 5
# EX_TEMPFAIL: another command of the workflow holds its run lock, so nothing ran.
EXIT_RUN_IN_PROGRESS = 75


class RunOutcome(str, Enum):
    """What the action statuses say once a run or a retry has stopped."""

    SUCCESS = "success"
    RECORD_FAILURES = "record_failures"
    PAUSED_FOR_BATCH = "paused_for_batch"
    PAUSED = "paused"
    FAILED = "failed"
    QUOTA_STOP = "quota_stop"
    FAILURE_LIMIT = "failure_limit"


EXIT_CODES: dict[RunOutcome, int] = {
    RunOutcome.SUCCESS: EXIT_SUCCESS,
    RunOutcome.RECORD_FAILURES: EXIT_RECORD_FAILURES,
    RunOutcome.PAUSED_FOR_BATCH: EXIT_PAUSED,
    RunOutcome.PAUSED: EXIT_PAUSED,
    RunOutcome.FAILED: EXIT_FAILED,
    RunOutcome.QUOTA_STOP: EXIT_QUOTA_STOP,
    RunOutcome.FAILURE_LIMIT: EXIT_FAILED,
}

# The run history keeps its three statuses; the documentation site reads no other.
TRACKER_STATUSES: dict[RunOutcome, str] = {
    RunOutcome.SUCCESS: "SUCCESS",
    RunOutcome.RECORD_FAILURES: "SUCCESS",
    RunOutcome.PAUSED_FOR_BATCH: "PAUSED",
    RunOutcome.PAUSED: "PAUSED",
    RunOutcome.FAILED: "FAILED",
    # Nothing failed and the next run goes on from where this one stopped.
    RunOutcome.QUOTA_STOP: "PAUSED",
    # Bad records stopped it: the output is not written, as after a failed action.
    RunOutcome.FAILURE_LIMIT: "FAILED",
}


def run_status(state_mgr: Any) -> str:
    """The status the run history keeps for these action statuses: SUCCESS, PAUSED or FAILED.

    An action that completed holding failed or exhausted records is complete, so the
    workflow finished.
    """
    if state_mgr.is_workflow_complete():
        return "SUCCESS"
    if not state_mgr.is_workflow_done():
        return "PAUSED"
    return "FAILED" if state_mgr.has_any_failed() else "SUCCESS"


def classify_outcome(
    state_mgr: Any, execution_order: list[str], workflow: Any = None
) -> RunOutcome:
    """The outcome the action statuses stand for: `run_status`, told apart further.

    A pause is for a batch when an action waits on one, and a finished workflow has
    record failures when an action completed holding a failed or exhausted record.
    A *workflow* that an action's failure limit stopped outranks the statuses.
    """
    if failure_limit_breach_of(workflow) is not None:
        return RunOutcome.FAILURE_LIMIT
    status = run_status(state_mgr)
    if status == "FAILED":
        return RunOutcome.FAILED
    if status == "PAUSED":
        if state_mgr.get_batch_submitted_actions(execution_order):
            return RunOutcome.PAUSED_FOR_BATCH
        return RunOutcome.PAUSED
    if actions_with_record_failures(state_mgr, execution_order):
        return RunOutcome.RECORD_FAILURES
    return RunOutcome.SUCCESS


def failure_limit_breach_of(workflow: Any) -> FailureLimitBreach | None:
    """The failure limit breach that stopped *workflow*'s run, or None."""
    breach = getattr(workflow, "failure_limit_breach", None)
    return breach if isinstance(breach, FailureLimitBreach) else None


def failure_limit_message(breach: FailureLimitBreach, workflow: str) -> str:
    """The breach, and how to read the records, repair them or change the limit."""
    return (
        f"{breach.message()} The actions after it did not run. See the records with "
        f"agac dispositions -w {workflow} -A {breach.action} --quarantined{sandbox.flag()}; "
        f"repair them with agac retry -w {workflow} --from {breach.action}"
        f"{sandbox.run_flags()}, or change "
        f"failure_limit of '{breach.action}'."
    )


def report_quota_stop(stop: ProviderQuotaStop) -> None:
    """Print the stop, unless the run that raised it has shown it already."""
    if not getattr(stop, "_already_displayed", False):
        click.echo(str(stop), err=True)


def actions_with_record_failures(state_mgr: Any, execution_order: list[str]) -> list[str]:
    """The actions that completed holding failed or exhausted records."""
    return [action for action in execution_order if state_mgr.is_completed_with_failures(action)]
