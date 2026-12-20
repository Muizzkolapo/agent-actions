"""`artefact/runs.json` lists every action a run counts.

A run that keeps an action from an earlier run (`--rerun`, `agac retry`, a resumed batch)
did not track it at all, so the dashboard showed 23/24 for a run the CLI reports as 24
completed. An action skipped before its start was recorded (an upstream failure) raised
the run's skipped counter but got no entry, so the run's timeline left it out.
"""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from agent_actions.tooling.docs.run_tracker import (
    KEPT_FROM_EARLIER_RUN,
    ActionCompleteConfig,
    RunTracker,
)
from agent_actions.workflow.coordinator import AgentWorkflow
from agent_actions.workflow.executor import (
    ActionExecutionResult,
    ActionExecutor,
    ExecutionMetrics,
    ExecutorDependencies,
)
from agent_actions.workflow.managers.state import ActionStatus
from agent_actions.workflow.parallel.action_executor import (
    ActionLevelOrchestrator,
    LevelExecutionParams,
)

CONFIGS = {
    "facts": {"kind": "llm", "model_vendor": "openai", "model_name": "gpt-small"},
    "format": {"kind": "tool", "model_name": "format_reply"},
    "approve": {"kind": "hitl"},
}


def _tracker(tmp_path) -> tuple[RunTracker, str]:
    tracker = RunTracker(artefact_dir=tmp_path)
    run_id = tracker.start_workflow_run(workflow_id="wf", workflow_name="wf", actions_total=3)
    return tracker, run_id


def _run(tracker: RunTracker) -> dict:
    (run,) = json.loads(tracker.runs_file.read_text())["executions"]
    return run


def _executor(tracker: RunTracker, run_id: str) -> ActionExecutor:
    action_runner = MagicMock()
    action_runner.action_configs = CONFIGS
    executor = ActionExecutor(
        ExecutorDependencies(
            action_runner=action_runner,
            state_manager=MagicMock(),
            skip_evaluator=MagicMock(),
            batch_manager=MagicMock(),
            output_manager=MagicMock(),
        )
    )
    executor.run_tracker = tracker
    executor.run_id = run_id
    return executor


def test_a_kept_action_is_a_success_that_says_an_earlier_run_completed_it(tmp_path):
    """It names its kind but no model or function: the run called none for it."""
    tracker, run_id = _tracker(tmp_path)
    executor = _executor(tracker, run_id)

    executor.track_kept("facts")
    executor.track_kept("format")

    run = _run(tracker)
    assert run["successful_actions"] == 2
    facts, fmt = run["actions"]["facts"], run["actions"]["format"]
    assert facts["status"] == "success"
    assert facts["skip_reason"] == KEPT_FROM_EARLIER_RUN
    assert facts["duration_seconds"] == 0
    assert facts["type"] == "llm" and fmt["type"] == "tool"
    assert "model" not in facts and "vendor" not in facts and "impl" not in fmt


def test_an_action_kept_twice_in_one_run_counts_once(tmp_path):
    tracker, run_id = _tracker(tmp_path)
    executor = _executor(tracker, run_id)

    executor.track_kept("facts")
    executor.track_kept("facts")

    assert _run(tracker)["successful_actions"] == 1


def test_an_action_the_run_ran_is_not_marked_kept(tmp_path):
    tracker, run_id = _tracker(tmp_path)
    tracker.record_action_start(
        run_id=run_id, action_name="facts", action_type="llm", action_config={}
    )
    tracker.record_action_complete(
        config=ActionCompleteConfig(
            run_id=run_id, action_name="facts", status="success", duration_seconds=2.0
        )
    )

    _executor(tracker, run_id).track_kept("facts")

    run = _run(tracker)
    assert run["successful_actions"] == 1
    assert "skip_reason" not in run["actions"]["facts"]


def test_an_upstream_skip_gets_an_entry_with_its_kind_and_reason(tmp_path):
    tracker, run_id = _tracker(tmp_path)
    executor = _executor(tracker, run_id)

    with patch("agent_actions.workflow.executor.fire_event"):
        executor._handle_dependency_skip(
            "approve", 2, CONFIGS["approve"], datetime.now(), failed_dependency="facts"
        )

    run = _run(tracker)
    assert run["skipped_actions"] == 1
    entry = run["actions"]["approve"]
    assert entry["status"] == "skipped"
    assert entry["type"] == "hitl"
    assert entry["skip_reason"].startswith("Upstream dependency 'facts'")
    assert entry["ended_at"] is not None


def test_the_sequential_path_records_each_action_an_earlier_run_completed():
    wf = object.__new__(AgentWorkflow)
    metadata = MagicMock()
    metadata.execution_order = ["facts", "format"]
    metadata.action_indices = {"facts": 0, "format": 1}
    metadata.action_configs = CONFIGS
    wf.metadata = metadata
    wf.runtime = MagicMock()
    wf.event_logger = MagicMock()
    wf.services = MagicMock()
    core = wf.services.core
    core.action_level_orchestrator.compute_execution_levels.return_value = [["facts", "format"]]
    core.state_manager.is_completed.side_effect = lambda name: name == "facts"
    core.action_executor.execute_action_sync.return_value = ActionExecutionResult(
        success=True, status=ActionStatus.COMPLETED, metrics=ExecutionMetrics(duration=1.0)
    )
    core.state_manager.is_workflow_complete.return_value = True

    with patch("agent_actions.workflow.coordinator.get_manager", return_value=MagicMock()):
        wf._run_workflow_with_context(datetime.now())

    core.action_executor.track_kept.assert_called_once_with("facts")
    core.action_executor.execute_action_sync.assert_called_once()


@pytest.mark.asyncio
async def test_the_parallel_path_records_each_action_an_earlier_run_completed():
    state_manager = MagicMock()
    state_manager.is_completed.side_effect = lambda name: name == "facts"
    state_manager.get_pending_actions.return_value = []
    state_manager.get_batch_submitted_actions.return_value = []
    state_manager.get_failed_actions.return_value = []
    action_executor = MagicMock()
    action_executor.verify_completion_status.return_value = True

    orchestrator = ActionLevelOrchestrator(
        execution_order=["facts", "format"], action_configs=CONFIGS
    )
    await orchestrator.execute_level_async(
        LevelExecutionParams(
            level_idx=0,
            level_actions=["facts", "format"],
            action_indices={"facts": 0, "format": 1},
            state_manager=state_manager,
            action_executor=action_executor,
            concurrency_limit=2,
            total_steps=1,
        )
    )

    action_executor.track_kept.assert_called_once_with("facts")
