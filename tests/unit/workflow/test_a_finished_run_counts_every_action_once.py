"""Each action a run finishes counts in exactly one `artefact/runs.json` counter.

An action that completed with failed records is recorded ``partial``. No counter counted it,
so the dashboard showed a finished run of 24 actions as 23/24.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from agent_actions.tooling.docs.run_tracker import ActionCompleteConfig, RunTracker
from agent_actions.workflow.executor import ActionExecutor, ExecutorDependencies
from agent_actions.workflow.managers.state import ActionStatus

COUNTERS = ("successful_actions", "partial_actions", "failed_actions", "skipped_actions")

RAN = {
    "extract": ActionStatus.COMPLETED,
    "classify": ActionStatus.COMPLETED_WITH_FAILURES,
    "score": ActionStatus.FAILED,
    "reply": ActionStatus.SKIPPED,
}
KEPT = {"facts": ActionStatus.COMPLETED_WITH_FAILURES}


def _finished_run(tmp_path) -> dict:
    tracker = RunTracker(artefact_dir=tmp_path)
    run_id = tracker.start_workflow_run(
        workflow_id="wf", workflow_name="wf", actions_total=len(RAN) + len(KEPT)
    )
    action_runner = MagicMock()
    action_runner.action_configs = {name: {"kind": "llm"} for name in {**RAN, **KEPT}}
    state_manager = MagicMock()
    state_manager.get_status.side_effect = {**RAN, **KEPT}.__getitem__
    executor = ActionExecutor(
        ExecutorDependencies(
            action_runner=action_runner,
            state_manager=state_manager,
            skip_evaluator=MagicMock(),
            batch_manager=MagicMock(),
            output_manager=MagicMock(),
        )
    )
    executor.run_tracker = tracker
    executor.run_id = run_id

    executor.track_kept(*KEPT)
    for name, status in RAN.items():
        executor._track_action_complete(name, 1.0, status)
    tracker.finalize_workflow_run(run_id=run_id, status="SUCCESS")

    (run,) = json.loads(tracker.runs_file.read_text())["executions"]
    return run


def test_an_action_that_completed_with_failed_records_counts_as_partial(tmp_path):
    run = _finished_run(tmp_path)

    assert run["actions"]["classify"]["status"] == "partial"
    assert run["actions"]["facts"]["status"] == "partial"
    assert run["partial_actions"] == 2
    assert run["successful_actions"] == 1
    assert run["failed_actions"] == 1
    assert run["skipped_actions"] == 1


def test_the_counters_of_a_finished_run_add_up_to_its_actions(tmp_path):
    run = _finished_run(tmp_path)

    assert sum(run[counter] for counter in COUNTERS) == run["total_actions"] == len(run["actions"])


def test_an_action_that_runs_again_in_the_run_counts_once_from_its_last_status(tmp_path):
    """A batch action collected partial runs again when its input changed while it waited."""
    tracker = RunTracker(artefact_dir=tmp_path)
    run_id = tracker.start_workflow_run(workflow_id="wf", workflow_name="wf", actions_total=1)

    for status in ("partial", "success"):
        tracker.record_action_start(
            run_id=run_id, action_name="classify", action_type="llm", action_config={}
        )
        tracker.record_action_complete(
            config=ActionCompleteConfig(
                run_id=run_id, action_name="classify", status=status, duration_seconds=1.0
            )
        )

    (run,) = json.loads(tracker.runs_file.read_text())["executions"]
    assert run["successful_actions"] == 1
    assert run["partial_actions"] == 0
    assert sum(run[counter] for counter in COUNTERS) == run["total_actions"]
