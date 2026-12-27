"""Core types for unified record processing architecture."""

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Optional

from agent_actions.config.types import ActionConfigDict, RunMode
from agent_actions.record import reasons
from agent_actions.utils.json_safety import whole_characters

if TYPE_CHECKING:
    from agent_actions.storage.backend import DispositionRow, StorageBackend


class ProcessingStatus(Enum):
    """Status of record processing."""

    SUCCESS = "success"  # Processed successfully
    SKIPPED = "skipped"  # Skipped by guard (passthrough)
    FILTERED = "filtered"  # Filtered out by guard (excluded)
    FAILED = "failed"  # Processing failed
    EXHAUSTED = "exhausted"  # Retry exhausted
    DEFERRED = "deferred"  # Deferred for batch execution
    UNPROCESSED = reasons.UNPROCESSED


@dataclass
class RetryState:
    """Retry-related state for a processing operation."""

    attempts: int = 0
    last_error: str | None = None
    exhausted: bool = False


@dataclass
class RetryMetadata:
    """Metadata for retry recovery, stored in output _recovery.retry field."""

    attempts: int
    failures: int
    succeeded: bool
    reason: str  # "timeout", "api_error", "missing", "rate_limit", "network_error"
    timestamp: str | None = None  # ISO format (e.g., "2024-01-13T12:30:45Z")
    last_error: str | None = None  # The error the final attempt raised

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        result: dict[str, Any] = {
            "attempts": self.attempts,
            "failures": self.failures,
            "succeeded": self.succeeded,
            "reason": self.reason,
        }
        if self.timestamp:
            result["timestamp"] = self.timestamp
        if self.last_error:
            result["last_error"] = self.last_error
        return result

    def exhausted_message(self) -> str:
        """Why the record gave up, the provider's error first.

        First because every view that renders it truncates (`agac dispositions` at
        60 characters), and the error is the part a reader needs.
        """
        if self.last_error:
            return f"{self.last_error} — retry exhausted after {self.attempts} attempts"
        return f"Retry exhausted after {self.attempts} attempts"


@dataclass
class EvaluationOutcome:
    """Result of a single evaluation — pass/fail with failure classification."""

    passed: bool
    failure_type: str | None = None  # "parse_error", "udf_fail", "api_error", None
    error: str | None = None


@dataclass
class EvaluationMetadata:
    """Metadata for evaluation graduation, stored in output _recovery.evaluation field."""

    passed: bool
    strategy_name: str

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {
            "passed": self.passed,
            "strategy_name": self.strategy_name,
        }


@dataclass
class ExpectationsMetadata:
    """Metadata for expectations exhaustion, stored in output _recovery.expectations field."""

    attempts: int
    failed: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return {"attempts": self.attempts, "failed": self.failed}


