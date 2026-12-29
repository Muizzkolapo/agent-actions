"""Processing and transformation errors."""

from agent_actions.errors.base import AgentActionsError


class ProcessingError(AgentActionsError):
    """Base exception for processing operations."""

    pass


class TransformationError(ProcessingError):
    """Raised when data transformation fails."""

    pass


class GenerationError(ProcessingError):
    """Raised when data generation fails."""

    pass


class WorkflowError(ProcessingError):
    """Raised when an error occurs in workflow processing."""

    pass


class SerializationError(ProcessingError):
    """Raised when serialization/deserialization fails."""

    pass


class GuardNotAppliedError(ProcessingError):
    """Raised when a guard could not be put to a record, so the record has no verdict."""

    pass


class EmptyOutputError(ProcessingError):
    """Raised when an action produces empty output and on_empty=error."""

    pass


class BatchEndedEarlyError(ProcessingError):
    """Raised once a batch's answers are stored, when its provider ended it with requests
    unanswered. The next run sends only those."""

    pass


class BatchGoneError(BatchEndedEarlyError):
    """Raised when the provider no longer has the results of a batch that ended."""

    pass


class DispositionsNotStoredError(ProcessingError):
    """Raised when the store refused the failure dispositions of an online run's records.

    Without them `agac retry` cannot find those records, so the action fails instead.
    """

    pass


class SchemaDispatchError(ProcessingError):
    """Raised when a record's ``schema: dispatch_task(...)`` cannot give it a schema.

    The function chose for one record, so the failure is that record's alone.
    """

    pass
