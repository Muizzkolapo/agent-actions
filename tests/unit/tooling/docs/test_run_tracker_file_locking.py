"""RunTracker takes a non-blocking file lock and creates its run file before locking it."""

import json
from unittest.mock import patch

import portalocker
import pytest


class TestRunTrackerLockNB:
    """start_workflow_run uses LOCK_EX | LOCK_NB."""

    def test_lock_nb_flag_present_in_start_workflow_run_source(self):
        """LOCK_NB must appear in start_workflow_run source."""
        import inspect

        from agent_actions.tooling.docs.run_tracker import RunTracker

        src = inspect.getsource(RunTracker.start_workflow_run)
        assert "LOCK_NB" in src, "LOCK_NB flag must be present in start_workflow_run"

    def test_start_workflow_run_uses_lock_nb(self, tmp_path):
        """When the file is already exclusively locked, start_workflow_run raises LockException."""
        from agent_actions.tooling.docs.run_tracker import RunTracker

        tracker = RunTracker(artefact_dir=tmp_path)
        tracker.artefact_dir.mkdir(parents=True, exist_ok=True)
        tracker.runs_file.touch(exist_ok=True)
        tracker.runs_file.write_text(json.dumps({"metadata": {}, "executions": []}))

        with (
            patch("agent_actions.tooling.docs.run_tracker.LockDefaults") as mock_defaults,
            portalocker.Lock(tracker.runs_file, "r+", flags=portalocker.LOCK_EX),
        ):
            mock_defaults.ATOMIC_LOCK_TIMEOUT_SECONDS = 0.1
            with pytest.raises(portalocker.exceptions.LockException):
                tracker.start_workflow_run(
                    workflow_id="wf-1", workflow_name="test", actions_total=3
                )


class TestRunTrackerAtomicFileCreation:
    """start_workflow_run creates the file atomically (touch) before locking."""

    def test_file_created_before_lock_acquired(self, tmp_path):
        """start_workflow_run must create the file with touch() — not inside the lock — so that
        portalocker.Lock('r+') can open an already-existing file without race."""
        from agent_actions.tooling.docs.run_tracker import RunTracker

        tracker = RunTracker(artefact_dir=tmp_path)

        # The file must not exist yet
        assert not tracker.runs_file.exists()

        # Calling start_workflow_run should create and populate the file
        run_id = tracker.start_workflow_run(
            workflow_id="wf-1", workflow_name="test", actions_total=2
        )

        assert tracker.runs_file.exists()
        data = json.loads(tracker.runs_file.read_text())
        runs = [r for r in data["executions"] if r["id"] == run_id]
        assert len(runs) == 1
        assert runs[0]["status"] == "running"

    def test_no_toctou_pattern_in_source(self):
        """Verify the old TOCTOU pattern (if not exists: open) is not present in the source."""
        import inspect

        from agent_actions.tooling.docs.run_tracker import RunTracker

        src = inspect.getsource(RunTracker.start_workflow_run)
        # The old pattern was `if not self.runs_file.exists(): with open(...)`
        assert "if not self.runs_file.exists()" not in src, (
            "F-4: TOCTOU pattern still present in start_workflow_run"
        )
        # The new pattern uses touch()
        assert "touch" in src, "F-4: atomic touch() not present in start_workflow_run"
