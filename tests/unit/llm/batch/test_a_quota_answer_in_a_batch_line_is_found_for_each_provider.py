"""A batch result line that says the quota is used up is found, for each provider's line.

``quota_answers`` reads each failed line as ``is_quota_answer`` reads an online
error: its status and its text. The OpenAI line keeps the error code
(``insufficient_quota``), which is what tells a quota stop from a rate limit.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from ollama import ResponseError

from agent_actions.errors import BatchQuotaStop, ProviderQuotaStop, VendorAPIError
from agent_actions.llm.batch.services.shared import (
    leave_quota_answers,
    quota_answers,
    retrieve_and_reconcile,
    submit_recovery_batch,
)
from agent_actions.llm.providers.anthropic.batch_client import AnthropicBatchClient
from agent_actions.llm.providers.batch_base import BatchResult
from agent_actions.llm.providers.ollama.batch_client import OllamaBatchClient
from agent_actions.llm.providers.openai.batch_client import OpenAIBatchClient

CONFIG = {"model_name": "m", "agent_type": "act", "json_mode": False}


def _bare(cls: type) -> Any:
    return cls.__new__(cls)


def _openai(status: int, message: str, code: str | None) -> BatchResult:
    error: dict[str, Any] = {"message": message, "type": "x"}
    if code is not None:
        error["code"] = code
    line = {
        "custom_id": "r1",
        "response": {"status_code": status, "body": {"error": error}},
        "error": None,
    }
    return _bare(OpenAIBatchClient).parse_provider_response(line)


def _anthropic(error_type: str, message: str) -> BatchResult:
    line = {
        "custom_id": "r1",
        "result": {
            "type": "errored",
            "error": {"type": "error", "error": {"type": error_type, "message": message}},
        },
    }
    return _bare(AnthropicBatchClient).parse_provider_response(line)


def _ollama(failure: Exception) -> BatchResult:
    client = OllamaBatchClient(base_url="http://localhost:11434")
    client.client = MagicMock()
    client.client.chat.side_effect = failure
    (task,) = client.prepare_tasks(
        [{"target_id": "r1", "content": {"t": "x"}, "prompt": "p"}], CONFIG
    )
    return client.parse_provider_response(client._process_single_task(task, 0, 1))


QUOTA_LINES = {
    "openai insufficient_quota": (
        "openai",
        lambda: _openai(429, "You exceeded your current quota", "insufficient_quota"),
    ),
    "anthropic credit balance": (
        "anthropic",
        lambda: _anthropic("invalid_request_error", "Your credit balance is too low"),
    ),
    "ollama_cloud usage credits": (
        "ollama_cloud",
        lambda: _ollama(ResponseError("Add usage credits or subscribe", 403)),
    ),
    "any vendor, payment required": (
        "gemini",
        lambda: BatchResult(
            custom_id="r1", content=None, success=False, error="no", error_status=402
        ),
    ),
}

NOT_QUOTA_LINES = {
    "openai rate limit": (
        "openai",
        lambda: _openai(429, "Rate limit reached", "rate_limit_exceeded"),
    ),
    "anthropic bad request": (
        "anthropic",
        lambda: _anthropic("invalid_request_error", "bad schema"),
    ),
    "ollama_cloud too many requests": (
        "ollama_cloud",
        lambda: _ollama(ResponseError("too many requests", 429)),
    ),
}


@pytest.mark.parametrize("case", sorted(QUOTA_LINES))
def test_a_quota_line_stops_with_the_vendor_and_its_text(case):
    vendor, line = QUOTA_LINES[case]
    result = line()

    with pytest.raises(BatchQuotaStop) as stopped:
        leave_quota_answers(vendor, [result], keeps_answers=True)

    assert stopped.value.provider == vendor
    assert stopped.value.provider_message


@pytest.mark.parametrize("case", sorted(NOT_QUOTA_LINES))
def test_another_failed_line_is_not_a_quota_stop(case):
    vendor, line = NOT_QUOTA_LINES[case]

    assert quota_answers(vendor, [line()]) == []


def test_the_openai_line_keeps_its_code_once():
    assert (
        _openai(429, "Quota", "insufficient_quota").error == "HTTP 429: Quota (insufficient_quota)"
    )
    assert (
        _openai(429, "insufficient_quota: no credit", "insufficient_quota").error
        == "HTTP 429: insufficient_quota: no credit"
    )
    assert _openai(400, "Invalid schema", None).error == "HTTP 400: Invalid schema"


def test_a_retrieval_that_names_no_vendor_checks_nothing():
    provider = MagicMock()
    provider.retrieve_results.return_value = [
        BatchResult(custom_id="r1", content=None, success=False, error="no", error_status=402)
    ]

    results = retrieve_and_reconcile(provider, "batch-1", None)

    assert [r.custom_id for r in results] == ["r1"]


def _with_an_answer_and_a_quota_line() -> MagicMock:
    provider = MagicMock()
    provider.retrieve_results.return_value = [
        BatchResult(custom_id="r2", content={"a": 1}, success=True),
        _openai(429, "You exceeded your current quota", "insufficient_quota"),
    ]
    return provider


def test_a_quota_line_beside_an_answer_is_a_request_the_provider_did_not_reach():
    results = retrieve_and_reconcile(
        _with_an_answer_and_a_quota_line(), "batch-1", None, vendor="openai", agent_config=CONFIG
    )

    assert {r.custom_id: r.cut_short for r in results} == {"r2": False, "r1": True}


def test_a_quota_line_in_the_replies_to_side_calls_stops():
    with pytest.raises(BatchQuotaStop):
        retrieve_and_reconcile(
            _with_an_answer_and_a_quota_line(), "batch-1", None, vendor="openai"
        )


class _PaymentRequired(Exception):
    status_code = 402


def _refusing(error: Exception) -> MagicMock:
    provider = MagicMock()
    provider.submit_batch.side_effect = error
    return provider


def test_a_recovery_round_refused_for_quota_keeps_the_batches_of_the_file():
    cause = _PaymentRequired("Your credit balance is too low")
    refused = VendorAPIError("API error during batch submission", cause=cause)
    refused.__cause__ = cause

    with pytest.raises(ProviderQuotaStop) as stopped:
        submit_recovery_batch(
            _refusing(refused),
            {"model_vendor": "OpenAI"},
            tasks=[{"custom_id": "r1"}],
            batch_name="page.json_repair_1",
            output_directory=None,
        )

    assert stopped.value.provider == "openai"
    assert "credit balance" in stopped.value.provider_message
    assert not isinstance(stopped.value, BatchQuotaStop)


def test_a_recovery_round_refused_for_another_reason_raises_that_error():
    with pytest.raises(ConnectionError):
        submit_recovery_batch(
            _refusing(ConnectionError("reset")),
            {"model_vendor": "openai"},
            tasks=[{"custom_id": "r1"}],
            batch_name="page.json_repair_1",
            output_directory=None,
        )
