"""An action's ``top_k`` is in each request to a vendor that takes one, under its own name.

The OpenAI SDK and a newer Anthropic SDK raise a ``TypeError`` for it as an argument, so it
goes in the body there.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import anthropic
import pytest
from openai.resources.chat.completions import Completions

from agent_actions.llm.providers import client_base
from agent_actions.llm.providers.anthropic.batch_client import AnthropicBatchClient
from agent_actions.llm.providers.anthropic.client import AnthropicClient
from tests._support.sdk_http import http_library
from tests.unit.llm.providers.test_the_key_table_changes_no_request import (
    ANSWER,
    BASE_URL,
    CASES,
    ENDPOINT,
    REPLIES,
    _body,
    _names_set,
)

NOT_TAKEN = [case for case in CASES if case[1] in ("openai", "groq")]
TAKEN = [case for case in CASES if case not in NOT_TAKEN]
OTHER_SERVERS = [case for case in CASES if case[1] in (BASE_URL, ENDPOINT, "llamafile")]

# Where a request holds it: at the top of a chat body, unless the vendor is named here.
PLACES = {
    ("batch", "anthropic"): ("params", "top_k"),
    ("online", "gemini"): ("generationConfig", "topK"),
    ("batch", "gemini"): ("request", "generation_config", "top_k"),
    ("online", "cohere"): ("k",),
    ("online", "ollama_local"): ("options", "top_k"),
    ("online", "ollama_cloud"): ("options", "top_k"),
    ("batch", "ollama_local"): ("body", "top_k"),
    ("batch", "ollama_cloud"): ("body", "top_k"),
    ("batch chat", "ollama_local"): ("options", "top_k"),
    ("batch chat", "ollama_cloud"): ("options", "top_k"),
}


def _in_vendor_params(vendor: str, top_k: int) -> dict[str, Any]:
    """A top_k as an action sets it with ``vendor_params``."""
    if "ollama" in vendor:
        return {"options": {"top_k": top_k}}
    if vendor == "cohere":
        return {"k": top_k}
    if vendor == "gemini":
        return {"top_k": top_k}
    return {"extra_body": {"top_k": top_k}}


@pytest.mark.parametrize(("path", "vendor", "mode"), TAKEN)
def test_the_request_holds_the_top_k(path, vendor, mode):
    place = PLACES.get((path, vendor), ("top_k",))
    unset, value = _body(path, vendor, mode, {}), _body(path, vendor, mode, {"top_k": 40})

    assert _names_set(value, unset) == {place[-1]}
    for name in place:
        value = value[name]
    assert value == 40


@pytest.mark.parametrize(("path", "vendor", "mode"), NOT_TAKEN)
def test_openai_and_groq_get_none(path, vendor, mode):
    assert _body(path, vendor, mode, {"top_k": 40}) == _body(path, vendor, mode, {})


@pytest.mark.parametrize("mode", ["json", "text"])
def test_cohere_gets_none_above_500(mode):
    assert _body("online", "cohere", mode, {"top_k": 500})["k"] == 500
    assert _body("online", "cohere", mode, {"top_k": 501}) == _body("online", "cohere", mode, {})


@pytest.mark.parametrize(
    ("path", "vendor", "mode"),
    [case for case in TAKEN if not (case[0] == "batch" and "ollama" in case[1])],
)
def test_a_top_k_in_vendor_params_wins(path, vendor, mode):
    theirs = {"vendor_params": _in_vendor_params(vendor, 2)}

    both = _body(path, vendor, mode, {**theirs, "top_k": 40})

    assert both == _body(path, vendor, mode, theirs)
    assert both != _body(path, vendor, mode, {})


@pytest.mark.parametrize(("path", "vendor", "mode"), OTHER_SERVERS)
@pytest.mark.parametrize(
    ("settings", "extra_body"),
    [
        ({}, None),
        ({"top_k": 40}, {"top_k": 40}),
        ({"vendor_params": {"extra_body": {"min_p": 0.1}}}, {"min_p": 0.1}),
        (
            {"top_k": 40, "vendor_params": {"extra_body": {"min_p": 0.1}}},
            {"top_k": 40, "min_p": 0.1},
        ),
        ({"top_k": 40, "vendor_params": {"extra_body": {"top_k": 2}}}, {"top_k": 2}),
    ],
)
def test_another_server_gets_it_in_the_extra_body(path, vendor, mode, settings, extra_body):
    with patch.object(Completions, "create", autospec=True, side_effect=Completions.create) as sdk:
        body = _body(path, vendor, mode, settings)

    assert sdk.call_args.kwargs.get("extra_body") == extra_body
    assert ("extra_body" in sdk.call_args.kwargs) is (extra_body is not None)
    assert {key: body[key] for key in ("top_k", "min_p") if key in body} == (extra_body or {})


def _streamed(message: dict[str, Any]) -> str:
    """*message* as the events of a stream."""
    text = {"type": "text_delta", "text": ANSWER}
    ended = {"stop_reason": "end_turn", "stop_sequence": None}
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": text},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": ended, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)


def _claude(reply: dict[str, Any], sent: list[dict[str, Any]]) -> anthropic.Anthropic:
    """The real SDK client, on a transport that keeps each request's body."""
    http = http_library(anthropic)

    def handler(request: Any) -> Any:
        sent.append(json.loads(request.content))
        return http.Response(200, **reply)

    client = http.Client(transport=http.MockTransport(handler))
    return anthropic.Anthropic(api_key="k", max_retries=0, http_client=client)


def test_a_streamed_claude_request_holds_it(monkeypatch):
    sent: list[dict[str, Any]] = []
    stream = {
        "text": _streamed(REPLIES["anthropic"]),
        "headers": {"content-type": "text/event-stream"},
    }
    monkeypatch.setattr(
        client_base, "get_or_create_client", lambda *_, **__: _claude(stream, sent)
    )
    monkeypatch.setenv("SHARED_KEY_TEST", "k")
    config = {"model_name": "m", "api_key": "SHARED_KEY_TEST", "max_tokens": 30000, "top_k": 40}

    answer = AnthropicClient.invoke(config, "p", {"t": "x"}, None)

    assert answer == [{"label": "a"}]
    ((stream_set, top_k),) = [(body["stream"], body["top_k"]) for body in sent]
    assert (stream_set, top_k) == (True, 40)


def test_a_submitted_claude_batch_holds_it(tmp_path):
    sent: list[dict[str, Any]] = []
    batch = {"id": "b1", "type": "message_batch", "processing_status": "in_progress"}
    client = AnthropicBatchClient(api_key="k")
    client.client = _claude({"json": batch}, sent)
    row = {"target_id": "r1", "content": {"t": "x"}, "prompt": "p"}

    tasks = client.prepare_tasks([row], {"model_name": "m", "top_k": 40})
    client.submit_batch(tasks, "b", str(tmp_path))

    ((line,),) = [body["requests"] for body in sent]
    assert line["params"]["top_k"] == 40
