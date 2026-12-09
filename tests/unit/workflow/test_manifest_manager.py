"""
Tests for ManifestManager.

Covers initialization, action tracking, thread safety, and error handling.
"""

import json
import tempfile
import threading
import time
from pathlib import Path

import pytest

from agent_actions.workflow.managers.manifest import (
    MANIFEST_FILENAME,
    MANIFEST_SCHEMA_VERSION,
    DuplicateActionError,
    ManifestManager,
)
from agent_actions.workflow.managers.state import ActionStatus


@pytest.fixture
def temp_agent_io():
    """Create a temporary agent_io directory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def manifest_manager(temp_agent_io):
    """Create a ManifestManager instance."""
    return ManifestManager(temp_agent_io)


@pytest.fixture
def sample_workflow_data():
    """Sample data for initializing a workflow."""
    return {
        "workflow_name": "test_workflow",
        "execution_order": ["extract", "transform", "load"],
        "levels": [["extract"], ["transform"], ["load"]],
        "action_configs": {
            "extract": {"idx": 0, "dependencies": []},
            "transform": {"idx": 1, "dependencies": ["extract"]},
            "load": {"idx": 2, "dependencies": ["transform"]},
        },
    }


class TestManifestManagerInitialization:
    """Tests for ManifestManager initialization."""

    def test_init_creates_paths(self, temp_agent_io):
        """Should set up paths correctly."""
        manager = ManifestManager(temp_agent_io)

        assert manager.agent_io_path == temp_agent_io
        assert manager.target_dir == temp_agent_io / "target"
        assert manager.logs_dir == temp_agent_io / "logs"
        assert manager.manifest_path == temp_agent_io / "logs" / MANIFEST_FILENAME

    def test_init_accepts_string_path(self, temp_agent_io):
        """Should accept string path and convert to Path."""
        manager = ManifestManager(str(temp_agent_io))

        assert isinstance(manager.agent_io_path, Path)
        assert manager.agent_io_path == temp_agent_io

    def test_manifest_property_loads_lazily(self, manifest_manager):
        """Manifest should only load when accessed."""
        assert manifest_manager._manifest is None

        # Access manifest property
        _ = manifest_manager.manifest

        # Should have loaded (empty dict for non-existent file)
        assert manifest_manager._manifest == {}


class TestManifestInitialization:
    """Tests for initialize_manifest method."""

    def test_initialize_creates_manifest(self, manifest_manager, sample_workflow_data):
        """Should create a valid manifest file."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        assert manifest_manager.manifest_path.exists()
        assert manifest_manager._manifest is not None
        assert manifest_manager._manifest["schema_version"] == MANIFEST_SCHEMA_VERSION

    def test_initialize_sets_workflow_metadata(self, manifest_manager, sample_workflow_data):
        """Should set workflow name and status."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        assert manifest_manager.manifest["workflow_name"] == "test_workflow"
        assert manifest_manager.manifest["status"] == "running"
        assert manifest_manager.manifest["started_at"] is not None
        assert manifest_manager.manifest["completed_at"] is None

    def test_initialize_creates_action_entries(self, manifest_manager, sample_workflow_data):
        """Should create entries for all actions."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        actions = manifest_manager.manifest["actions"]
        assert len(actions) == 3
        assert "extract" in actions
        assert "transform" in actions
        assert "load" in actions

    def test_action_entries_have_correct_structure(self, manifest_manager, sample_workflow_data):
        """Each action entry should have required fields."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        extract = manifest_manager.manifest["actions"]["extract"]
        assert extract["index"] == 0
        assert extract["level"] == 0
        assert extract["status"] == "pending"
        assert extract["output_dir"] == "extract"
        assert extract["dependencies"] == []
        assert extract["started_at"] is None
        assert extract["completed_at"] is None

    def test_action_dependencies_are_stored(self, manifest_manager, sample_workflow_data):
        """Should store action dependencies correctly."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        transform = manifest_manager.manifest["actions"]["transform"]
        assert transform["dependencies"] == ["extract"]

    def test_creates_logs_directory(self, manifest_manager, sample_workflow_data):
        """Should create logs directory if it doesn't exist."""
        assert not manifest_manager.logs_dir.exists()

        manifest_manager.initialize_manifest(**sample_workflow_data)

        assert manifest_manager.logs_dir.exists()

    def test_custom_workflow_run_id(self, manifest_manager, sample_workflow_data):
        """Should accept custom workflow run ID."""
        manifest_manager.initialize_manifest(
            **sample_workflow_data,
            workflow_run_id="custom_run_123",
        )

        assert manifest_manager.manifest["workflow_run_id"] == "custom_run_123"


class TestDuplicateActionValidation:
    """Tests for duplicate action name detection."""

    def test_raises_on_duplicate_actions(self, manifest_manager):
        """Should raise DuplicateActionError for duplicate action names."""
        with pytest.raises(DuplicateActionError) as exc_info:
            manifest_manager.initialize_manifest(
                workflow_name="test",
                execution_order=["action_a", "action_b", "action_a"],
                levels=[["action_a", "action_b", "action_a"]],
                action_configs={},
            )

        assert "action_a" in str(exc_info.value)
        assert "Duplicate action names detected" in str(exc_info.value)

    def test_raises_on_multiple_duplicates(self, manifest_manager):
        """Should report all duplicates."""
        with pytest.raises(DuplicateActionError) as exc_info:
            manifest_manager.initialize_manifest(
                workflow_name="test",
                execution_order=["a", "b", "a", "b", "c"],
                levels=[["a", "b", "a", "b", "c"]],
                action_configs={},
            )

        error_msg = str(exc_info.value)
        assert "a" in error_msg
        assert "b" in error_msg

    def test_allows_unique_actions(self, manifest_manager, sample_workflow_data):
        """Should not raise for unique action names."""
        # Should not raise
        manifest_manager.initialize_manifest(**sample_workflow_data)

        assert len(manifest_manager.manifest["actions"]) == 3


