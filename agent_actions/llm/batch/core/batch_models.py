"""Data models for batch processing registry entries and task preparation."""

import dataclasses
from dataclasses import asdict, dataclass
from typing import Any

from agent_actions.llm.batch.core.batch_constants import (
    BatchStatus,
    RecoveryType,
    coerce_recovery_type,
)
from agent_actions.llm.providers.usage_tracker import MAIN, REPAIR


@dataclass
class BatchJobEntry:
    """A single batch job entry in the registry."""

    batch_id: str
    status: str
    timestamp: str
    provider: str
    record_count: int | None = None
    workflow_session_id: str | None = None
    file_name: str | None = None
    # Version context fields for loop correlation
    is_versioned_agent: bool | None = None
    version_base_name: str | None = None
    # Recovery fields for async retry/repair batches
    parent_file_name: str | None = None  # links to original batch's file_name key
    recovery_type: RecoveryType | None = None
    recovery_attempt: int | None = None  # attempt number (1, 2, 3...)
    # The kind of side call a side batch (recovery_type "side") answers, e.g. "judge".
    side_kind: str | None = None
    # When this batch's results were written, which `status` cannot answer:
    # a provider poll persists COMPLETED the moment the batch finishes, long
    # before anything is retrieved. Set by `finalize_batch_output`, and by the
    # collect pass once it has failed the records of a batch the provider ended
    # before it finished, which has no results to write.
    collected_at: str | None = None
    # The model the batch was sent to; its usage is counted under it, whatever model the
    # run that collects it is configured with (`agac run --model` changes it for one run).
    model_name: str | None = None

    def __post_init__(self):
        """Warn on a status outside BatchStatus, which a registry an earlier version
        wrote can hold; the entry is taken as in flight."""
        valid = {s.value for s in BatchStatus}
        if self.status not in valid:
            import logging as _logging

            _logging.getLogger(__name__).warning(
                "Batch %s for %s is recorded with status '%s', which agac does not know. "
                "It is taken as still running, and the provider is asked about it again",
                self.batch_id,
                self.file_name,
                self.status,
            )

    @classmethod
    def from_dict(cls, data: dict) -> "BatchJobEntry":
        """Create BatchJobEntry from dictionary (JSON deserialization)."""
        known_fields = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in known_fields}
        # Coerce recovery_type string to enum (JSON stores "retry"/"repair")
        rt = filtered.get("recovery_type")
        if rt is not None and isinstance(rt, str):
            filtered["recovery_type"] = coerce_recovery_type(rt)
        return cls(**filtered)

    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)

    @property
    def recovery_name(self) -> str | None:
        """What this recovery batch is called: a side batch by its kind, else its type."""
        if self.recovery_type is None:
            return None
        return self.side_kind or str(self.recovery_type)

    @property
    def usage_kind(self) -> str:
        """What the calls of this batch are counted as: a side batch as its kind, a
        repair round as ``repair``, and the first batch or a retry of it as ``main``."""
        if self.side_kind:
            return self.side_kind
        return REPAIR if self.recovery_type == RecoveryType.REPAIR else MAIN

    @property
    def is_terminal(self) -> bool:
        """Check if batch is in terminal state (completed/failed/cancelled)."""
        return self.status in BatchStatus.terminal_states()

    @property
    def is_in_flight(self) -> bool:
        """Not ended at the provider, as far as the registry knows.

        A status outside BatchStatus counts: only asking the provider again can say
        how such a batch ends.
        """
        return not self.is_terminal

    @property
    def awaits_collection(self) -> bool:
        """Finished at the provider, with nothing yet saying its results were written."""
        return self.status == BatchStatus.COMPLETED and self.collected_at is None

    @property
    def is_settled(self) -> bool:
        """Ended at the provider without results, and its records since marked failed."""
        return (
            self.status in (BatchStatus.FAILED, BatchStatus.CANCELLED)
            and self.collected_at is not None
        )


@dataclass
class BatchRegistryStats:
    """Aggregated statistics for all batches in registry."""

    total_jobs: int
    completed: int
    failed: int
    in_progress: int
    cancelled: int
    # Counted apart from failed and cancelled: owed nothing, a settled entry is no
    # more reason to wait than a collected one.
    settled: int = 0

    @property
    def overall_status(self) -> str:
        """Get overall status across all jobs."""
        if self.total_jobs == 0:
            return "no_batches"

        done = self.completed + self.settled
        if done == self.total_jobs:
            return "completed"

        if done + self.cancelled == self.total_jobs:
            return "completed" if done > 0 else "cancelled"

        if self.failed > 0:
            return "partial_failed"

        # Nothing has failed, and not every batch has ended: whatever is out is asked
        # about, never taken for an error the action fails on unasked.
        return "in_progress"


# Phase 4 Models: Task Preparation


@dataclass
class BatchTaskPreparationStats:
    """Statistics from batch task preparation across both filter phases."""

    total_items: int = 0
    included_items: int = 0
    filtered_items: int = 0
    skipped_items: int = 0
    phase2_filtered_items: int = 0
    phase2_skipped_items: int = 0
    error_items: int = 0
    # Filtered by a guard that sends the record to another branch; not in total_filtered.
    sent_elsewhere_items: int = 0

    @property
    def total_filtered(self) -> int:
        """Total items filtered across both phases."""
        return self.filtered_items + self.phase2_filtered_items

    @property
    def total_skipped(self) -> int:
        """Total items skipped across both phases."""
        return self.skipped_items + self.phase2_skipped_items

    @property
    def success_rate(self) -> float:
        """Calculate success rate (included / total)."""
        if self.total_items == 0:
            return 0.0
        return self.included_items / self.total_items


@dataclass
class PreparedBatchTasks:
    """Immutable result of BatchTaskPreparator.prepare_tasks()."""

    tasks: list[dict[str, Any]]
    context_map: dict[str, Any]
    stats: BatchTaskPreparationStats
    config: dict[str, Any] | None = None

    @property
    def is_empty(self) -> bool:
        """Check if no tasks were prepared."""
        return len(self.tasks) == 0

    @property
    def task_count(self) -> int:
        """Get number of prepared tasks."""
        return len(self.tasks)


@dataclass
class RecoveryContext:
    """Execution context shared across all recovery operations."""

    service: Any  # BatchProcessingService (avoid circular import)
    manager: Any  # BatchRegistryManager
    provider: Any
    agent_config: dict[str, Any]
    output_directory: str
    action_name: str | None
    start_time: float
    # The collecting run's metadata, so a recovery round renders {{ workflow.* }} like the first
    # submission.
    workflow_metadata: dict[str, Any] | None = None

    # Set when an exhaustion policy of `raise` has decided the run must stop.
    # Batch writes its output file once at the end, so the error is carried here
    # and raised after that write — halting without discarding the records the
    # round already earned.
    pending_exhaustion: BaseException | None = None


@dataclass
class BatchIdentity:
    """Identifies a specific batch job."""

    batch_id: str
    file_name: str
    entry: BatchJobEntry


@dataclass
class SubmissionResult:
    """Result of a batch submission.

    ``passthrough`` is set when no batch was sent: ``{"type": "written"}`` when the
    run had nothing to send and wrote the file itself, ``{"carry_forward_only": True}``
    when no record was left to send, every one already done or none there; submission
    then writes the file for this run's inputs if it holds a row of a record that left.
    """

    batch_id: str | None = None
    passthrough: dict[str, Any] | None = None

    @property
    def is_submitted(self) -> bool:
        return self.batch_id is not None

    @property
    def is_passthrough(self) -> bool:
        return self.passthrough is not None
