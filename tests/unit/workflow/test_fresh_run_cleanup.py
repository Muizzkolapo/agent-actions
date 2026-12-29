"""Tests for _clear_for_fresh_run completeness.

Verifies that --fresh clears source_data, batch recovery state files and batch
registry files in addition to the existing
target_data/disposition/prompt_trace cleanup.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest


def _make_coordinator_stub(
    tmp_path: Path,
    execution_order: list[str],
):
    """Build a minimal AgentWorkflow-like object with just enough to call _clear_for_fresh_run."""
    from agent_actions.workflow.coordinator import AgentWorkflow

    storage = MagicMock()
    storage.delete_target = MagicMock()
    storage.clear_disposition = MagicMock()
    storage.clear_prompt_traces = MagicMock()
    storage.clear_source_data = MagicMock()

    config = MagicMock()
    config.resolve_project_root.return_value = tmp_path

    state_manager = MagicMock()

    services = MagicMock()
    services.core.state_manager = state_manager
    io_dir = tmp_path / "agent_workflow" / "wf" / "agent_io"
    io_dir.mkdir(parents=True, exist_ok=True)
    services.core.action_runner.get_action_folder.return_value = str(io_dir)

    runtime = MagicMock()

    # Build a stub that has the right attributes without calling __init__
    stub = object.__new__(AgentWorkflow)
    stub.storage_backend = storage
    stub.config = config
    stub.services = services
    stub.runtime = runtime
    stub.metadata = MagicMock()
    stub.metadata.execution_order = execution_order

    return stub


class TestFreshRunClearsSourceData:
    """source_data table must be cleared by --fresh."""

    def test_clear_source_data_called(self, tmp_path: Path):
        stub = _make_coordinator_stub(tmp_path, ["action1"])
        stub._clear_for_fresh_run()

        stub.storage_backend.clear_source_data.assert_called_once()

    def test_clear_source_data_after_per_action_cleanup(self, tmp_path: Path):
        """clear_source_data is workflow-level, called after the per-action loop."""
        call_order: list[str] = []

        stub = _make_coordinator_stub(tmp_path, ["a1", "a2"])
        stub.storage_backend.delete_target.side_effect = lambda name: call_order.append(
            f"delete_target:{name}"
        )
        stub.storage_backend.clear_source_data.side_effect = lambda: call_order.append(
            "clear_source_data"
        )

        stub._clear_for_fresh_run()

        # clear_source_data must come after all per-action delete_target calls
        source_idx = call_order.index("clear_source_data")
        for action in ["a1", "a2"]:
            assert call_order.index(f"delete_target:{action}") < source_idx

    def test_clear_source_data_failure_does_not_abort(self, tmp_path: Path):
        """If clear_source_data raises, the rest of cleanup still runs."""
        stub = _make_coordinator_stub(tmp_path, ["action1"])
        stub.storage_backend.clear_source_data.side_effect = RuntimeError("db locked")

        # Should not raise
        stub._clear_for_fresh_run()

        # state_manager.reset() should still be called
        stub.services.core.state_manager.reset.assert_called_once()


class TestFreshRunClearsBatchState:
    """Batch state must be cleared via storage backend."""

    def test_multiple_actions_batch_cleanup(self, tmp_path: Path):
        """Batch state cleared for each action in execution_order."""
        stub = _make_coordinator_stub(tmp_path, ["action_a", "action_b"])
        stub._clear_for_fresh_run()

        stub.storage_backend.clear_batch_state.assert_any_call("action_a")
        stub.storage_backend.clear_batch_state.assert_any_call("action_b")

    def test_fresh_actually_wipes_batch_registry_metadata(self, tmp_path: Path):
        """End-to-end pin: --fresh removes the batch_registry:{action} key
        from a real SQLite backend, not just the mocked call."""
        from agent_actions.storage.backends.sqlite_backend import SQLiteBackend

        real_backend = SQLiteBackend(str(tmp_path / "agent_io" / "test.db"), "test_workflow")
        real_backend.initialize()
        real_backend._save_metadata_raw("batch_registry:my_action", '{"id":"x"}')
        assert real_backend.load_metadata("batch_registry:my_action") is not None

        stub = _make_coordinator_stub(tmp_path, ["my_action"])
        stub.storage_backend = real_backend
        stub._clear_for_fresh_run()

        assert real_backend.load_metadata("batch_registry:my_action") is None


class TestFreshRunExistingBehavior:
    """Existing cleanup behavior must be preserved."""

    @pytest.mark.parametrize(
        "method", ["delete_target", "clear_disposition", "clear_prompt_traces"]
    )
    def test_each_store_clear_runs_once_per_action(self, tmp_path: Path, method):
        stub = _make_coordinator_stub(tmp_path, ["a1", "a2"])
        stub._clear_for_fresh_run()

        clear = getattr(stub.storage_backend, method)
        assert clear.call_count == 2
        clear.assert_any_call("a1")
        clear.assert_any_call("a2")

    def test_state_manager_reset_called(self, tmp_path: Path):
        stub = _make_coordinator_stub(tmp_path, ["a1"])
        stub._clear_for_fresh_run()

        stub.services.core.state_manager.reset.assert_called_once()

    def test_event_log_files_cleared(self, tmp_path: Path):
        logs_dir = tmp_path / "agent_workflow" / "wf" / "agent_io" / "logs"
        logs_dir.mkdir(parents=True)
        (logs_dir / "events.json").write_text("[]")
        (logs_dir / "errors.json").write_text("[]")

        stub = _make_coordinator_stub(tmp_path, ["a1"])
        stub._clear_for_fresh_run()

        assert not (logs_dir / "events.json").exists()
        assert not (logs_dir / "errors.json").exists()

    def test_logs_outside_the_workflow_folder_are_left(self, tmp_path: Path):
        other = tmp_path / "agent_workflow" / "other_wf" / "agent_io" / "logs"
        other.mkdir(parents=True)
        (other / "events.json").write_text("[]")
        own = tmp_path / "agent_workflow" / "wf" / "agent_io" / "logs"
        own.mkdir(parents=True)
        (own / "events.json").write_text("[]")

        stub = _make_coordinator_stub(tmp_path, ["a1"])
        stub._clear_for_fresh_run()

        assert not (own / "events.json").exists()
        assert (other / "events.json").read_text() == "[]"

    def test_the_workflow_log_directory_and_its_rotations_are_cleared(self, tmp_path: Path):
        io_dir = tmp_path / "agent_workflow" / "wf" / "agent_io"
        logs_dir = io_dir / "logs"
        logs_dir.mkdir(parents=True)
        names = ["events.json", "events.1.json", "events.3.json", "errors.json", "errors.2.json"]
        for name in names:
            (logs_dir / name).write_text("{}\n")
        (logs_dir / "run_results.json").write_text("{}")

        stub = _make_coordinator_stub(tmp_path, ["a1"])
        stub._clear_for_fresh_run()

        assert sorted(p.name for p in logs_dir.iterdir()) == ["run_results.json"]


class TestFreshRunClearsBatchJsonlFiles:
    """--fresh must delete batch JSONL/JSON artifacts from target/{action}/batch/."""

    @pytest.mark.parametrize(
        ("action", "filenames"),
        [
            pytest.param(
                "extract",
                ["extract_openai_batch_input.jsonl", "batch_abc123_results.jsonl"],
                id="jsonl",
            ),
            # Anthropic writes .json input files, not .jsonl.
            pytest.param("classify", ["classify_anthropic_batch_input.json"], id="json"),
        ],
    )
    def test_batch_files_deleted(self, tmp_path: Path, action, filenames):
        batch_dir = tmp_path / "agent_workflow" / "wf" / "agent_io" / "target" / action / "batch"
        batch_dir.mkdir(parents=True)
        for name in filenames:
            (batch_dir / name).write_text("{}")

        stub = _make_coordinator_stub(tmp_path, [action])
        stub._clear_for_fresh_run()

        assert [name for name in filenames if (batch_dir / name).exists()] == []

    def test_non_json_files_preserved(self, tmp_path: Path):
        """Non-JSON/JSONL files in batch/ are not deleted."""
        batch_dir = (
            tmp_path / "agent_workflow" / "wf" / "agent_io" / "target" / "extract" / "batch"
        )
        batch_dir.mkdir(parents=True)
        (batch_dir / "notes.txt").write_text("keep me")

        stub = _make_coordinator_stub(tmp_path, ["extract"])
        stub._clear_for_fresh_run()

        assert (batch_dir / "notes.txt").exists()

    def test_no_batch_dir_no_error(self, tmp_path: Path):
        """Actions without a batch/ directory don't cause errors."""
        stub = _make_coordinator_stub(tmp_path, ["online_action"])
        stub._clear_for_fresh_run()

    def test_multiple_actions_cleaned(self, tmp_path: Path):
        for action in ("a1", "a2"):
            batch_dir = (
                tmp_path / "agent_workflow" / "wf" / "agent_io" / "target" / action / "batch"
            )
            batch_dir.mkdir(parents=True)
            (batch_dir / f"{action}_input.jsonl").write_text("{}")

        stub = _make_coordinator_stub(tmp_path, ["a1", "a2"])
        stub._clear_for_fresh_run()

        for action in ("a1", "a2"):
            assert not (
                tmp_path
                / "agent_workflow"
                / "wf"
                / "agent_io"
                / "target"
                / action
                / "batch"
                / f"{action}_input.jsonl"
            ).exists()


