"""Base batch client interface for batch processing systems."""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_actions.config import sandbox
from agent_actions.config.path_config import resolve_project_root
from agent_actions.errors import BatchGoneError, ProcessingError, PromptTooLargeError
from agent_actions.llm.batch.core.batch_constants import BatchStatus
from agent_actions.llm.providers.client_base import warn_schema_without_json_mode
from agent_actions.llm.providers.error_wrapper import (
    NoAnswer,
    cut_off_parse_error,
    is_gone,
    unfinished_parse_error,
)
from agent_actions.llm.providers.generation_params import GENERATION_PARAMS
from agent_actions.output.response.config_fields import get_default
from agent_actions.prompt.cache_scope import (
    CACHE_POINTS_KEY,
    REQUEST_VARIES_PER_RECORD_KEY,
    SHARED_PROMPT_LEN_KEY,
    cache_points_of,
)
from agent_actions.prompt.context_block import context_block
from agent_actions.utils.constants import RECORD_GUID_KEY

if TYPE_CHECKING:
    from agent_actions.processing.types import RecoveryMetadata

logger = logging.getLogger(__name__)

# Set by ``prepare_tasks`` on a row it built no request for: the error online raises for
# that record's call. Whoever prepared the row fails the record with it, alone.
UNSENT_ERROR_KEY = "_unsent_error"

# Replaces each provider's cap on the requests in one batch.
BATCH_MAX_REQUESTS_ENV = "AGENT_ACTIONS_BATCH_MAX_REQUESTS"

# What a provider stamps on a result carrying no correlation id. It is not an
# identity: two of them are two records, so nothing may deduplicate on it.
# Namespaced so a real target_id cannot collide with it and inherit that rule.
UNIDENTIFIED_RECORD = "__agac_unidentified__"

_KNOWN_STATUSES = frozenset(status.value for status in BatchStatus)


def retry(
    max_attempts: int = 3,
    delay: float = 2.0,
    exceptions: tuple[type[Exception], ...] = (Exception,),
):
    """Simple retry decorator for batch operations; a sandbox run tries again with no wait."""

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if max_attempts < 1:
                return func(*args, **kwargs)
            last_exception = None
            for attempt in range(max_attempts):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_attempts - 1 and not sandbox.is_active():
                        time.sleep(delay * (attempt + 1))
            raise last_exception  # type: ignore[misc]

        return wrapper

    return decorator


@dataclass
class BatchTask:
    """Provider-agnostic representation of a batch task."""

    custom_id: str
    prompt: str
    user_content: str
    model_config: dict[str, Any]
    metadata: dict[str, Any] | None = None
    cache_prompt: bool = False
    shared_prompt_len: int | None = None
    """The length of the leading part of ``prompt`` every record shares; None means all of it."""
    cache_points: tuple[int, ...] = ()
    """The length of ``prompt`` before each cache point its request marks."""

    def json_mode(self, schema: dict[str, Any] | None) -> bool:
        """Whether the task's online twin is a JSON-mode call: it has a schema or asks for JSON."""
        return bool(schema or self.model_config.get("json_mode"))


@dataclass
class BatchResult:
    """Provider-agnostic representation of a batch result."""

    custom_id: str
    content: Any
    success: bool
    error: str | None = None
    # The HTTP status the provider answered this record's request with, when its line
    # says; what a retry reads to resend only what online would retry.
    error_status: int | None = None
    metadata: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    recovery_metadata: RecoveryMetadata | None = None  # From agent_actions.core.types
    # The expectation loop gave up on this record. Not a provider failure: it
    # reads as an exhausted record, as online's does.
    exhausted: bool = False
    # The answer as the model wrote it, before any JSON parse; None when it was not text.
    text: str | None = None
    # What a JSON-mode read of this line is, where the line cannot be read as an answer:
    # it holds none (content is None), or the output limit cut it off. In text mode a
    # line with no answer fails with ``error``, or with none goes to ``on_empty``.
    parse_error: str | None = None
    # Whether online's retry policy retries what this record ended with, where the client
    # knows the error online raises for it; None is decided from ``error_status``.
    retriable: bool | None = None
    # How online's text-mode call ends this answer, which holds no text (an Anthropic tool
    # answer alone); None when it holds text or the client does not say. Not persisted.
    no_text: NoAnswer | None = None
    # The provider ended the batch before it answered this request (`unreached`).
    cut_short: bool = False


