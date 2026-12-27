"""
Groq Batch API client implementation.
"""

import logging
from pathlib import Path
from typing import Any

from agent_actions.llm.providers import capabilities
from agent_actions.llm.providers.generation_params import (
    extract_generation_params,
    reasoning_params,
)
from agent_actions.prompt.message_builder import MessageBuilder

from ..batch_base import BaseBatchClient, BatchTask
from ..mixins import OpenAIBatchObjectMixin, OpenAICompatibleResponseMixin

logger = logging.getLogger(__name__)


class GroqBatchClient(OpenAIBatchObjectMixin, OpenAICompatibleResponseMixin, BaseBatchClient):
    """
    Groq Batch API implementation of the BaseBatchClient interface.

    Handles format transformations:
    - Input: BatchTask -> Groq task format (OpenAI-compatible JSONL)
    - Output: Groq response -> BatchResult

    Features:
    - 50% cost discount for batch processing
    - Max 50,000 lines per file, 200MB max
    - Completion windows: 24h to 7 days
    """

    _vendor_label = "Groq"
    max_batch_requests = 50_000
    max_batch_bytes = 100_000_000

    # Every status of the SDK's batch types. One being cancelled has not ended yet. One that
    # expired, failed or was cancelled and holds answers reads as completed (`_status_of`).
    STATUS_MAPPING = {
        "validating": "validating",
        "in_progress": "in_progress",
        "finalizing": "finalizing",
        "cancelling": "in_progress",
        "completed": "completed",
        "failed": "failed",
        "expired": "failed",
        "cancelled": "cancelled",
    }

    def __init__(self, api_key: str | None = None):
        """
        Initialize Groq client with optional API key.

        Args:
            api_key: Groq API key
        """
        try:
            from groq import APIConnectionError, Groq, InternalServerError

            self.client = Groq(api_key=api_key)
            self._transient_errors = (APIConnectionError, InternalServerError)
        except ImportError as e:
            from agent_actions.errors import DependencyError

            raise DependencyError(
                "GroqBatchProvider requires groq package",
                context={
                    "package": "groq",
                    "install_command": "uv pip install groq",
                    "vendor": "groq",
                },
                cause=e,
            ) from e

    def _get_default_model(self) -> str:
        """Return Groq's default model."""
        return "openai/gpt-oss-120b"

    def format_task_for_provider(
        self, batch_task: BatchTask, schema: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        Transform our BatchTask to Groq's expected format.

        Groq expects (OpenAI-compatible):
        {
            "custom_id": "request-1",
            "method": "POST",
            "url": "/v1/chat/completions",
            "body": {
                "model": "openai/gpt-oss-120b",
                "messages": [...],
                "response_format": {...}  # if schema provided
            }
        }
        """
        model_name = batch_task.model_config.get("model_name", self._get_default_model())
        # The messages online sends.
        envelope = MessageBuilder.build(
            "groq",
            batch_task.prompt,
            batch_task.user_content,
            schema=schema,
            json_mode=batch_task.json_mode(schema),
            context_window=batch_task.model_config.get("context_window"),
        )
        body: dict[str, Any] = {
            "model": model_name,
            "messages": envelope.to_dicts(),
            **extract_generation_params(
                batch_task.model_config, capabilities.GROQ["request_keys"]
            ),
            **reasoning_params("groq", batch_task.model_config),
        }

        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": schema}
        elif batch_task.model_config.get("json_mode"):
            body["response_format"] = {"type": "json_object"}
        from agent_actions.llm.providers.groq.client import GroqClient

        GroqClient.VENDOR_PARAMS.apply_to_body(body, batch_task.model_config.get("vendor_params"))

        return {
            "custom_id": batch_task.custom_id,
            "method": "POST",
            "url": "/v1/chat/completions",
            "body": body,
        }

    def _prepare_batch_input_file(
        self, tasks: list[dict[str, Any]], batch_dir: Path, batch_name: str
    ) -> Path:
        """Write tasks to JSONL file for Groq."""
        return self._write_jsonl_file(tasks, batch_dir, batch_name, "groq")

    def _submit_to_provider_api(self, input_file: Path, batch_name: str) -> tuple[str, str]:
        """Submit batch to Groq API."""
        from agent_actions.errors import VendorAPIError

        try:
            # Upload file
            with open(input_file, "rb") as f:
                batch_file = self.client.files.create(file=f, purpose="batch")

            # Create batch job (24h default, can be up to 7 days)
            batch_job = self.client.batches.create(
                input_file_id=batch_file.id,  # type: ignore[arg-type]
                endpoint="/v1/chat/completions",
                completion_window="24h",
            )

            logger.info("Groq batch job created with ID: %s", batch_job.id)
            logger.info("Status: %s", batch_job.status)
            return (batch_job.id, batch_job.status)

        except Exception as e:
            raise VendorAPIError(
                vendor="groq",
                endpoint="batches.create",
                context={"message": "Failed to submit Groq batch job", "batch_name": batch_name},
                cause=e,
            ) from e

    def _fetch_status(self, batch_id: str) -> str:
        """Fetch raw status from Groq API."""
        batch_job = self.client.batches.retrieve(batch_id)
        return self._status_of(batch_job)

    def _normalize_status(self, raw_status: str) -> str:
        """Normalize Groq status to standard format."""
        return self.STATUS_MAPPING.get(raw_status, raw_status)

    def _get_result_file_name(self, batch_id: str) -> str:
        """Get result filename for Groq."""
        return f"{batch_id}_groq_results.jsonl"

    def _fetch_raw_results(self, batch_id: str) -> bytes:
        """Fetch raw results from Groq API."""
        from agent_actions.errors import ValidationError, VendorAPIError

        batch_job = self.client.batches.retrieve(batch_id)
        if self._status_of(batch_job) != "completed":
            raise ValidationError(
                "Batch job is not completed",
                context={"batch_id": batch_id, "status": batch_job.status, "vendor": "groq"},
            )

        result_file_id = batch_job.output_file_id
        if not result_file_id:
            error_file_id = getattr(batch_job, "error_file_id", None)
            raise VendorAPIError(
                vendor="groq",
                endpoint="batches.retrieve",
                context={
                    "message": "Batch completed but has no output file",
                    "batch_id": batch_id,
                    "error_file_id": error_file_id,
                },
            )

        result_content = self.client.files.content(result_file_id).read()
        if not result_content and batch_job.status == "completed":
            raise VendorAPIError(
                vendor="groq",
                endpoint="files.content",
                context={
                    "message": "Retrieved empty content from batch results",
                    "batch_id": batch_id,
                },
            )

        return result_content  # type: ignore[no-any-return]

    def _extract_metadata_from_response(self, raw_response: dict[str, Any]) -> dict[str, Any]:
        """Extract metadata from Groq response with Groq-specific fields."""
        # Get base metadata from mixin
        metadata = super()._extract_metadata_from_response(raw_response)
        # Add Groq-specific fields if response body exists
        response_data = raw_response.get("response", {})
        response_body = response_data.get("body")
        if response_body:
            metadata["created"] = response_body.get("created")
            metadata["system_fingerprint"] = response_body.get("system_fingerprint")
        return metadata