class TestWorkflowStatusTracking:
    """Tests for workflow-level status marking."""

    def test_mark_workflow_completed(self, manifest_manager, sample_workflow_data):
        """Should mark workflow as completed."""
        manifest_manager.initialize_manifest(**sample_workflow_data)
        manifest_manager.mark_workflow_completed()

        assert manifest_manager.manifest["status"] == "completed"
        assert manifest_manager.manifest["completed_at"] is not None

    def test_a_completed_run_records_each_action_s_final_status(
        self, manifest_manager, sample_workflow_data
    ):
        manifest_manager.initialize_manifest(**sample_workflow_data)
        held = {
            "extract": {"status": ActionStatus.COMPLETED},
            "transform": {"status": ActionStatus.SKIPPED},
            "load": {"status": ActionStatus.COMPLETED_WITH_FAILURES},
        }

        manifest_manager.mark_workflow_completed(held.__getitem__)

        actions = json.loads(manifest_manager.manifest_path.read_text())["actions"]
        assert {name: a["status"] for name, a in actions.items()} == {
            "extract": "completed",
            "transform": "skipped",
            "load": "completed_with_failures",
        }
        assert all(a["completed_at"] is not None for a in actions.values())
        assert all(a["error"] is None for a in actions.values())

    def test_a_failed_run_records_every_action_s_state(
        self, manifest_manager, sample_workflow_data
    ):
        manifest_manager.initialize_manifest(**sample_workflow_data)
        held = {
            "extract": {"status": ActionStatus.COMPLETED},
            "transform": {"status": ActionStatus.FAILED, "error_message": "schema mismatch"},
            "load": {"status": ActionStatus.PENDING},
        }

        manifest_manager.mark_workflow_failed("Pipeline crashed", held.__getitem__)

        actions = json.loads(manifest_manager.manifest_path.read_text())["actions"]
        assert actions["extract"]["status"] == "completed"
        assert actions["extract"]["completed_at"] is not None
        assert actions["transform"]["status"] == "failed"
        assert actions["transform"]["error"] == "schema mismatch"
        assert actions["transform"]["completed_at"] is not None
        assert actions["load"]["status"] == "pending"
        assert actions["load"]["completed_at"] is None

    def test_mark_workflow_failed(self, manifest_manager, sample_workflow_data):
        """Should mark workflow as failed with error."""
        manifest_manager.initialize_manifest(**sample_workflow_data)
        manifest_manager.mark_workflow_failed("Pipeline crashed")

        assert manifest_manager.manifest["status"] == "failed"
        assert manifest_manager.manifest["error"] == "Pipeline crashed"


class TestDirectoryResolution:
    """Tests for directory path resolution methods."""

    def test_get_output_directory(self, manifest_manager, sample_workflow_data):
        """Should return correct output directory path."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        output_dir = manifest_manager.get_output_directory("extract")

        assert output_dir == manifest_manager.target_dir / "extract"

    def test_get_output_directory_unknown_raises(self, manifest_manager, sample_workflow_data):
        """Should raise KeyError for unknown action."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        with pytest.raises(KeyError) as exc_info:
            manifest_manager.get_output_directory("nonexistent")

        assert "nonexistent" in str(exc_info.value)


class TestPersistence:
    """Tests for manifest persistence (load/save)."""

    def test_saves_to_disk(self, manifest_manager, sample_workflow_data):
        """Should save manifest to disk."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        with open(manifest_manager.manifest_path) as f:
            saved = json.load(f)

        assert saved["workflow_name"] == "test_workflow"
        assert len(saved["actions"]) == 3

    def test_loads_from_disk(self, temp_agent_io, sample_workflow_data):
        """A new manager loads the saved manifest on first access."""
        manager1 = ManifestManager(temp_agent_io)
        manager1.initialize_manifest(**sample_workflow_data)
        manager1.mark_workflow_completed(lambda name: {"status": ActionStatus.COMPLETED})

        manager2 = ManifestManager(temp_agent_io)

        assert manager2.manifest["status"] == "completed"
        assert manager2.manifest["actions"]["extract"]["status"] == "completed"

    def test_atomic_write(self, manifest_manager, sample_workflow_data):
        """A save leaves no temporary file beside the manifest."""
        manifest_manager.initialize_manifest(**sample_workflow_data)

        manifest_manager.mark_workflow_completed()

        folder = manifest_manager.manifest_path.parent
        assert [p.name for p in folder.iterdir() if p.name != MANIFEST_FILENAME] == []


class TestThreadSafety:
    """Tests for thread safety of manifest operations."""

    def test_manifest_property_loads_once_under_contention(self, temp_agent_io):
        """Concurrent access to manifest property should call load_manifest only once."""
        manager = ManifestManager(temp_agent_io)
        load_count = 0
        original_load = manager.load_manifest

        def counting_load():
            nonlocal load_count
            load_count += 1
            time.sleep(0.05)  # Slow down to widen the race window
            return original_load()

        manager.load_manifest = counting_load

        barrier = threading.Barrier(10)
        errors = []

        def access_manifest():
            try:
                barrier.wait()
                _ = manager.manifest
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=access_manifest) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0, f"Errors: {errors}"
        assert load_count == 1, f"load_manifest called {load_count} times, expected 1"


class TestSchemaVersioning:
    """Tests for schema version handling."""

    pass
