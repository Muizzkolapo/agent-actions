"""OpenAI and Groq keep the answers of a batch in one file and its failed requests in another.

A batch of which every request failed has no file of answers at all.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import httpx
import openai
import pytest

from agent_actions.errors import VendorAPIError
from agent_actions.llm.providers.groq.batch_client import GroqBatchClient
from agent_actions.llm.providers.openai.batch_client import OpenAIBatchClient

ANSWER = {
    "custom_id": "r1",
    "response": {
        "status_code": 200,
        "body": {"choices": [{"message": {"content": '{"a": "b"}'}, "finish_reason": "stop"}]},
    },
    "error": None,
}
REFUSED = {
    "custom_id": "r2",
    "response": {
        "status_code": 400,
        "body": {"error": {"message": "Too long", "code": "context_length_exceeded"}},
    },
    "error": None,
}
EXPIRED = {
    "custom_id": "r3",
    "response": None,
    "error": {"code": "batch_expired", "message": "This request could not be executed"},
}


def _client(cls: type, files: dict[str, list[dict[str, Any]] | Exception], status="completed"):
    client = cls(api_key="TEST-ONLY")

    def content(file_id):
        held = files[file_id]
        if isinstance(held, Exception):
            raise held
        text = "".join(json.dumps(line) + "\n" for line in held)
        return SimpleNamespace(read=text.encode)

    client.client = MagicMock()
    client.client.files.content.side_effect = content
    client.client.batches.retrieve.return_value = SimpleNamespace(
        id="b",
        status=status,
        output_file_id="answers" if "answers" in files else None,
        error_file_id="failures" if "failures" in files else None,
    )
    return client


def _http_error(status: int) -> openai.APIStatusError:
    response = httpx.Response(status, request=httpx.Request("GET", "http://localhost/files"))
    return openai.APIStatusError(f"status {status}", response=response, body=None)


pytestmark = pytest.mark.parametrize("cls", [OpenAIBatchClient, GroqBatchClient])


def test_a_failed_request_keeps_the_reason_and_status_of_the_provider(cls):
    client = _client(cls, {"answers": [ANSWER], "failures": [REFUSED]})

    answered, refused = client.retrieve_results("b", None)

    assert (answered.custom_id, answered.success) == ("r1", True)
    assert (refused.custom_id, refused.success) == ("r2", False)
    assert refused.error_status == 400
    assert "Too long" in refused.error and "context_length_exceeded" in refused.error


def test_a_batch_of_which_every_request_failed_is_read(cls):
    client = _client(cls, {"failures": [REFUSED]})

    assert [r.error_status for r in client.retrieve_results("b", None)] == [400]


def test_a_request_with_no_turn_in_an_expired_batch_did_not_fail(cls):
    client = _client(cls, {"answers": [ANSWER], "failures": [EXPIRED]}, status="expired")

    assert [r.cut_short for r in client.retrieve_results("b", None)] == [False, True]


def test_an_error_file_that_cannot_be_read_does_not_lose_the_answers(cls):
    client = _client(cls, {"answers": [ANSWER], "failures": _http_error(404)})

    assert [r.custom_id for r in client.retrieve_results("b", None)] == ["r1"]


@pytest.mark.parametrize("error", [ConnectionError("reset"), _http_error(503), _http_error(429)])
def test_an_error_file_that_cannot_be_read_now_is_read_later(cls, error, monkeypatch):
    """The refused requests were given up as if the provider had sent nothing back."""
    monkeypatch.setattr("agent_actions.llm.providers.batch_base.time.sleep", lambda _: None)
    files = {"answers": [ANSWER], "failures": error}
    client = _client(cls, files)

    with pytest.raises(Exception, match=str(error)):
        client.retrieve_results("b", None)
    files["failures"] = [REFUSED]

    assert [r.custom_id for r in client.retrieve_results("b", None)] == ["r1", "r2"]


def test_a_finished_batch_with_no_file_is_an_error(cls):
    with pytest.raises(VendorAPIError):
        _client(cls, {}).retrieve_results("b", None)
