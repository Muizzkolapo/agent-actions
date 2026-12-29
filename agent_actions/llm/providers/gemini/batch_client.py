"""
Gemini Batch API client implementation.
"""

import hashlib
import json
import logging
import math
from pathlib import Path
from typing import Any

try:
    from google import genai
    from google.genai import errors as genai_errors
    from google.genai import types

    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]
from agent_actions.config.defaults import LLMDefaults
from agent_actions.llm.providers import capabilities
from agent_actions.llm.providers.error_wrapper import (
    HTTPX_TRANSPORT_ERRORS,
    NoAnswer,
    is_unfinished,
)
from agent_actions.llm.providers.generation_params import (
    extract_generation_params,
    reasoning_params,
)
from agent_actions.prompt.message_builder import MessageBuilder

from ..batch_base import UNIDENTIFIED_RECORD, BaseBatchClient, BatchTask

logger = logging.getLogger(__name__)

# Every state of the SDK's JobState. Paused, updating or being cancelled, a job has
# not ended, and only a later poll can say how it does.
_STATUS_MAPPING = {
    "JOB_STATE_UNSPECIFIED": "in_progress",
    "JOB_STATE_QUEUED": "in_progress",
    "JOB_STATE_PENDING": "in_progress",
    "JOB_STATE_RUNNING": "in_progress",
    "JOB_STATE_PAUSED": "in_progress",
    "JOB_STATE_UPDATING": "in_progress",
    "JOB_STATE_CANCELLING": "in_progress",
    "JOB_STATE_SUCCEEDED": "completed",
    # Its output holds the requests that succeeded; the rest are found missing.
    "JOB_STATE_PARTIALLY_SUCCEEDED": "completed",
    "JOB_STATE_FAILED": "failed",
    "JOB_STATE_EXPIRED": "failed",
    "JOB_STATE_CANCELLED": "cancelled",
}
_STATES_WITH_RESULTS = frozenset({"JOB_STATE_SUCCEEDED", "JOB_STATE_PARTIALLY_SUCCEEDED"})
_ENDED_EARLY = {
    "JOB_STATE_EXPIRED": "expired",
    "JOB_STATE_CANCELLED": "cancelled",
    "JOB_STATE_FAILED": "failed",
}


def _state_of(job: Any) -> str:
    """The job's state, partly succeeded for one ended early that names an output file."""
    state = str(job.state.name)
    dest = getattr(job, "dest", None)
    if state in _ENDED_EARLY and dest is not None and dest.file_name:
        return "JOB_STATE_PARTIALLY_SUCCEEDED"
    return state


# GenerateContentConfig fields a request carries beside generation_config, not in it.
_REQUEST_LEVEL_FIELDS = frozenset(
    {"safety_settings", "system_instruction", "tool_config", "cached_content", "labels"}
)


def _join_vendor_params(request: dict[str, Any], vendor_params: dict[str, Any] | None) -> None:
    """Put each ``vendor_params`` key where a batch request line carries it."""
    from agent_actions.llm.providers.gemini.client import GeminiClient

    for key, value in (vendor_params or {}).items():
        if key in GeminiClient.VENDOR_PARAMS.reserved:
            continue
        if key in _REQUEST_LEVEL_FIELDS:
            request[key] = value
        else:
            request.setdefault("generation_config", {})[key] = value


