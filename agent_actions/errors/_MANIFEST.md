# Errors Manifest

**[> Architecture Guide (ARCHITECTURE.md)](ARCHITECTURE.md)** — error hierarchy, retry vs terminal classification, propagation patterns, invariants.

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `base.py` | Module | Base exception classes for agent-actions. `AgentActionsError.__init__` defensively copies `context` (`dict(context) if context else {}`), preventing mutation by callers — inherited by all subclasses. | `utilities` |
| `AgentActionsError` | Class | Base exception for all agent-actions errors. | - |
| &nbsp;&nbsp;&nbsp;&nbsp;└─ `detailed_str` | Method | Return message with full context dict — use at debug/event boundaries. | - |
| `enrich_exception_context` | Function | Attach key-value context to any exception. For `AgentActionsError`, updates `.context` directly. For other exceptions, creates `.context` if missing or non-dict. | - |
| `get_error_detail` | Function | Return `detailed_str()` for `AgentActionsError`, else `str()`. Use instead of `str(error)` at structured-logging boundaries. | - |
| `terminal_failure` | Function | Build the `RuntimeError` raised when none of an action's records succeeded, tagged so a batch check records the action failed instead of re-raising it for the next run to re-poll. | - |
| `raised_by_terminal_failure` | Function | True if any error in the chain was built by `terminal_failure`. | - |
| `classification.py` | Module | Declares and detects errors fatal to a whole action, as opposed to one input, a batch the provider refused, the error a file raises when every one of its records was reached and failed (`mark_every_record_failed`, `every_record_failed`), and the error a pass raises when every input file failed that way, none to an error fatal to the action (`mark_every_file_failed`, `every_file_failed`). | `errors` |
| `mark_action_fatal` | Function | Tag an error as fatal to the whole action rather than one input. Called where the failure is understood: the record and file processing loops that re-raise instead of tombstoning, the template renderer, the target writer when the store fails to write a file, batch submission, whose refused batch would otherwise let the action complete on its other files' batches, every raise of `ExpectationConfigurationError` (an `expect:` block that cannot be resolved), the refusal of an unknown recovery type or phase (`UnknownRecoveryState`), the batch registry's cache check (a safety check not reached in practice: a missing or corrupt registry loads as empty), an SQLite store that is not open, and the batch collect pass when a failed file's records cannot be marked failed. A loop that declares nothing keeps its failures per-item. | - |
| `is_action_fatal` | Function | True if any error in the chain was marked, or came from an `on_exhausted: raise` policy. Searches the chain because each layer wraps on the way up. The batch collect pass (`process_all_batch_results`) stops on this and on a policy halt only, never on an error's type: a bare RuntimeError a provider's SDK raises for one file fails that file. | - |
| `mark_submission_refused` | Function | Tag an error as a batch the provider did not take, so nothing was sent or stored. Called by batch submission. | - |
| `is_submission_refused` | Function | True if any error in the chain was marked refused. The executor reads it to name, in a warning, the files whose batches the failed action leaves uncollected. | - |
| `common.py` | Module | Common errors used across multiple domains. | `errors` |
| `InvalidParameterError` | Class | Raised when invalid or missing parameters are provided. | - |
| `configuration.py` | Module | Configuration-related errors. `ConfigurationError.__init__` guards `config_key` with `config_key or message or "<no key>"` to ensure the interpolated key is never `None`. | `errors` |
| `ConfigurationError` | Class | Base exception for configuration-related errors. | - |
| `ConfigValidationError` | Class | Raised when configuration validation fails. | - |
| `StoreFormatError` | Class | Raised when a store records a storage format other than the one this version writes. The message names the store and `agac clean -w <workflow> --all`. | - |
| `DuplicateFunctionError` | Class | Raised when duplicate @udf_tool function names are detected. | - |
| `FunctionNotFoundError` | Class | Raised when a UDF is not found in the registry. | - |
| `UDFLoadError` | Class | Raised when a UDF module fails to load. `DISCOVERY_SENTINEL` class attribute marks failures of the user-code directory itself (vs. a specific module import), so formatters can render directory-appropriate messages. | - |
| `AgentNotFoundError` | Class | Raised when a specified agent cannot be found. | - |
| `ProjectNotFoundError` | Class | Raised when a command requires being in a project but agent_actions.yml is not found. | - |
| `external_services.py` | Module | External service and vendor API errors. `ExternalServiceError.__init__` guards `endpoint` with `endpoint or "<unknown>"` before interpolation. `ResponseTruncatedError` (a `VendorAPIError`) is a response the output budget or the context window cut off before any answer; the retry policy retries it. `QuotaExceededError` (a `VendorAPIError`) is a provider's answer that the account's quota, credit or balance is used up, which nothing retries; `ProviderQuotaStop` is what a run raises on it; `BatchQuotaStop` (a `ProviderQuotaStop`) is the one raised for a quota answer in a batch's results or a refused recovery round. | `errors` |
| `ExternalServiceError` | Class | Base exception for external service interactions. | - |
| `VendorAPIError` | Class | Raised when an error occurs during a call to a vendor's API. | - |
| `AnthropicError` | Class | Specific error for Anthropic API failures. | - |
| `NetworkError` | Class | Raised when network-related errors occur (timeout, connection, etc). | - |
| `RateLimitError` | Class | Raised when API rate limits are exceeded. | - |
| `QuotaExceededError` | Class | Raised when the provider says the account's quota, credit or balance is used up. Not retriable. `provider_message` is the provider's own text. | - |
| `ProviderQuotaStop` | Class | A `BaseException`, not an `Exception`, that ends the run when a provider's quota is used up, as an interrupt ends it: the handlers that fail a record, a file or an action on an error do not see it, so a record without an answer keeps no disposition and the next run resumes it. Carries `provider` and `provider_message`; its text is the one message the run ends with. | - |
| `BatchQuotaStop` | Class | A `ProviderQuotaStop` raised for a quota answer in a batch's result lines, or for a retry, repair or side batch the provider refused for quota. The collect pass catches only this one to forget the file's batches, so the next run sends the file again; any other quota stop raised while a file is collected (an online judge call in finalize) leaves the batch in the registry. | - |
| `filesystem.py` | Module | File system operation errors. | `errors` |
| `FileSystemError` | Class | Base exception for file system operations. | - |
| `FileLoadError` | Class | Raised when a file cannot be loaded. | - |
| `FileWriteError` | Class | Raised when a file cannot be written. | - |
| `DirectoryError` | Class | Raised when directory operations fail. | - |
| `operations.py` | Module | Operational errors for agent execution and template rendering. | `errors` |
| `OperationalError` | Class | Base exception for operational errors. | - |
| `AgentExecutionError` | Class | Raised when an error occurs during agent execution. | - |
| `TemplateRenderingError` | Class | Raised when an error occurs during template rendering. | - |
| `TemplateVariableError` | Class | Raised when Jinja2 template references undefined variables. Includes namespace context for enhanced error messages; `detail` is appended to the message. Its context names the action whose template failed as `action_name`. | - |
| &nbsp;&nbsp;&nbsp;&nbsp;└─ `namespace_context` | Attr | Dict mapping namespace names to available fields for diagnostic output. | - |
| &nbsp;&nbsp;&nbsp;&nbsp;└─ `template_line` | Attr | Line number in template where error occurred (for syntax errors). | - |
| &nbsp;&nbsp;&nbsp;&nbsp;└─ `field_context_metadata` | Attr | Metadata about stored vs loaded fields per namespace (for enhanced diagnostics). | - |
| &nbsp;&nbsp;&nbsp;&nbsp;└─ `storage_hints` | Attr | Dict mapping variable names to storage info when field exists in storage but wasn't loaded. | - |
| `preflight.py` | Module | Pre-flight validation errors for unified batch/online error handling. | `errors` |
| `_render_sections` | Function | Render a user-friendly multi-section error message from (label, value) pairs. | - |
| `PreFlightValidationError` | Class | Base exception for all pre-flight validation errors. | - |
| &nbsp;&nbsp;&nbsp;&nbsp;└─ `format_user_message` | Method | Format a user-friendly error message with all details. | - |
| `ContextStructureError` | Class | Raised when context data structure doesn't match expected schema. | - |
| `VendorConfigError` | Class | Raised when vendor configuration is invalid or incompatible. | - |
| `PathValidationError` | Class | Raised when file or directory paths are invalid or inaccessible. | - |
| `processing.py` | Module | Processing and transformation errors. | `errors` |
| `ProcessingError` | Class | Base exception for processing operations. | - |
| `BatchEndedEarlyError` | Class | A provider ended a batch before it answered every request; raised once the answers it holds are written. | - |
| `TransformationError` | Class | Raised when data transformation fails. | - |
| `GenerationError` | Class | Raised when data generation fails. | - |
| `WorkflowError` | Class | Raised when an error occurs in workflow processing. | - |
| `SerializationError` | Class | Raised when serialization/deserialization fails. | - |
| `GuardNotAppliedError` | Class | Raised when a guard could not be put to a record, so the record has no verdict and is not passed to the action. | - |
| `GuardNotEvaluatedError` | Class | A `RecordContextError`: a condition guard gave no verdict on one record within its time. Online, batch and file mode fail that record alone with the message as its reason. | - |
| `EmptyOutputError` | Class | Raised when an action produces empty output and on_empty=error. | - |
| `DispositionsNotStoredError` | Class | Raised, marked action-fatal, when the store refused the failure dispositions of an online run's records, so `agac retry` could not find them; the action fails with the store error instead. | - |
| `resources.py` | Module | Resource-related errors (memory, dependencies, etc). | `errors` |
| `ResourceError` | Class | Base exception for resource-related errors. | - |
| `DependencyError` | Class | Raised when a required dependency is not provided or cannot be loaded. | - |
| `RunInProgressError` | Class | Raised by `storage.run_lock.hold_run_lock` when another process holds the workflow's run lock: a second `agac run` or `agac retry` of the workflow. | - |
| `validation.py` | Module | Validation-related errors. | `errors` |
| `ValidationError` | Class | Base exception for validation failures. | - |
| `PromptValidationError` | Class | Raised when prompt validation fails. | - |
| `DataValidationError` | Class | Raised when data validation fails. | - |
| `MissingSourceGuidError` | Class | `DataValidationError` raised by `TaskPreparer.prepare` for a record below the first stage that arrived without a source_guid, once the guard has passed it and before anything is rendered, traced or sent. Per record: online fails that record, batch marks it a preparation failure, and the batch preflight passes over it. | - |
| `SchemaValidationError` | Class | Raised when schema validation fails. | - |

