"""A response the output budget cut off before any answer names its stop reason, and retries.

A model that thinks first can spend the whole budget thinking. The record used to fail
at its first attempt with "Empty response content from Anthropic API", which did not say
why, and the error was not retriable.

An answer that fills the model's context window is cut off too, and max_tokens does not help it.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import anthropic
import pytest
from ollama import ChatResponse, Message

from agent_actions.errors import ResponseTruncatedError, VendorAPIError
from agent_actions.llm.providers import client_base
from agent_actions.llm.providers.anthropic.client import AnthropicClient
from agent_actions.llm.providers.cohere.client import CohereClient
from agent_actions.llm.providers.error_wrapper import unfinished_parse_error
from agent_actions.llm.providers.gemini.client import GeminiClient
from agent_actions.llm.providers.groq.client import GroqClient
from agent_actions.llm.providers.ollama.client import OllamaLocalClient
from agent_actions.llm.providers.openai.client import OpenAIClient
from agent_actions.processing.recovery.retry import classify_error, is_retriable_error
from tests._support.sdk_http import http_library

CONFIG = {"model_name": "m", "agent_type": "act"}
WINDOW_FULL = "model_context_window_exceeded"
WINDOW_FULL_ADVICE = "send less text, or use a model with a larger context window"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(client_base, "_client_cache", {})
    with patch(
        "agent_actions.output.response.response_builder.ResponseBuilder.record_usage_and_event"
    ):
        yield


def _anthropic(stop_reason: str) -> Any:
    with patch("anthropic.Anthropic") as sdk:
        thinking_only = SimpleNamespace(thinking="...")
        sdk.return_value.messages.create.return_value = MagicMock(
            content=[thinking_only], stop_reason=stop_reason
        )
        return AnthropicClient.call_non_json("k", CONFIG, "p", {"t": "x"})


def _openai_style(path: str, client: Any, finish_reason: str) -> Any:
    with patch(path) as sdk:
        choice = MagicMock(finish_reason=finish_reason)
        choice.message.content = None
        choice.message.refusal = None
        sdk.return_value.chat.completions.create.return_value = MagicMock(choices=[choice])
        return client.call_non_json("k", CONFIG, "p", {"t": "x"})


def _gemini(finish_reason: Any) -> Any:
    with patch("agent_actions.llm.providers.gemini.client._build_client") as build:
        build.return_value.models.generate_content.return_value = MagicMock(
            text=None, candidates=[MagicMock(finish_reason=finish_reason)]
        )
        return GeminiClient.call_non_json("k", CONFIG, "p", {"t": "x"})


def _cohere(finish_reason: str) -> Any:
    with patch("cohere.ClientV2") as sdk:
        sdk.return_value.chat.return_value = MagicMock(
            message=MagicMock(content=[]), finish_reason=finish_reason
        )
        return CohereClient.call_non_json("k", CONFIG, "p", {"t": "x"})


def _ollama(done_reason: str) -> Any:
    with patch("agent_actions.llm.providers.ollama.client.Client") as sdk:
        sdk.return_value.chat.return_value = ChatResponse(
            model="m", message=Message(role="assistant", content=""), done_reason=done_reason
        )
        return OllamaLocalClient.call_non_json(None, CONFIG, "p", {"t": "x"})


def _gemini_max_tokens() -> Any:
    from google.genai import types

    return _gemini(types.FinishReason.MAX_TOKENS)


CUT_OFF = {
    "anthropic": (lambda: _anthropic("max_tokens"), "max_tokens"),
    "openai": (
        lambda: _openai_style(
            "agent_actions.llm.providers.openai.client.OpenAI", OpenAIClient, "length"
        ),
        "length",
    ),
    "groq": (
        lambda: _openai_style(
            "agent_actions.llm.providers.groq.client.Groq", GroqClient, "length"
        ),
        "length",
    ),
    "gemini": (_gemini_max_tokens, "MAX_TOKENS"),
    "cohere": (lambda: _cohere("MAX_TOKENS"), "MAX_TOKENS"),
    "ollama_local": (lambda: _ollama("length"), "length"),
}


@pytest.mark.parametrize("vendor", sorted(CUT_OFF))
def test_a_cut_off_response_is_a_retriable_error_naming_the_stop_reason(vendor):
    run, reason = CUT_OFF[vendor]

    with pytest.raises(ResponseTruncatedError) as caught:
        run()

    assert f"(stop_reason={reason})" in str(caught.value)
    assert "raise max_tokens" in str(caught.value)
    assert is_retriable_error(caught.value)
    assert classify_error(caught.value) == "truncated"


def test_another_empty_anthropic_response_names_its_stop_reason_and_is_not_retried():
    with pytest.raises(VendorAPIError) as caught:
        _anthropic("refusal")

    assert not isinstance(caught.value, ResponseTruncatedError)
    assert str(caught.value) == "Empty response content from Anthropic API (stop_reason=refusal)"
    assert not is_retriable_error(caught.value)


def test_another_empty_openai_response_names_its_stop_reason():
    with pytest.raises(VendorAPIError, match=r"\(stop_reason=content_filter\)") as caught:
        _openai_style(
            "agent_actions.llm.providers.openai.client.OpenAI", OpenAIClient, "content_filter"
        )

    assert not isinstance(caught.value, ResponseTruncatedError)


@pytest.mark.parametrize(
    "run",
    [lambda: _gemini("STOP"), lambda: _ollama("stop")],
    ids=["gemini", "ollama_local"],
)
def test_an_empty_answer_that_was_not_cut_off_is_left_to_on_empty(run):
    """These clients pass an empty answer on; only a cut-off one is an error."""
    run()


def test_a_json_answer_cut_off_by_anthropic_stays_a_parse_error_for_repair():
    with patch("anthropic.Anthropic") as sdk:
        sdk.return_value.messages.create.return_value = MagicMock(
            content=[SimpleNamespace(thinking="...")], stop_reason="max_tokens"
        )
        (result,) = AnthropicClient.call_json("k", CONFIG, "p", {"t": "x"}, None)

    assert "stop_reason=max_tokens" in result["_parse_error"]


def test_a_json_answer_that_filled_the_context_window_is_a_parse_error_for_repair():
    text = '{"items": ["a", "b"'
    with patch("anthropic.Anthropic") as sdk:
        sdk.return_value.messages.create.return_value = MagicMock(
            content=[SimpleNamespace(text=text)], stop_reason=WINDOW_FULL
        )
        (result,) = AnthropicClient.call_json("k", CONFIG, "p", {"t": "x"}, None)

    assert result["raw_response"] == text
    assert f"stop_reason={WINDOW_FULL}" in result["_parse_error"]
    assert WINDOW_FULL_ADVICE in result["_parse_error"]
    assert "max_tokens" not in result["_parse_error"]


def test_thinking_that_filled_the_context_window_is_a_retriable_error_with_its_own_advice():
    with pytest.raises(ResponseTruncatedError) as caught:
        _anthropic(WINDOW_FULL)

    assert f"(stop_reason={WINDOW_FULL})" in str(caught.value)
    assert WINDOW_FULL_ADVICE in str(caught.value)
    assert "max_tokens" not in str(caught.value)
    assert is_retriable_error(caught.value)


def test_the_parse_error_every_client_shares_gives_a_full_window_the_same_advice():
    assert unfinished_parse_error(WINDOW_FULL) == (
        f"The answer was cut off at the output limit (stop_reason={WINDOW_FULL}); "
        f"{WINDOW_FULL_ADVICE}"
    )


def _tool_answer(content: list[Any], stop_reason: str) -> list[dict[str, Any]]:
    with patch("anthropic.Anthropic") as sdk:
        sdk.return_value.messages.create.return_value = MagicMock(
            content=content, stop_reason=stop_reason
        )
        return AnthropicClient.call_json("k", CONFIG, "p", {"t": "x"}, None)


@pytest.mark.parametrize(
    ("stop_reason", "says"),
    [
        ("max_tokens", "cut off at the output limit (stop_reason=max_tokens)"),
        (WINDOW_FULL, WINDOW_FULL_ADVICE),
        ("refusal", "The provider stopped the answer before its end (stop_reason=refusal)"),
        (
            "schema_enforcement_failed",
            "The provider stopped the answer before its end "
            "(stop_reason=schema_enforcement_failed)",
        ),
    ],
)
def test_a_tool_answer_that_was_cut_off_is_a_parse_error_for_repair(stop_reason, says):
    tool = SimpleNamespace(input={"items": ["a", "b"]})

    (result,) = _tool_answer([SimpleNamespace(thinking="..."), tool], stop_reason)

    assert json.loads(result["raw_response"]) == {"items": ["a", "b"]}
    assert says in result["_parse_error"]


def test_a_tool_answer_before_the_cut_is_whole():
    """The limit cut the block that follows it."""
    content = [SimpleNamespace(input={"items": ["a", "b"]}), SimpleNamespace(text="That is")]

    assert _tool_answer(content, "max_tokens") == [{"items": ["a", "b"]}]


def test_a_streamed_tool_answer_that_the_sdk_completes_is_a_parse_error():
    """The SDK reads the part it got as a whole object: here the list has lost its end."""
    message = {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "model": "m",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    tool = {"type": "tool_use", "id": "t1", "name": "quiz", "input": {}}
    part = {"type": "input_json_delta", "partial_json": '{"items": ["a", "b", "c'}
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": tool},
        {"type": "content_block_delta", "index": 0, "delta": part},
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "max_tokens", "stop_sequence": None},
            "usage": {"output_tokens": 32_000},
        },
        {"type": "message_stop"},
    ]
    body = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
    http = http_library(anthropic)

    def answer(_request: Any) -> Any:
        return http.Response(200, text=body, headers={"content-type": "text/event-stream"})

    def client(cls: type, api_key: str | None, **kwargs: Any) -> Any:
        sent_by = http.Client(transport=http.MockTransport(answer))
        return cls(api_key=api_key, http_client=sent_by, **kwargs)

    config = {**CONFIG, "max_tokens": 32_000}
    with patch.object(client_base, "get_or_create_client", client):
        (result,) = AnthropicClient.call_json("k", config, "p", {"t": "x"}, None)

    assert json.loads(result["raw_response"])["items"][:2] == ["a", "b"]
    assert "stop_reason=max_tokens" in result["_parse_error"]