def unreached(custom_id: str, how: str) -> BatchResult:
    """The result of a request in a batch its provider ended, *how*, before answering it."""
    return BatchResult(
        custom_id=custom_id,
        content=None,
        success=False,
        error=f"The provider ended the batch ({how}) before it answered this request",
        cut_short=True,
    )


def raise_unsent(rows: list[dict[str, Any]]) -> None:
    """Raise the first error ``prepare_tasks`` left on *rows*, for a caller that cannot fail one
    row."""
    for row in rows:
        if UNSENT_ERROR_KEY in row:
            raise row[UNSENT_ERROR_KEY]


def batch_task_bytes(task: Any) -> int:
    """The bytes *task* takes in a batch: its JSON line, newline included."""
    return len(json.dumps(task, default=str).encode("utf-8")) + 1


def batch_request_cap(provider: BaseBatchClient) -> int:
    """The most requests one batch to *provider* may hold."""
    cap = batch_request_cap_from_environment()
    return provider.max_batch_requests if cap is None else cap


def batch_request_cap_from_environment() -> int | None:
    """The cap ``AGENT_ACTIONS_BATCH_MAX_REQUESTS`` sets, None when it is unset or blank."""
    raw = os.environ.get(BATCH_MAX_REQUESTS_ENV, "").strip()
    if not raw:
        return None
    try:
        cap = int(raw)
    except ValueError:
        cap = 0
    if cap < 1:
        raise ValueError(
            f"{BATCH_MAX_REQUESTS_ENV} must be a whole number of 1 or more, not {raw!r}"
        )
    return cap