@dataclass
class RecoveryMetadata:
    """Container for recovery metadata, stored under the _recovery output key."""

    retry: RetryMetadata | None = None
    evaluation: EvaluationMetadata | None = None
    expectations: ExpectationsMetadata | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for JSON serialization. Returns empty dict if no recovery."""
        result: dict[str, Any] = {}
        if self.retry:
            result["retry"] = self.retry.to_dict()
        if self.evaluation:
            result["evaluation"] = self.evaluation.to_dict()
        if self.expectations:
            result["expectations"] = self.expectations.to_dict()
        return result

    def is_empty(self) -> bool:
        """Return True if no recovery occurred."""
        return self.retry is None and self.evaluation is None and self.expectations is None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RecoveryMetadata":
        return cls(
            retry=RetryMetadata(**data["retry"]) if data.get("retry") else None,
            evaluation=EvaluationMetadata(**data["evaluation"])
            if data.get("evaluation")
            else None,
            expectations=(
                ExpectationsMetadata(**data["expectations"]) if data.get("expectations") else None
            ),
        )


@dataclass
class ProcessingResult:
    """Unified result type for record processing output."""

    status: ProcessingStatus
    data: list[dict[str, Any]] = field(default_factory=list)

    source_guid: str | None = None
    node_id: str | None = None
    source_snapshot: dict[str, Any] | None = None
    input_record: dict[str, Any] | None = None
    executed: bool = True
    skip_reason: str | None = None
    passthrough_fields: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    retry_state: RetryState = field(default_factory=RetryState)
    recovery_metadata: RecoveryMetadata | None = None
    raw_response: Any | None = None
    pre_extracted_metadata: dict[str, Any] | None = None
    # The schema a ``schema: dispatch_task(...)`` chose for this record.
    output_schema: str | None = None
    source_mapping: dict[int, int | list[int] | None] | None = None
    processing_context: Optional["ProcessingContext"] = None
    is_expansion: bool = False  # True when a single input produced multiple outputs (1→N)
    # Inputs consumed without a row of their own, either direction: folded into a
    # many-to-one output, or split across rows each minted an identity. On an expansion
    # every row is re-keyed, so an input that mapped 1:1 belongs here too.
    collapse_contributor_guids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # A failure quotes what a tool or a model said, and it is stored with the others.
        if self.error:
            self.error = whole_characters(self.error)

    @classmethod
    def success(
        cls,
        data: list[dict[str, Any]],
        *,
        source_guid: str | None = None,
        passthrough_fields: dict[str, Any] | None = None,
        source_snapshot: dict[str, Any] | None = None,
        raw_response: Any | None = None,
        recovery_metadata: Optional["RecoveryMetadata"] = None,
        input_record: dict[str, Any] | None = None,
        pre_extracted_metadata: dict[str, Any] | None = None,
        is_expansion: bool = False,
        output_schema: str | None = None,
    ) -> "ProcessingResult":
        """Factory for successful result."""
        return cls(
            status=ProcessingStatus.SUCCESS,
            data=data,
            executed=True,
            source_guid=source_guid,
            passthrough_fields=passthrough_fields or {},
            source_snapshot=source_snapshot,
            raw_response=raw_response,
            recovery_metadata=recovery_metadata,
            input_record=input_record,
            pre_extracted_metadata=pre_extracted_metadata,
            is_expansion=is_expansion,
            output_schema=output_schema,
        )

    @classmethod
    def skipped(
        cls,
        passthrough_data: Any,
        reason: str,
        *,
        source_guid: str | None = None,
        source_snapshot: dict[str, Any] | None = None,
        input_record: dict[str, Any] | None = None,
    ) -> "ProcessingResult":
        """Factory for skipped (passthrough) result."""
        if passthrough_data is None:
            data_list: list = []
        elif isinstance(passthrough_data, list):
            data_list = passthrough_data
        else:
            data_list = [passthrough_data]
        return cls(
            status=ProcessingStatus.SKIPPED,
            data=data_list,
            executed=False,
            skip_reason=reason,
            source_guid=source_guid,
            source_snapshot=source_snapshot,
            input_record=input_record,
        )

    @classmethod
    def filtered(
        cls,
        *,
        source_guid: str | None = None,
        source_snapshot: dict[str, Any] | None = None,
        input_record: dict[str, Any] | None = None,
    ) -> "ProcessingResult":
        """Factory for filtered (excluded) result."""
        return cls(
            status=ProcessingStatus.FILTERED,
            data=[],
            executed=False,
            source_guid=source_guid,
            source_snapshot=source_snapshot,
            input_record=input_record,
        )

    @classmethod
    def failed(
        cls,
        error: str,
        *,
        source_guid: str | None = None,
        source_snapshot: dict[str, Any] | None = None,
        input_record: dict[str, Any] | None = None,
    ) -> "ProcessingResult":
        """Factory for failed result."""
        return cls(
            status=ProcessingStatus.FAILED,
            data=[],
            executed=False,
            error=error,
            source_guid=source_guid,
            source_snapshot=source_snapshot,
            input_record=input_record,
        )

    @classmethod
    def exhausted(
        cls,
        error: str,
        *,
        data: list[dict[str, Any]] | None = None,
        source_guid: str | None = None,
        recovery_metadata: Optional["RecoveryMetadata"] = None,
        source_snapshot: dict[str, Any] | None = None,
        input_record: dict[str, Any] | None = None,
    ) -> "ProcessingResult":
        """Factory for exhausted (retry) result."""
        return cls(
            status=ProcessingStatus.EXHAUSTED,
            data=data or [],
            executed=False,
            error=error,
            source_guid=source_guid,
            recovery_metadata=recovery_metadata,
            source_snapshot=source_snapshot,
            input_record=input_record,
        )

    @classmethod
    def unprocessed(
        cls,
        data: list[dict[str, Any]],
        reason: str,
        *,
        source_guid: str | None = None,
        source_snapshot: dict[str, Any] | None = None,
        input_record: dict[str, Any] | None = None,
    ) -> "ProcessingResult":
        """Factory for unprocessed (upstream dead/failed/skipped) result."""
        return cls(
            status=ProcessingStatus.UNPROCESSED,
            data=data,
            executed=False,
            skip_reason=reason,
            source_guid=source_guid,
            source_snapshot=source_snapshot,
            input_record=input_record,
        )

    @classmethod
    def deferred(
        cls,
        task_id: str,
        *,
        source_guid: str | None = None,
        passthrough_fields: dict[str, Any] | None = None,
        source_snapshot: dict[str, Any] | None = None,
        input_record: dict[str, Any] | None = None,
    ) -> "ProcessingResult":
        """Factory for deferred (batch) result."""
        return cls(
            status=ProcessingStatus.DEFERRED,
            data=[],
            executed=False,
            node_id=task_id,
            source_guid=source_guid,
            passthrough_fields=passthrough_fields or {},
            source_snapshot=source_snapshot,
            input_record=input_record,
        )

    @property
    def task_id(self) -> str | None:
        """Batch task ID (only meaningful when status is DEFERRED)."""
        return self.node_id if self.status == ProcessingStatus.DEFERRED else None


@dataclass
class ProcessingContext:
    """Context object flowing through the processing pipeline."""

    agent_config: ActionConfigDict
    agent_name: str
    mode: RunMode = RunMode.ONLINE
    is_first_stage: bool = False
    source_data: list[dict[str, Any]] = field(default_factory=list)
    file_path: str | None = None
    output_directory: str | None = None
    # The name the caller stores this file's output under; the action's own reads of it
    # use the same. Not derivable from the two above, which give the bare name for a file
    # in a subdirectory and keep a staged file's own suffix.
    target_relative_path: str | None = None
    version_context: dict[str, Any] | None = None
    workflow_metadata: dict[str, Any] | None = None
    record_index: int = 0
    agent_indices: dict[str, int] | None = None
    dependency_configs: dict[str, Any] | None = None
    current_item: dict[str, Any] | None = None
    storage_backend: Optional["StorageBackend"] = None
    # Previous-stage output records (carry lineage). Distinct from source_data,
    # which holds records used for prompt context and scope inference.
    parent_records: list[dict[str, Any]] = field(default_factory=list)

    # Batch writes its output file once, at the end. When set, an exhaustion
    # policy of `raise` parks its error here instead of throwing mid-conversion,
    # and the caller raises it after the write. Online leaves this alone: it
    # persists per record, so there is nothing to defer for.
    defer_exhaustion: bool = False
    pending_exhaustion: Exception | None = None

    # Online stores a file after collecting it. When set, the dispositions the gate carries
    # a record from the stored file by (SUCCESS, PASSTHROUGH) wait here, and the caller
    # writes them once the file is stored. Written before it, a run stopped in between
    # left them vouching for the rows an earlier run had stored.
    defer_kept_dispositions: bool = False
    kept_dispositions: list["DispositionRow"] = field(default_factory=list)

    # Records whose disposition the collector could not store. Batch keeps their
    # `deferred` mark, which would otherwise be cleared to leave them holding nothing.
    dispositions_not_stored: set[str] = field(default_factory=set)
    # Set when a refused write held a failure. Online raises it once the file is stored:
    # it stamps no `deferred` a later run could settle the failure from, as batch does.
    failure_not_stored: Exception | None = None

    # Set by a FILE tool's run that carried nothing stored, so what it returns is the
    # file's whole answer, and what the actions below hold for the file is stale but for
    # rows built on rows the tool wrote again unchanged.
    replaces_file_whole: bool = False

    @property
    def action_name(self) -> str:
        """Get action name from config or agent_name."""
        return self.agent_config.get("agent_type", self.agent_name)