class TestFreshDiscardsSavedHitlReviews:
    """A local review stopped before its submit must not come back after --fresh."""

    RECORDS = [{"id": 1}, {"id": 2}]

    def _review_server(self, state_file: Path):
        from agent_actions.llm.providers.hitl.server import HitlServer

        return HitlServer(
            port=0, instructions="Review", context_data=self.RECORDS, state_file=state_file
        )

    def _state_file(self, tmp_path: Path, *subdirs: str) -> Path:
        target = tmp_path / "agent_workflow" / "wf" / "agent_io" / "target" / "review"
        return target.joinpath(*subdirs, "hitl", ".hitl_reviews_0123456789abcdef.json")

    def _decide_one_record(self, state_file: Path) -> None:
        server = self._review_server(state_file)
        saved = server.app.test_client().post(
            "/api/review-record", json={"index": 0, "hitl_status": "approved"}
        )
        assert saved.status_code == 200
        assert state_file.exists()

    def test_a_run_without_fresh_restores_the_saved_decision(self, tmp_path: Path):
        state_file = self._state_file(tmp_path)
        self._decide_one_record(state_file)

        restored = self._review_server(state_file).record_reviews

        assert restored == [{"hitl_status": "approved", "user_comment": ""}, None]

    @pytest.mark.parametrize("subdirs", [(), ("batch_a",)], ids=["top", "nested_input"])
    def test_fresh_discards_the_saved_decision(self, tmp_path: Path, subdirs):
        state_file = self._state_file(tmp_path, *subdirs)
        self._decide_one_record(state_file)
        half_written = state_file.parent / ".hitl_tmp_abc.json"
        half_written.write_text("{")

        _make_coordinator_stub(tmp_path, ["review"])._clear_for_fresh_run()

        assert not state_file.exists()
        assert not half_written.exists()
        assert self._review_server(state_file).record_reviews == [None, None]

    def test_fresh_keeps_a_file_of_that_name_outside_a_hitl_folder(self, tmp_path: Path):
        target = tmp_path / "agent_workflow" / "wf" / "agent_io" / "target" / "review"
        target.mkdir(parents=True)
        other = target / ".hitl_reviews_note.json"
        other.write_text("{}")

        _make_coordinator_stub(tmp_path, ["review"])._clear_for_fresh_run()

        assert other.exists()


