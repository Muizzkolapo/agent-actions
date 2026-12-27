"""Serialization/deserialization utilities for batch results."""

from typing import Any

from agent_actions.llm.providers.batch_base import BatchResult
from agent_actions.processing.types import RecoveryMetadata, RetryMetadata


def serialize_results(results: list[BatchResult]) -> list[dict[str, Any]]:
    """Serialize BatchResult objects for JSON persistence.

    ``text`` is left out: only the reading of a side batch uses it, in the pass that
    retrieved it, and a record's text would otherwise be stored beside its content.

    Args:
        results: Batch results to serialize

    Returns:
        List of dicts suitable for JSON serialization
    """
    serialized = []
    for r in results:
        d: dict[str, Any] = {
            "custom_id": r.custom_id,
            "content": r.content,
            "success": r.success,
        }
        if r.error:
            # Without this a failure carried across a deferred round arrives with
            # error=None and reports a generic "Batch processing failed" instead
            # of what the provider actually said.
            d["error"] = r.error
        if r.error_status is not None:
            d["error_status"] = r.error_status
        if r.retriable is not None:
            d["retriable"] = r.retriable
        if r.metadata:
            d["metadata"] = r.metadata
        if r.usage:
            d["usage"] = r.usage
        if r.recovery_metadata:
            d["recovery_metadata"] = r.recovery_metadata.to_dict()
        if r.exhausted:
            d["exhausted"] = True
        if r.cut_short:
            d["cut_short"] = True
        serialized.append(d)
    return serialized


def deserialize_results(data: list[dict[str, Any]]) -> list[BatchResult]:
    """Deserialize BatchResult objects from JSON.

    Args:
        data: List of dicts from JSON

    Returns:
        List of BatchResult objects
    """
    results = []
    for d in data:
        recovery = None
        if d.get("recovery_metadata"):
            from agent_actions.processing.types import (
                EvaluationMetadata,
                ExpectationsMetadata,
            )

            rm = d["recovery_metadata"]
            retry = None
            evaluation = None
            expectations = None
            if rm.get("retry"):
                retry = RetryMetadata(**rm["retry"])
            if rm.get("evaluation"):
                evaluation = EvaluationMetadata(**rm["evaluation"])
            if rm.get("expectations"):
                expectations = ExpectationsMetadata(**rm["expectations"])
            recovery = RecoveryMetadata(
                retry=retry,
                evaluation=evaluation,
                expectations=expectations,
            )

        result = BatchResult(
            custom_id=d["custom_id"],
            content=d["content"],
            success=d["success"],
            error=d.get("error"),
            error_status=d.get("error_status"),
            retriable=d.get("retriable"),
            metadata=d.get("metadata"),
            usage=d.get("usage"),
            exhausted=d.get("exhausted", False),
            cut_short=d.get("cut_short", False),
        )
        result.recovery_metadata = recovery
        results.append(result)
    return results