class BaseBatchClient(ABC):
    """Abstract base class for batch processing clients."""

    _configured_model: str | None = None
    # The most requests one batch may hold. A provider that documents no cap gets the
    # lowest cap another provider documents (OpenAI and Groq: 50,000).
    max_batch_requests: int = 50_000
    # The most bytes one batch may hold. A provider that documents no limit gets the
    # lowest limit another provider documents (Groq: 100 MB).
    max_batch_bytes: int = 100_000_000
    # The vendor's errors for a provider that could not answer now. A status check
    # raises them as ConnectionError, which its callers take as "ask again later".
    _transient_errors: tuple[type[Exception], ...] = ()

    def prepare_tasks(
        self, data: list[dict[str, Any]], agent_config: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Convert agent-actions data format to provider-specific task format (Template Method)."""
        from agent_actions.llm.realtime.services import ContextService

        self._configured_model = agent_config.get("model_name", self._get_default_model())

        tasks = []
        json_mode = agent_config.get("json_mode", get_default("json_mode"))
        if not json_mode and agent_config.get("compiled_schema") is not None:
            warn_schema_without_json_mode(agent_config)
        schema = agent_config.get("compiled_schema") if json_mode else None
        cache_prompt = self._caches_prompt(agent_config)
        marks_cache_points = self.marks_cache_points()

        for row in data:
            if "content" not in row:
                raise ValueError(
                    f"Record {row.get('target_id', row.get('id', '?'))} missing 'content' key. "
                    "Every record must have namespaced content in the additive model."
                )
            # A row of an action whose schema is chosen per record carries its own.
            row_schema = row.pop("compiled_schema", None)
            shared_prompt_len = row.pop(SHARED_PROMPT_LEN_KEY, None)
            cache_points = cache_points_of(row) if marks_cache_points else ()
            row.pop(CACHE_POINTS_KEY, None)
            # Read by the mock alone, before this; no request carries it.
            row.pop(RECORD_GUID_KEY, None)
            varies_per_record = row.pop(REQUEST_VARIES_PER_RECORD_KEY, False)
            prompt = row.get("prompt", agent_config.get("prompt", ""))
            batch_task = BatchTask(
                custom_id=row.get("target_id", row.get("id", "")),
                prompt=prompt,
                # Encoded by the function online's call uses, so both send the same text.
                user_content=str(
                    ContextService.prepare_context_data(
                        context_block(row["content"], agent_config, prompt), is_tool=False
                    )
                ),
                model_config={
                    "model_name": agent_config.get("model_name", self._get_default_model()),
                    "context_window": agent_config.get("context_window"),
                    "json_mode": json_mode,
                    # An unset setting is left out: each client then sends none, as online.
                    **{
                        key: agent_config[key]
                        for key in GENERATION_PARAMS
                        if agent_config.get(key) is not None
                    },
                },
                metadata=row,
                cache_prompt=cache_prompt and not varies_per_record,
                shared_prompt_len=shared_prompt_len,
                cache_points=cache_points,
            )
            task_schema = row_schema if row_schema is not None else schema
            try:
                provider_task = self.format_task_for_provider(
                    batch_task, task_schema if json_mode else None
                )
            except PromptTooLargeError as error:
                row[UNSENT_ERROR_KEY] = error
                continue
            tasks.append(provider_task)

        return tasks

    def _caches_prompt(self, agent_config: dict[str, Any]) -> bool:
        """Whether this call's tasks mark their prompt for prompt caching."""
        return False

    def marks_cache_points(self) -> bool:
        """Whether this client's requests mark the cache points a prompt template holds."""
        return False

    @abstractmethod
    def _get_default_model(self) -> str:
        """Return provider's default model name."""

    @abstractmethod
    def format_task_for_provider(
        self, batch_task: BatchTask, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Transform standardized BatchTask to provider-specific format."""

    def submit_batch(
        self, tasks: list[dict[str, Any]], batch_name: str, output_directory: str | None = None
    ) -> tuple[str, str]:
        """Submit a batch job to the provider (Template Method).

        Returns:
            Tuple of (batch_id, initial_status)
        """
        batch_dir = self._get_batch_directory(output_directory)
        input_file = self._prepare_batch_input_file(tasks, batch_dir, batch_name)
        logger.info("Submitting batch with %s tasks to %s...", len(tasks), self.__class__.__name__)
        batch_id, raw_status = self._submit_to_provider_api(input_file, batch_name)
        try:
            input_file.unlink(missing_ok=True)
        except OSError:
            logger.debug("Could not delete batch input file: %s", input_file)
        return batch_id, self._known_status(batch_id, raw_status)

    def check_status(self, batch_id: str) -> str:
        """Check the status of a batch job (Template Method)."""
        try:
            raw_status = self._fetch_status(batch_id)
            return self._known_status(batch_id, raw_status)
        except self._transient_errors as e:
            raise ConnectionError(
                f"The provider could not be asked about batch {batch_id}: {e}"
            ) from e
        except Exception as e:
            logger.error("Error checking batch %s: %s", batch_id, e)
            if is_gone(e):
                raise ProcessingError(
                    f"The provider does not know batch {batch_id}: it was deleted there, or it "
                    "was sent with the API key of another account. Give the key that sent it. If "
                    "the batch is deleted, start over with agac run --fresh "
                    "--abandon-in-flight: it clears every stored result of the workflow and "
                    f"sends all requests again, and they are paid again ({e})"
                ) from e
            raise

    def ended_early(self, batch_id: str) -> str | None:
        """How the provider ended the batch before every request had its turn (``expired``),
        for a client whose results leave out the requests not reached; None when it did not.

        Such a batch reads as completed when the provider kept answers of it.
        """
        return None

    @abstractmethod
    def _fetch_status(self, batch_id: str) -> str:
        """Fetch raw status from provider API."""

    @abstractmethod
    def _normalize_status(self, raw_status: str) -> str:
        """Normalize provider-specific status to standard format."""

    def _known_status(self, batch_id: str, raw_status: str) -> str:
        """The provider's status for the batch as a `BatchStatus` value, which is all the
        batch registry stores and acts on.

        One no mapping knows, as an SDK can add, is taken as still running, so the next
        run asks about it again: taken for an end, it would fail records the provider
        may still answer.
        """
        status = self._normalize_status(raw_status)
        if status in _KNOWN_STATUSES:
            return status
        logger.warning(
            "Batch %s: the provider reports status '%s', which agac does not know. It is "
            "taken as still running, and the provider is asked about it again on the next run",
            batch_id,
            raw_status,
        )
        return BatchStatus.IN_PROGRESS.value

    def retrieve_results(
        self, batch_id: str, output_directory: str | None = None
    ) -> list[BatchResult]:
        """Retrieve and parse results from a completed batch job (Template Method)."""
        # Fetch raw results with retry
        logger.info("Retrieving results for batch %s...", batch_id)

        @retry(max_attempts=3, delay=2.0)
        def _fetch_safe():
            return self._fetch_raw_results(batch_id)

        try:
            raw_results = _fetch_safe()
        except Exception as e:
            if is_gone(e):
                raise BatchGoneError(
                    f"The provider no longer has the results of batch {batch_id}: they were "
                    "deleted there, or it kept them for no longer. Retry the run to send its "
                    f"requests again; they are paid again ({e})"
                ) from e
            raise

        # Write to file, parse, then clean up
        if output_directory:
            result_file_path = self._write_results_to_file(batch_id, raw_results, output_directory)
            results = self._read_jsonl_file(result_file_path)
            try:
                result_file_path.unlink(missing_ok=True)
            except OSError:
                logger.debug("Could not delete batch result file: %s", result_file_path)
            return results

        batch_results = []
        lines = raw_results.decode("utf-8").strip().split("\n")
        for line_num, line in enumerate(lines, 1):
            if line.strip():
                try:
                    raw_result = json.loads(line)
                    batch_result = self.parse_provider_response(raw_result)
                    batch_results.append(batch_result)
                except json.JSONDecodeError as e:
                    logger.warning(
                        "JSON parsing error on line %d (%.120s): %s", line_num, line.strip(), e
                    )
                    batch_results.append(
                        BatchResult(
                            custom_id=f"error_line_{line_num}",
                            content=None,
                            success=False,
                            error=f"JSON parsing error: {e}",
                            metadata={"line_number": line_num, "raw_line": line[:500]},
                        )
                    )
        return batch_results

    def parse_provider_response(self, raw_response: Any) -> BatchResult:
        """Transform provider-specific response to standardized BatchResult (Template Method)."""
        # Extract custom_id
        custom_id = self._extract_custom_id(raw_response)

        ended = self._not_reached(raw_response)
        if ended:
            return unreached(custom_id, ended)

        error = self._extract_error_from_response(raw_response)
        if error:
            return BatchResult(
                custom_id=custom_id,
                content=None,
                success=False,
                error=error,
                error_status=self._extract_error_status(raw_response),
                retriable=self._extract_retriable(raw_response),
            )

        metadata = self._extract_metadata_from_response(raw_response)
        usage = self._extract_usage_from_response(raw_response)

        no_answer = self._no_answer(raw_response)
        if no_answer is not None:
            return BatchResult(
                custom_id=custom_id,
                content=None,
                success=True,
                error=str(no_answer.error) if no_answer.error is not None else None,
                metadata=metadata,
                usage=usage,
                parse_error=no_answer.parse_error,
                retriable=no_answer.retried,
            )

        # Extract successful response data
        content = self._extract_content_from_response(raw_response)
        text = content if isinstance(content, str) else self._answer_text(raw_response)

        # Parse JSON content if it's a string
        parse_error = None
        if isinstance(content, str):
            if self._answer_was_cut_off(raw_response):
                reasons = metadata or {}
                stop_reason = reasons.get("finish_reason") or reasons.get("stop_reason")
                parse_error = self._cut_off_parse_error(stop_reason, content)
            else:
                content = self._parse_json_content(content)

        return BatchResult(
            custom_id=custom_id,
            content=content,
            success=True,
            error=None,
            metadata=metadata,
            usage=usage,
            text=text,
            parse_error=parse_error,
            no_text=None if text is not None else self._no_text_answer(raw_response),
        )

    def _not_reached(self, _raw_response: Any) -> str | None:
        """How the batch ended before this line's request had its turn, for a provider that
        gives such a request a line; None for any other line."""
        return None

    def _no_answer(self, _raw_response: Any) -> NoAnswer | None:
        """How online ends a line the provider answered with no answer in it; None when it has
        one."""
        return None

    def _cut_off_parse_error(self, stop_reason: Any, _text: str) -> str:
        """The parse error online's JSON-mode call stores for an answer cut off at
        *stop_reason*."""
        return unfinished_parse_error(stop_reason) or cut_off_parse_error(stop_reason)

    def _answer_text(self, raw_response: Any) -> str | None:
        """The answer's text, for a provider whose content extraction already parsed it."""
        return None

    def _no_text_answer(self, _raw_response: Any) -> NoAnswer | None:
        """How online's text-mode call ends an answer that holds no text; None keeps it."""
        return None

    def _extract_custom_id(self, raw_response: Any) -> str:
        """Extract custom_id from response, or the sentinel if it carries none."""
        return self._get_attribute_or_key(  # type: ignore[no-any-return]
            raw_response, "custom_id", UNIDENTIFIED_RECORD
        )

    @abstractmethod
    def _extract_error_from_response(self, raw_response: Any) -> str | None:
        """Extract error message from response, or None if no error."""

    def _extract_error_status(self, raw_response: Any) -> int | None:
        """The HTTP status a failed line's request was answered with; None when it does not say."""
        return None

    def _extract_retriable(self, raw_response: Any) -> bool | None:
        """Whether online retries a failed line's failure; None when its status decides."""
        return None

    @abstractmethod
    def _extract_content_from_response(self, raw_response: Any) -> Any:
        """Extract main content from successful response."""

    @abstractmethod
    def _extract_metadata_from_response(self, raw_response: Any) -> dict[str, Any]:
        """Extract metadata from response (model name, finish_reason, etc.)."""

    @abstractmethod
    def _extract_usage_from_response(self, raw_response: Any) -> dict[str, Any] | None:
        """Extract token usage information from response."""

    def validate_config(self, agent_config: dict[str, Any]) -> tuple[bool, str | None]:
        """Validate agent configuration compatibility with this provider (Template Method)."""
        if not agent_config:
            return (False, "agent_config is required")

        return self._validate_provider_specific_config(agent_config)

    def _validate_provider_specific_config(
        self, _agent_config: dict[str, Any]
    ) -> tuple[bool, str | None]:
        """Perform provider-specific configuration validation. Override for custom checks."""
        return (True, None)

    def _get_batch_directory(
        self, output_directory: str | None = None, project_root: Path | None = None
    ) -> Path:
        """Get or create the batch directory."""
        from agent_actions.utils.path_utils import ensure_directory_exists

        if output_directory:
            batch_dir = Path(output_directory) / "batch"
        else:
            batch_dir = resolve_project_root(project_root) / "batch"
        ensure_directory_exists(batch_dir)
        return batch_dir

    def _write_jsonl_file(
        self, tasks: list[dict[str, Any]], batch_dir: Path, batch_name: str, provider_name: str
    ) -> Path:
        """Write tasks to JSONL file."""
        file_name = f"{Path(batch_name).stem}_{provider_name}_batch_input.jsonl"
        file_path = batch_dir / file_name
        with open(file_path, "w", encoding="utf-8") as file:
            for task in tasks:
                file.write(json.dumps(task) + "\n")
        logger.info("%s batch input file: %s", provider_name.title(), file_path)
        return file_path

    def _read_jsonl_file(self, file_path: Path) -> list[BatchResult]:
        """Read JSONL file and parse to BatchResults."""
        if not file_path.exists():
            from agent_actions.errors import (
                VendorAPIError,
            )

            raise VendorAPIError(
                vendor=self.__class__.__name__,
                endpoint="retrieve_results",
                context={
                    "message": "Batch output file not found",
                    "expected_path": str(file_path),
                },
            )
        batch_results = []
        with open(file_path, encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                if line.strip():
                    try:
                        raw_result = json.loads(line)
                        batch_result = self.parse_provider_response(raw_result)
                        batch_results.append(batch_result)
                    except json.JSONDecodeError as e:
                        logger.warning(
                            "JSON parsing error on line %d (%.120s): %s", line_num, line.strip(), e
                        )
                        batch_results.append(
                            BatchResult(
                                custom_id=f"error_line_{line_num}",
                                content=None,
                                success=False,
                                error=f"JSON parsing error: {e}",
                                metadata={"line_number": line_num, "raw_line": line[:100]},
                            )
                        )
        return batch_results

    def _answer_was_cut_off(self, _raw_response: Any) -> bool:
        """Whether the output limit or the provider stopped the answer; its text is kept unparsed.

        Parsing would guess the end of a half-written JSON. In JSON mode the unparsed
        text becomes a parse error, as online refuses to read such an answer.
        """
        return False

    def _parse_json_content(self, content_str: str) -> Any:
        """Parse JSON string from an LLM response.

        Handles markdown code fences and common malformations (trailing
        commas, unquoted keys) via the shared :func:`parse_llm_json`
        utility.  Returns the original string when all strategies fail;
        the caller decides how to handle it (e.g. wrapping in a
        ``_parse_error`` dict when ``json_mode=True``).
        """
        if not isinstance(content_str, str):
            return content_str  # type: ignore[unreachable]

        from agent_actions.utils.json_parsing import parse_llm_json

        parsed = parse_llm_json(content_str)
        # A reply that is one JSON string parses to a str as well; it stays as written.
        return content_str if isinstance(parsed, str) else parsed

    def _get_attribute_or_key(self, obj: Any, key: str, default: Any = None) -> Any:
        """
        Get value from object attribute or dict key.

        This helper eliminates repeated hasattr/isinstance checks,
        particularly in Anthropic provider's parse_provider_response().

        Args:
            obj: Object to extract value from (can be object or dict)
            key: Attribute name or dict key
            default: Default value if key not found

        Returns:
            Value from obj.key or obj[key], or default if not found
        """
        if hasattr(obj, key):
            return getattr(obj, key)
        if isinstance(obj, dict):
            return obj.get(key, default)
        return default

    def _write_results_to_file(
        self, batch_id: str, raw_results: bytes, output_directory: str | None = None
    ) -> Path:
        """
        Write raw results to JSONL file.

        This helper eliminates duplicated file writing logic across providers.

        Args:
            batch_id: Batch job ID (used for filename)
            raw_results: Raw results as bytes
            output_directory: Optional directory for results

        Returns:
            Path to written file
        """
        batch_dir = self._get_batch_directory(output_directory)
        result_file_name = self._get_result_file_name(batch_id)
        result_file_path = batch_dir / result_file_name

        with open(result_file_path, "wb") as f:
            f.write(raw_results)

        logger.info("Saved raw results to: %s", result_file_path)
        return result_file_path

    @abstractmethod
    def _get_result_file_name(self, batch_id: str) -> str:
        """
        Get the result file name for a batch.

        Subclasses MUST implement this to specify their result file naming convention.

        Args:
            batch_id: Batch job ID

        Returns:
            File name for results (e.g., "batch_123_results.jsonl")
        """

    @abstractmethod
    def _fetch_raw_results(self, batch_id: str) -> bytes:
        """
        Fetch raw results from provider API.

        Subclasses MUST implement this to call their provider's results API.

        Args:
            batch_id: Provider-specific batch job ID

        Returns:
            Raw results as bytes
        """

    @abstractmethod
    def _prepare_batch_input_file(
        self, tasks: list[dict[str, Any]], batch_dir: Path, batch_name: str
    ) -> Path:
        """
        Prepare batch input file.

        Subclasses MUST implement this to write tasks to a file in their provider's format.

        Args:
            tasks: List of provider-specific task dictionaries
            batch_dir: Directory to write file to
            batch_name: Base name for the batch

        Returns:
            Path to created input file
        """

    @abstractmethod
    def _submit_to_provider_api(self, input_file: Path, batch_name: str) -> tuple[str, str]:
        """
        Submit batch to provider API.

        Subclasses MUST implement this to call their provider's batch submission API.

        Args:
            input_file: Path to prepared input file
            batch_name: Name for the batch job

        Returns:
            Tuple of (batch_id, initial_status)
        """
