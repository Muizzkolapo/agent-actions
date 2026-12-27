"""RunTracker takes a non-blocking lock, and a kill at any moment leaves the history whole."""

import json
from pathlib import Path
from unittest.mock import patch

import portalocker
import pytest

from agent_actions.tooling.docs.run_tracker import CUT_OFF


class TestRunTrackerLockNB:
    """start_workflow_run uses LOCK_EX | LOCK_NB."""

    def test_start_workflow_run_uses_lock_nb(self, tmp_path):
        """When the file is already exclusively locked, start_workflow_run raises LockException."""
        from agent_actions.tooling.docs.run_tracker import RunTracker

        tracker = RunTracker(artefact_dir=tmp_path)
        with (
            patch("agent_actions.tooling.docs.run_tracker.LockDefaults") as mock_defaults,
            portalocker.Lock(tmp_path / ".runs.lock", "a", flags=portalocker.LOCK_EX),
        ):
            mock_defaults.ATOMIC_LOCK_TIMEOUT_SECONDS = 0.1
            with pytest.raises(portalocker.exceptions.LockException):
                tracker.start_workflow_run(
                    workflow_id="wf-1", workflow_name="test", actions_total=3
                )


class TestAKilledProcess:
    @pytest.fixture
    def tracker(self, tmp_path):
        from agent_actions.tooling.docs.run_tracker import RunTracker

        return RunTracker(artefact_dir=tmp_path)

    def test_a_write_that_dies_keeps_every_earlier_run(self, tracker):
        """The write is stopped where a kill hurts most: the new text is there, not in place."""
        start = {"workflow_name": "test", "actions_total": 1}
        first = tracker.start_workflow_run(workflow_id="wf-1", **start)
        with (
            patch.object(Path, "replace", side_effect=KeyboardInterrupt),
            pytest.raises(KeyboardInterrupt),
        ):
            tracker.start_workflow_run(workflow_id="wf-2", **start)
        second = tracker.start_workflow_run(workflow_id="wf-2", **start)
        runs = json.loads(tracker.runs_file.read_text())["executions"]
        assert [run["id"] for run in runs] == [second, first]

    def test_the_next_run_of_the_workflow_fails_a_run_whose_process_died(self, tracker):
        start = {"workflow_name": "test", "actions_total": 1}
        died = tracker.start_workflow_run(workflow_id="wf-1", **start)
        tracker.record_action_start(
            run_id=died, action_name="a", action_type="tool", action_config={}
        )
        other = tracker.start_workflow_run(workflow_id="wf-2", **start)
        tracker.start_workflow_run(workflow_id="wf-1", **start)
        runs = {r["id"]: r for r in json.loads(tracker.runs_file.read_text())["executions"]}
        assert runs[other]["status"] == "running"
        assert (runs[died]["status"], runs[died]["error_message"]) == ("FAILED", CUT_OFF)
        assert runs[died]["ended_at"] and runs[died]["failed_actions"] == 1
        assert runs[died]["actions"]["a"]["status"] == "failed"

    def test_a_signal_the_moment_the_lock_is_taken_leaves_it_free(self, tracker, monkeypatch):
        """The end of the run writes the history too: it must not wait for its own lock."""
        take = portalocker.lock

        def interrupted(*args):
            take(*args)
            monkeypatch.undo()
            raise SystemExit(130)

        monkeypatch.setattr(portalocker, "lock", interrupted)
        monkeypatch.setattr(portalocker.portalocker, "lock", interrupted)
        start = {"workflow_name": "test", "actions_total": 1}
        with pytest.raises(SystemExit) as stop:
            tracker.start_workflow_run(workflow_id="wf-1", **start)
        with patch("agent_actions.tooling.docs.run_tracker.LockDefaults") as defaults:
            defaults.ATOMIC_LOCK_TIMEOUT_SECONDS = 0.1
            assert tracker.start_workflow_run(workflow_id="wf-1", **start)
        assert stop.value.code == 130


def test_a_history_that_cannot_be_opened_is_left_as_it_is(tmp_path):
    from agent_actions.tooling.docs.run_tracker import RunTracker

    tracker = RunTracker(artefact_dir=tmp_path)
    tracker.start_workflow_run(workflow_id="w", workflow_name="w", actions_total=1)
    before = tracker.runs_file.read_bytes()
    with patch.object(Path, "read_text", side_effect=PermissionError("no")):
        with pytest.raises(PermissionError):
            tracker.start_workflow_run(workflow_id="w", workflow_name="w", actions_total=1)
    assert tracker.runs_file.read_bytes() == before
