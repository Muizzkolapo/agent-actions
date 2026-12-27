"""Centralized error exports for agent-actions."""

# Base error
from agent_actions.errors.base import (
    AgentActionsError,
    enrich_exception_context,
    exhaustion_halt,
    get_error_detail,
    raised_by_exhaustion_policy,
    raised_by_terminal_failure,
    terminal_failure,
)

# Classification
from agent_actions.errors.classification import (
    every_file_failed,
    every_record_failed,
    is_action_fatal,
    is_submission_refused,
    mark_action_fatal,
    mark_every_file_failed,
    mark_every_record_failed,
    mark_submission_refused,
)

# Common errors
from agent_actions.errors.common import InvalidParameterError

# Configuration errors
from agent_actions.errors.configuration import (
    AgentNotFoundError,
    ConfigurationError,
    ConfigValidationError,
    DuplicateFunctionError,
    FunctionNotFoundError,
    GuardNotEvaluatedError,
    ProjectNotFoundError,
    RecordContextError,
    UDFLoadError,
)

# External service errors
from agent_actions.errors.external_services import (
    AnthropicError,
    BatchQuotaStop,
    ExternalServiceError,
    NetworkError,
    PromptTooLargeError,
    ProviderQuotaStop,
    QuotaExceededError,
    RateLimitError,
    ResponseTruncatedError,
    VendorAPIError,
)

# File system errors
from agent_actions.errors.filesystem import (
    DirectoryError,
    FileLoadError,
    FileSystemError,
    FileWriteError,
)

# Operational errors
from agent_actions.errors.operations import (
    AgentExecutionError,
    OperationalError,
    TemplateRenderingError,
    TemplateVariableError,
)

# Pre-flight validation errors
from agent_actions.errors.preflight import (
    ContextStructureError,
    PathValidationError,
    PreFlightValidationError,
    VendorConfigError,
)

# Processing errors
from agent_actions.errors.processing import (
    BatchEndedEarlyError,
    BatchGoneError,
    DispositionsNotStoredError,
    EmptyOutputError,
    GenerationError,
    GuardNotAppliedError,
    ProcessingError,
    SerializationError,
    TransformationError,
    WorkflowError,
)

# Resource errors
from agent_actions.errors.resources import (
    DependencyError,
    ResourceError,
    RunInProgressError,
)

# Validation errors
from agent_actions.errors.validation import (
    AmbiguousAgentName,
    DataValidationError,
    MissingSourceGuidError,
    PromptValidationError,
    SchemaValidationError,
    ValidationError,
)

__all__ = [
    # Base
    "AgentActionsError",
    "enrich_exception_context",
    "exhaustion_halt",
    "get_error_detail",
    "raised_by_exhaustion_policy",
    "raised_by_terminal_failure",
    "terminal_failure",
    # Classification
    "every_file_failed",
    "every_record_failed",
    "is_action_fatal",
    "is_submission_refused",
    "mark_action_fatal",
    "mark_every_file_failed",
    "mark_every_record_failed",
    "mark_submission_refused",
    # Common
    "InvalidParameterError",
    # Configuration
    "ConfigurationError",
    "ConfigValidationError",
    "DuplicateFunctionError",
    "FunctionNotFoundError",
    "UDFLoadError",
    "AgentNotFoundError",
    "ProjectNotFoundError",
    "RecordContextError",
    "GuardNotEvaluatedError",
    # Validation
    "ValidationError",
    "PromptValidationError",
    "DataValidationError",
    "MissingSourceGuidError",
    "SchemaValidationError",
    "AmbiguousAgentName",
    # Processing
    "ProcessingError",
    "BatchEndedEarlyError",
    "BatchGoneError",
    "DispositionsNotStoredError",
    "TransformationError",
    "GenerationError",
    "GuardNotAppliedError",
    "WorkflowError",
    "SerializationError",
    "EmptyOutputError",
    # External Services
    "ExternalServiceError",
    "VendorAPIError",
    "AnthropicError",
    "NetworkError",
    "BatchQuotaStop",
    "ProviderQuotaStop",
    "QuotaExceededError",
    "RateLimitError",
    "PromptTooLargeError",
    "ResponseTruncatedError",
    # File System
    "FileSystemError",
    "FileLoadError",
    "FileWriteError",
    "DirectoryError",
    # Resources
    "ResourceError",
    "DependencyError",
    "RunInProgressError",
    # Operations
    "OperationalError",
    "AgentExecutionError",
    "TemplateRenderingError",
    "TemplateVariableError",
    # Pre-flight validation
    "PreFlightValidationError",
    "ContextStructureError",
    "VendorConfigError",
    "PathValidationError",
]