## Project Surface

No direct project surface. Consumed internally by config, validation, workflow, processing, llm, prompt, input, output, cli, logging.

## Dependencies

| Package | Direction | Why |
|---------|-----------|-----|
| `agent_actions/config` | inbound | Config module raises `ConfigurationError`, `ConfigValidationError`, `FileSystemError`. |
| `agent_actions/validation` | inbound | Validators raise `SchemaValidationError`, `ValidationError`, and preflight errors. |
| `agent_actions/workflow` | inbound | Workflow execution raises `WorkflowError`, `AgentExecutionError`, `ProcessingError`, and the online pipelines `DispositionsNotStoredError`. |
| `agent_actions/llm` | inbound | LLM providers raise `VendorAPIError`, `AnthropicError`, `RateLimitError`, `QuotaExceededError`, `NetworkError`; the client call and batch submission raise `ProviderQuotaStop`; a batch collect raises `BatchQuotaStop`. |
| `agent_actions/prompt` | inbound | Prompt rendering raises `TemplateRenderingError`, `TemplateVariableError`. |
| `agent_actions/input` | inbound | Loaders raise `FileLoadError`, `UDFLoadError`, `DuplicateFunctionError`. The guard evaluator raises `GuardNotAppliedError` and `GuardNotEvaluatedError`. |
| `agent_actions/output` | inbound | Output processing raises `SerializationError`, `TransformationError`, `EmptyOutputError`. |
| `agent_actions/cli` | inbound | CLI catches and formats all error types. |
| `agent_actions/logging` | inbound | Error translator and formatters consume error hierarchy. |
| `agent_actions/storage` | inbound | Storage backends raise `FileSystemError` subclasses; the SQLite backend declares a store that is not open fatal with `mark_action_fatal`. |
| `agent_actions/expectations` | inbound | `service.py` raises `ExpectationConfigurationError`, a `ConfigurationError`, declared fatal with `mark_action_fatal`. |
| `agent_actions/utils` | outbound | `AgentActionsError.detailed_str` uses `safe_format.format_exception_context`. |