class TestFreshKeepsTheNameWhileThePayloadIsThere:
    """The batch registry is the only thing naming a provider's local records.
    Clearing it over one that would not go strands that payload: --fresh cannot
    find it (registry gone), `clean --all` cannot (store gone), and
    `agac batch retrieve --batch-id` scans registries."""

    @staticmethod
    def _workflow():
        """A stand-in for the coordinator: only the clear's own decision is under
        test, so everything it reaches is a mock except that decision."""
        workflow = MagicMock()
        workflow.execution_order = ["summarize"]
        workflow.config.resolve_project_root.return_value = Path("/nonexistent-project")
        return workflow

    def test_the_registry_goes_once_the_records_are_gone(self):
        from agent_actions.workflow.coordinator import AgentWorkflow

        workflow = self._workflow()
        workflow._release_batch_records.return_value = True

        AgentWorkflow._clear_for_fresh_run(workflow)

        workflow.storage_backend.clear_batch_state.assert_called_once_with("summarize")

    @pytest.mark.parametrize(
        ("attribute", "value"),
        [
            pytest.param("return_value", False, id="a_record_would_not_go"),
            # A read that failed proves nothing went, so it is the same case.
            pytest.param("side_effect", OSError("database is locked"), id="unreadable"),
        ],
    )
    def test_the_registry_stays_unless_the_records_are_gone(self, attribute, value):
        from agent_actions.workflow.coordinator import AgentWorkflow

        workflow = self._workflow()
        setattr(workflow._release_batch_records, attribute, value)

        AgentWorkflow._clear_for_fresh_run(workflow)

        workflow.storage_backend.clear_batch_state.assert_not_called()

    def test_one_action_failing_does_not_stop_the_rest(self):
        """Every other clear here reports rather than raises; this one must too."""
        from agent_actions.workflow.coordinator import AgentWorkflow

        workflow = self._workflow()
        workflow.execution_order = ["first", "second"]
        workflow._release_batch_records.side_effect = [OSError("locked"), True]

        AgentWorkflow._clear_for_fresh_run(workflow)

        workflow.storage_backend.clear_batch_state.assert_called_once_with("second")