class GeminiBatchClient(BaseBatchClient):
    """
    Gemini Batch API implementation of the BaseBatchClient interface.

    Handles format transformations:
    - Input: BatchTask → Gemini task format
    - Output: Gemini response → BatchResult
    """

    def __init__(self, api_key: str | None = None):
        """Initialize Gemini client."""
        if not GEMINI_AVAILABLE:
            from agent_actions.errors import DependencyError

            raise DependencyError(
                "GeminiBatchProvider requires google-genai package",
                context={
                    "package": "google-genai",
                    "install_command": "uv pip install google-genai",
                    "vendor": "gemini",
                },
            )
        self.client = genai.Client(
            api_key=api_key,
            http_options={
                "api_version": "v1alpha",
                "timeout": math.ceil(LLMDefaults.REQUEST_TIMEOUT_SECONDS * 1000),
            },
        )
        # The SDK lets its transport's errors through unwrapped.
        self._transient_errors = (*HTTPX_TRANSPORT_ERRORS, genai_errors.ServerError)

    def format_task_for_provider(
        self, batch_task: BatchTask, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        Transform our BatchTask to Gemini's expected format.

        Gemini expects:
        {
            "key": "request-1",
            "request": {
                "contents": [{
                    "parts": [{
                        "text": "the prompt text online sends"
                    }]
                }],
                "generation_config": {
                    "max_output_tokens": 1000,
                    "response_mime_type": "application/json"
                }
            }
        }

        ``generation_config`` holds a temperature or ``max_output_tokens`` only when
        the action sets one; unset, it is left to the model, as online.
        """
        # The text online sends: in JSON mode it carries the schema and its rule.
        json_mode = batch_task.json_mode(schema)
        envelope = MessageBuilder.build(
            "gemini",
            batch_task.prompt,
            batch_task.user_content,
            schema=schema,
            json_mode=json_mode,
            context_window=batch_task.model_config.get("context_window"),
        )
        generation_config = extract_generation_params(
            batch_task.model_config, capabilities.GEMINI["request_keys"], stop_as_list=True
        )
        generation_config.update(reasoning_params("gemini", batch_task.model_config))
        # As online: JSON output, with the schema given in the prompt text.
        if json_mode:
            generation_config["response_mime_type"] = "application/json"
        request: dict[str, Any] = {"contents": [{"parts": [{"text": envelope.prompt_body}]}]}
        if generation_config:
            request["generation_config"] = generation_config
        _join_vendor_params(request, batch_task.model_config.get("vendor_params"))
        return {"key": batch_task.custom_id, "request": request}

    def _extract_custom_id(self, raw_response: dict[str, Any]) -> str:
        """Extract custom_id from Gemini response (uses 'key' instead)."""
        return raw_response.get("key", UNIDENTIFIED_RECORD)  # type: ignore[no-any-return]

    def _extract_error_from_response(self, raw_response: dict[str, Any]) -> str | None:
        """Extract error from Gemini response."""
        if "error" in raw_response:
            return str(raw_response["error"])
        return None

    def _extract_error_status(self, raw_response: dict[str, Any]) -> int | None:
        error = raw_response.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        return code if isinstance(code, int) else None

    @staticmethod
    def _first_candidate(raw_response: dict[str, Any]) -> dict[str, Any]:
        candidates = (raw_response.get("response") or {}).get("candidates") or [{}]
        return candidates[0] or {}

    def _answer_text_of(self, raw_response: dict[str, Any]) -> str:
        """The answer as the SDK's ``response.text`` reads it: its text parts joined, thoughts left
        out."""
        parts = (self._first_candidate(raw_response).get("content") or {}).get("parts") or []
        return "".join(
            part["text"]
            for part in parts
            if isinstance(part.get("text"), str) and not part.get("thought")
        )

    def _no_answer(self, raw_response: dict[str, Any]) -> NoAnswer | None:
        if self._answer_text_of(raw_response):
            return None
        from agent_actions.llm.providers.gemini.client import no_answer

        response_data = raw_response.get("response") or {}
        return no_answer(
            (response_data.get("promptFeedback") or {}).get("blockReason"),
            self._first_candidate(raw_response).get("finishReason"),
            response_data.get("modelVersion") or "",
        )

    def _answer_was_cut_off(self, raw_response: dict[str, Any]) -> bool:
        return is_unfinished(self._first_candidate(raw_response).get("finishReason"))

    def _extract_content_from_response(self, raw_response: dict[str, Any]) -> Any:
        """Extract content from Gemini response."""
        return self._answer_text_of(raw_response)

    def _extract_metadata_from_response(self, raw_response: dict[str, Any]) -> dict[str, Any]:
        """Extract metadata from Gemini response."""
        response_data = raw_response.get("response", {})
        candidates = response_data.get("candidates", [])
        return {
            "model_version": response_data.get("modelVersion"),
            "response_id": response_data.get("responseId"),
            "finish_reason": candidates[0].get("finishReason") if candidates else None,
        }

    def _extract_usage_from_response(self, raw_response: dict[str, Any]) -> dict[str, Any] | None:
        """Extract usage from Gemini response."""
        response_data = raw_response.get("response", {})
        usage_metadata = response_data.get("usageMetadata", {})
        candidates = usage_metadata.get("candidatesTokenCount")
        thoughts = usage_metadata.get("thoughtsTokenCount")
        # Thinking tokens are output: the total counts them, the candidates count does not.
        completion = (
            None
            if candidates is None and thoughts is None
            else (candidates or 0) + (thoughts or 0)
        )
        usage = {
            "total_tokens": usage_metadata.get("totalTokenCount"),
            "prompt_tokens": usage_metadata.get("promptTokenCount"),
            "completion_tokens": completion,
        }
        cached = usage_metadata.get("cachedContentTokenCount")
        if cached:
            usage["prompt_tokens_details"] = {"cached_tokens": cached}
        return usage

    def _get_default_model(self) -> str:
        """Return Gemini's default model."""
        return "gemini-3.8-flash"

    def _prepare_batch_input_file(
        self, tasks: list[dict[str, Any]], batch_dir: Path, batch_name: str
    ) -> Path:
        """Write tasks to JSONL file for Gemini."""
        stem = Path(batch_name).stem
        if not stem.isascii():
            # The SDK sends the file's name in an HTTP header, which takes ASCII alone.
            stem = hashlib.sha256(stem.encode()).hexdigest()[:16]
        file_name = f"{stem}_batch_input.json"
        file_path = batch_dir / file_name
        with open(file_path, "w", encoding="utf-8") as file:
            for task in tasks:
                file.write(json.dumps(task) + "\n")
        logger.info("Gemini batch file created at: %s", file_path)
        return file_path

    def _submit_to_provider_api(self, input_file: Path, batch_name: str) -> tuple[str, str]:
        """Submit batch to Gemini API."""
        try:
            logger.info("Uploading file: %s", input_file)
            uploaded_file = self.client.files.upload(
                file=str(input_file),
                config=types.UploadFileConfig(display_name=f"{batch_name}-batch-input"),
            )
            logger.info("Uploaded file: %s", uploaded_file.name)
            model_name = self._configured_model or self._get_default_model()
            batch_job = self.client.batches.create(
                model=model_name,
                src=uploaded_file.name,  # type: ignore[arg-type]
                config={"display_name": batch_name},  # type: ignore[arg-type]
            )
            logger.info("Gemini batch job created with ID: %s", batch_job.name)
            status = (
                batch_job.state.name if hasattr(batch_job.state, "name") else str(batch_job.state)  # type: ignore[union-attr]
            )
            return (batch_job.name, status)  # type: ignore[return-value]
        except Exception as e:
            from agent_actions.errors import VendorAPIError

            raise VendorAPIError(
                vendor="gemini",
                endpoint="batches.create",
                context={"message": "Failed to submit Gemini batch job", "batch_name": batch_name},
                cause=e,
            ) from e

    def _fetch_status(self, batch_id: str) -> str:
        """Fetch raw status from Gemini API."""
        batch_job = self.client.batches.get(name=batch_id)
        return _state_of(batch_job)

    def ended_early(self, batch_id: str) -> str | None:
        batch_job = self.client.batches.get(name=batch_id)
        return _ENDED_EARLY.get(str(batch_job.state.name))  # type: ignore[union-attr]

    def _normalize_status(self, raw_status: str) -> str:
        """Normalize Gemini status to standard format."""
        return _STATUS_MAPPING.get(raw_status, raw_status)

    def _get_result_file_name(self, batch_id: str) -> str:
        """Get result filename for Gemini."""
        return f"{batch_id.replace('/', '_')}_results.jsonl"

    def _fetch_raw_results(self, batch_id: str) -> bytes:
        """Fetch raw results from Gemini API."""
        batch_job = self.client.batches.get(name=batch_id)
        if _state_of(batch_job) not in _STATES_WITH_RESULTS:
            from agent_actions.errors import ValidationError

            raise ValidationError(
                "Batch job is not completed",
                context={"batch_id": batch_id, "status": batch_job.state.name, "vendor": "gemini"},  # type: ignore[union-attr]
            )

        result_file_name = batch_job.dest.file_name  # type: ignore[union-attr]
        if not result_file_name:
            from agent_actions.errors import ValidationError

            raise ValidationError(
                "Batch job has no output file", context={"batch_id": batch_id, "vendor": "gemini"}
            )

        logger.info("Results are in file: %s", result_file_name)
        logger.debug("Downloading result file content...")
        file_content_bytes = self.client.files.download(file=result_file_name)

        ended_early = str(batch_job.state.name) in _ENDED_EARLY  # type: ignore[union-attr]
        if not file_content_bytes and not ended_early:
            from agent_actions.errors import VendorAPIError

            raise VendorAPIError(
                vendor="gemini",
                endpoint="files.download",
                context={
                    "message": "Retrieved empty content from batch results",
                    "batch_id": batch_id,
                    "result_file_name": result_file_name,
                },
            )

        return file_content_bytes  # type: ignore[return-value, no-any-return]
