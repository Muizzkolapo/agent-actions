"""Action output management for previous output loading and version correlation."""

import logging
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from agent_actions.errors import ConfigurationError
from agent_actions.errors.processing import SerializationError
from agent_actions.storage.backend import (
    DISPOSITION_PASSTHROUGH,
    DISPOSITION_SKIPPED,
    NODE_LEVEL_RECORD_ID,
)

if TYPE_CHECKING:
    from agent_actions.storage.backend import StorageBackend
    from agent_actions.workflow.managers.loop import CorrelatedInput

logger = logging.getLogger(__name__)


class AllVersionsFilteredError(RuntimeError):
    """Every version source of a version-consumption action produced no output.

    Raised by ``resolve_correlated_input`` when all version branches were
    filtered out (nothing to correlate), so the caller can cascade-skip the
    action instead of raising a hard ``ConfigurationError``.
    """

    def __init__(self, action_name: str, version_sources: list[str]) -> None:
        self.action_name = action_name
        self.version_sources = version_sources
        super().__init__(
            f"All version sources filtered for '{action_name}': {version_sources}. "
            "Nothing to correlate; cascade-skip with reason=all_versions_filtered."
        )


@dataclass
class OutputManagerConfig:
    """Configuration for ActionOutputManager."""

    agent_folder: Path
    execution_order: list[str]
    action_configs: dict[str, dict[str, Any]]
    action_status: dict[str, dict[str, Any]]
    version_correlator: Any
    storage_backend: Optional["StorageBackend"] = field(default=None)
    data_source_config: str | dict[str, Any] | None = None


class ActionOutputManager:
    """Manages action output loading and version correlation."""

    def __init__(self, config: OutputManagerConfig):
        """Initialize output manager.

        Raises:
            ConfigurationError: If config.storage_backend is None
        """
        if config.storage_backend is None:
            raise ConfigurationError(
                "ActionOutputManager requires a storage_backend. "
                "Disposition tracking is not optional.",
                context={"component": "ActionOutputManager"},
            )
        self.agent_folder = config.agent_folder
        self.execution_order = config.execution_order
        self.action_configs = config.action_configs
        self.action_status = config.action_status
        self.version_correlator = config.version_correlator
        self.storage_backend = config.storage_backend
        self.data_source_config = config.data_source_config
        self._version_consumption_map: dict | None = None
        self._version_consumption_lock = threading.Lock()

    def _process_agent_output(self, prev_agent_name: str) -> dict[str, Any]:
        """Process output directory for a single action."""
        agent_output = {
            "data": [],
            "status": self.action_status.get(prev_agent_name, {}).get("status", "unknown"),
            "output_count": 0,
            "output_files": [],
            "has_data": False,
            "errors": [],
        }

        outputs, backend_files = self._load_outputs_from_backend(prev_agent_name)
        if backend_files:
            agent_output["output_files"] = backend_files

        agent_output["data"] = outputs
        agent_output["output_count"] = len(outputs)
        agent_output["has_data"] = len(outputs) > 0

        passthrough_rows = self.storage_backend.get_disposition(
            prev_agent_name,
            record_id=NODE_LEVEL_RECORD_ID,
            disposition=DISPOSITION_PASSTHROUGH,
            snapshots=False,
        )
        if passthrough_rows:
            agent_output["passthrough"] = True
            agent_output["passthrough_reason"] = passthrough_rows[0].get("reason", "")

        skip_rows = self.storage_backend.get_disposition(
            prev_agent_name,
            record_id=NODE_LEVEL_RECORD_ID,
            disposition=DISPOSITION_SKIPPED,
            snapshots=False,
        )
        if skip_rows:
            agent_output["skipped"] = True
            agent_output["skip_reason"] = skip_rows[0].get("reason", "")

        return agent_output

    def get_previous_outputs(self, current_idx: int) -> dict[str, Any]:
        """Return outputs from previously executed actions with metadata."""
        previous_outputs = {}

        for i in range(current_idx):
            prev_agent_name = self.execution_order[i]

            try:
                agent_output = self._process_agent_output(prev_agent_name)
                previous_outputs[prev_agent_name] = agent_output["data"]
                previous_outputs[f"{prev_agent_name}_meta"] = agent_output

            except (OSError, ValueError, TypeError, KeyError) as e:
                error_msg = f"Could not load outputs for {prev_agent_name}: {e}"
                logger.warning(
                    "Could not load output data: %s",
                    error_msg,
                    extra={
                        "prev_agent_name": prev_agent_name,
                        "operation": "load_previous_outputs",
                    },
                )
                agent_output = {
                    "data": [],
                    "status": "error",
                    "output_count": 0,
                    "output_files": [],
                    "has_data": False,
                    "errors": [error_msg],
                }
                previous_outputs[prev_agent_name] = []
                previous_outputs[f"{prev_agent_name}_meta"] = agent_output

        return previous_outputs

    def _load_outputs_from_backend(self, action_name: str) -> tuple[list[Any], list[str]]:
        """Load all target data for a node from storage backend."""
        try:
            target_files = self.storage_backend.list_target_files(action_name)
        except (OSError, sqlite3.Error) as e:
            logger.warning("Failed to list target files for %s: %s", action_name, e, exc_info=True)
            return [], []
        outputs: list[Any] = []
        for relative_path in target_files:
            try:
                data = self.storage_backend.read_target(action_name, relative_path)
                if isinstance(data, list):
                    outputs.extend(data)
                else:
                    outputs.append(data)  # type: ignore[unreachable]
            except (OSError, sqlite3.Error, SerializationError) as e:
                logger.warning(
                    "Failed to read backend target %s/%s: %s",
                    action_name,
                    relative_path,
                    e,
                    exc_info=True,
                )
        return outputs, list(target_files)

    def resolve_correlated_input(
        self, idx: int, *, repairing: bool = False
    ) -> Optional["CorrelatedInput"]:
        """Return a version consumer's merged input by file path, or None for any other action.

        Safe for parallel execution — the caller passes the returned input to
        ``run_action``, which walks it in place of a stored upstream.
        """
        current_agent = self.execution_order[idx]

        if self._version_consumption_map is None:
            with self._version_consumption_lock:
                if self._version_consumption_map is None:
                    self._version_consumption_map = (
                        self.version_correlator.detect_explicit_version_consumption(
                            self.execution_order, self.action_configs
                        )
                    )

        if current_agent not in self._version_consumption_map:
            return None

        consumption_config = self._version_consumption_map[current_agent]
        version_sources = consumption_config["version_agents"]
        pattern = consumption_config["pattern"]

        # prepare_correlated_input returns the merged input, or raises
        # AllVersionsFilteredError (every source empty → executor cascade-skips)
        # or ConfigurationError (correlation/storage fault).
        from agent_actions.prompt.context.scope_inference import dependencies_besides_versions

        besides = dependencies_besides_versions(
            self.action_configs.get(current_agent) or {},
            current_agent,
            list(self.execution_order or self.action_configs or []),
        )
        correlated: CorrelatedInput = self.version_correlator.prepare_correlated_input(
            current_agent, version_sources, idx, repairing=repairing, besides_versions=besides
        )
        logger.debug(
            "Correlated input for %s from %d version sources (pattern: %s)",
            current_agent,
            len(version_sources),
            getattr(pattern, "value", pattern),
        )
        return correlated


# Backward-compatible alias
AgentOutputManager = ActionOutputManager
