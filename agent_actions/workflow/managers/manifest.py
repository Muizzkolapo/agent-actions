"""Manifest manager for workflow execution metadata."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from agent_actions.errors import ConfigurationError
from agent_actions.utils.atomic_write import atomic_json_write
from agent_actions.workflow.managers.state import TERMINAL_STATUSES, ActionStatus

ActionDetails = Callable[[str], Mapping[str, Any]]

logger = logging.getLogger(__name__)


class DuplicateActionError(ConfigurationError):
    """Raised when duplicate action names are detected in workflow configuration."""

    pass


MANIFEST_SCHEMA_VERSION = "1.0"
MANIFEST_FILENAME = ".manifest.json"


def host_fingerprint() -> str:
    """Stable per-machine id that does not disclose the machine's name."""
    return hashlib.sha256(socket.gethostname().encode()).hexdigest()[:16]


class ManifestManager:
    """Manages the workflow manifest file that tracks execution state and output directories."""

    def __init__(self, agent_io_path: Path):
        """Initialize manifest manager."""
        self.agent_io_path = Path(agent_io_path)
        self.target_dir = self.agent_io_path / "target"
        self.logs_dir = self.agent_io_path / "logs"
        self.manifest_path = self.logs_dir / MANIFEST_FILENAME
        self._manifest: dict[str, Any] | None = None
        self._lock = threading.RLock()

    @property
    def manifest(self) -> dict[str, Any]:
        """Return the current manifest, loading from disk if needed."""
        if self._manifest is None:
            with self._lock:
                if self._manifest is None:
                    self._manifest = self.load_manifest()
        return self._manifest

    def initialize_manifest(
        self,
        workflow_name: str,
        execution_order: list[str],
        levels: list[list[str]],
        action_configs: dict[str, dict[str, Any]],
        workflow_run_id: str | None = None,
    ) -> None:
        """Initialize a new manifest for a workflow run.

        Raises:
            DuplicateActionError: If duplicate action names are detected.
        """
        # Validate no duplicate action names
        seen = set()
        duplicates = []
        for action_name in execution_order:
            if action_name in seen:
                duplicates.append(action_name)
            seen.add(action_name)

        if duplicates:
            raise DuplicateActionError(
                f"Duplicate action names detected: {duplicates}. "
                "Each action must have a unique name."
            )

        if workflow_run_id is None:
            workflow_run_id = f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        with self._lock:
            self._manifest = {
                "schema_version": MANIFEST_SCHEMA_VERSION,
                "workflow_name": workflow_name,
                "workflow_run_id": workflow_run_id,
                # Lets a reader tell a live run from one that died without
                # unwinding. Host-scoped because a pid from elsewhere means
                # nothing; hashed because `agac docs` publishes this file.
                "pid": os.getpid(),
                "host_id": host_fingerprint(),
                "started_at": datetime.now().isoformat(),
                "completed_at": None,
                "status": "running",
                "execution_order": execution_order,
                "levels": levels,
                "actions": {},
            }

            # Initialize action entries
            for idx, action_name in enumerate(execution_order):
                action_config = action_configs.get(action_name, {})
                dependencies = action_config.get("dependencies", [])

                # Find which level this action belongs to
                action_level = 0
                for level_idx, level_actions in enumerate(levels):
                    if action_name in level_actions:
                        action_level = level_idx
                        break

                self._manifest["actions"][action_name] = {
                    "index": idx,
                    "level": action_level,
                    "status": ActionStatus.PENDING,
                    "started_at": None,
                    "completed_at": None,
                    "output_dir": action_name,  # Simple name, no index prefix
                    "dependencies": dependencies,
                    "record_count": None,
                    "error": None,
                }

            self.logs_dir.mkdir(parents=True, exist_ok=True)
            self._save_manifest()
            logger.debug("Initialized manifest for workflow %s", workflow_name)

    def load_manifest(self) -> dict[str, Any]:
        """Load manifest from disk, returning empty dict if not found."""
        if not self.manifest_path.exists():
            logger.debug("No manifest found at %s", self.manifest_path)
            return {}

        try:
            with open(self.manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)

            # Validate schema version
            schema_version = manifest.get("schema_version")
            if schema_version != MANIFEST_SCHEMA_VERSION:
                logger.warning(
                    "Manifest schema version mismatch: expected %s, got %s",
                    MANIFEST_SCHEMA_VERSION,
                    schema_version,
                )

            return cast(dict[str, Any], manifest)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to load manifest from %s: %s", self.manifest_path, e)
            return {}

    def _save_manifest(self) -> None:
        """Save manifest to disk atomically."""
        if self._manifest is None:
            return

        self.logs_dir.mkdir(parents=True, exist_ok=True)

        atomic_json_write(self.manifest_path, self._manifest, indent=2)

    def get_output_directory(self, action_name: str) -> Path:
        """Return the output directory path for an action.

        Raises:
            KeyError: If action not found in manifest.
        """
        action = self.manifest.get("actions", {}).get(action_name)
        if not action:
            raise KeyError(f"Action '{action_name}' not found in manifest")
        return self.target_dir / cast(str, action["output_dir"])

    def _record_action_details(self, manifest: dict[str, Any], details: ActionDetails) -> None:
        """Give each action the status and error the status file holds, and a finish time."""
        now = datetime.now().isoformat()
        for name, action in manifest.get("actions", {}).items():
            held = details(name)
            status = ActionStatus(held.get("status", ActionStatus.PENDING))
            action["status"] = status
            action["error"] = held.get("error_message") if status == ActionStatus.FAILED else None
            if status in TERMINAL_STATUSES and action.get("completed_at") is None:
                action["completed_at"] = now

    def mark_workflow_completed(self, action_details: ActionDetails | None = None) -> None:
        """Mark the workflow completed; *action_details* gives each action its final state.

        Without *action_details* every action keeps what the manifest holds.
        """
        with self._lock:
            if self._manifest is None:
                raise RuntimeError(
                    "ManifestManager._manifest is None; "
                    "initialize_manifest() or load_manifest() must be called first"
                )
            if action_details is not None:
                self._record_action_details(self._manifest, action_details)
            self._manifest["status"] = "completed"
            self._manifest["completed_at"] = datetime.now().isoformat()
            self._save_manifest()

    def mark_actions_terminal(self, action_names: Iterable[str], status: ActionStatus) -> None:
        """Sweep *action_names* to *status* so the manifest is not self-contradictory.

        Without this the workflow reads 'failed' while the action that was
        executing still reads 'running'. Unknown names are ignored: the caller
        sweeps from the status file, which can name actions this manifest never
        initialized.
        """
        with self._lock:
            if self._manifest is None:
                raise RuntimeError(
                    "ManifestManager._manifest is None; "
                    "initialize_manifest() or load_manifest() must be called first"
                )

            actions = self._manifest.get("actions", {})
            swept = [name for name in action_names if name in actions]
            for name in swept:
                actions[name]["status"] = status
                actions[name]["completed_at"] = datetime.now().isoformat()

            if swept:
                self._save_manifest()

    def mark_workflow_failed(
        self, error: str, action_details: ActionDetails | None = None
    ) -> None:
        """Mark the workflow failed; *action_details* gives each action its final state."""
        with self._lock:
            if self._manifest is None:
                raise RuntimeError(
                    "ManifestManager._manifest is None; "
                    "initialize_manifest() or load_manifest() must be called first"
                )
            if action_details is not None:
                self._record_action_details(self._manifest, action_details)
            self._manifest["status"] = "failed"
            self._manifest["completed_at"] = datetime.now().isoformat()
            self._manifest["error"] = error
            self._save_manifest()


__all__ = [
    "ManifestManager",
    "DuplicateActionError",
    "MANIFEST_FILENAME",
    "MANIFEST_SCHEMA_VERSION",
]
