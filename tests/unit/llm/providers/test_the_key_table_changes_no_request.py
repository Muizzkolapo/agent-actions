"""A client names each shared key as its vendor's row in ``capabilities.py`` does, and the
reasoning level as the vendor's map there does.

``request_bodies.json`` holds the body of every request: online, as the vendor's real SDK
sends it, and in batch, as the line holds it. After a change that is meant to change a
request, save them again:
``python -m tests.unit.llm.providers.test_the_key_table_changes_no_request``.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import cohere
import httpx
import ollama
import pytest
from google import genai
from google.genai import types as genai_types
from pydantic.alias_generators import to_camel

from agent_actions.llm.config.endpoints import load_project_endpoints
from agent_actions.llm.providers import capabilities, client_base
from agent_actions.llm.providers.anthropic.batch_client import AnthropicBatchClient
from agent_actions.llm.providers.gemini.batch_client import GeminiBatchClient
from agent_actions.llm.providers.groq.batch_client import GroqBatchClient
from agent_actions.llm.providers.ollama.batch_client import OllamaBatchClient
from agent_actions.llm.providers.openai.batch_client import OpenAIBatchClient
from agent_actions.llm.realtime.services.invocation import _resolve_client
from agent_actions.workflow.executor import _compute_generation_hash
from tests._support.sdk_http import http_library

SAVED = Path(__file__).parents[3] / "fixtures" / "request_bodies.json"

SETTINGS: dict[str, Any] = {
    "temperature": 0.4,
    "max_tokens": 64,
    "top_p": 0.9,
    "top_k": 40,
    "stop": "END",
    "frequency_penalty": 0.5,
    "presence_penalty": 0.25,
    "seed": 7,
    "reasoning": "low",
}
CONFIGS: dict[str, dict[str, Any]] = {"every setting": SETTINGS, "no setting": {}}
# A model that takes the level, of a vendor whose row for an unknown name takes none.
MODELS = {"groq": "openai/gpt-oss-20b"}
ANSWER = '{"label": "a"}'
JSON_SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string"}},
    "required": ["label"],
    "additionalProperties": False,
}
CHAT_SCHEMA = {"name": "classify", "strict": True, "schema": JSON_SCHEMA}
# The compiled schema of each vendor that does not take the OpenAI form.
SCHEMAS: dict[str, Any] = {
    "anthropic": [{"name": "classify", "description": "", "input_schema": JSON_SCHEMA}],
    "gemini": JSON_SCHEMA,
    "cohere": JSON_SCHEMA,
}
CHAT_REPLY = {
    "id": "c",
    "object": "chat.completion",
    "created": 0,
    "model": "m",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}
REPLIES: dict[str, dict[str, Any]] = {
    "anthropic": {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "model": "m",
        "content": [{"type": "text", "text": ANSWER}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    },
    "gemini": {
        "candidates": [
            {"content": {"parts": [{"text": ANSWER}], "role": "model"}, "finishReason": "STOP"}
        ],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
    },
    "cohere": {
        "id": "c",
        "finish_reason": "COMPLETE",
        "message": {"role": "assistant", "content": [{"type": "text", "text": ANSWER}]},
        "usage": {"tokens": {"input_tokens": 1, "output_tokens": 1}},
    },
    "ollama": {
        "model": "m",
        "created_at": "2026-01-01T00:00:00Z",
        "message": {"role": "assistant", "content": ANSWER},
        "done": True,
        "done_reason": "stop",
    },
}

ENDPOINT = "lab"
BASE_URL = "openai at a base_url"
ONLINE = (*capabilities.SDK_VENDORS, ENDPOINT, BASE_URL)
BATCH: dict[str, Callable[[], Any]] = {
    "openai": lambda: OpenAIBatchClient(api_key="k"),
    "anthropic": lambda: AnthropicBatchClient(api_key="k"),
    "gemini": lambda: GeminiBatchClient(api_key="k"),
    "groq": lambda: GroqBatchClient(api_key="k"),
    "ollama_local": OllamaBatchClient,
    "ollama_cloud": lambda: OllamaBatchClient(vendor_slug="ollama_cloud", cloud=True, api_key="k"),
}
# The JSON mode with a schema, the one without, and text mode.
MODES = ("schema", "json", "text")
CASES = [
    *(
        ("online", vendor, mode)
        for vendor in ONLINE
        for mode in MODES
        if not (vendor == ENDPOINT and mode == "text")  # an endpoint refuses text mode
    ),
    *(("batch", vendor, mode) for vendor in BATCH for mode in MODES),
    # What the Ollama batch client sends for its line: it runs the batch itself.
    *(("batch chat", vendor, mode) for vendor in BATCH if "ollama" in vendor for mode in MODES),
]


@contextmanager
def _wire(vendor: str) -> Iterator[list[dict[str, Any]]]:
    """Every request body the vendor's real SDK sends while the block runs."""
    sent: list[dict[str, Any]] = []

    def transport(http: Any, reply: dict[str, Any]) -> Any:
        def handler(request: Any) -> Any:
            sent.append(json.loads(request.content))
            return http.Response(200, json=reply)

        return http.MockTransport(handler)

    def shared_sdk_client(cls: type, api_key: str | None, **kwargs: Any) -> Any:
        http = http_library(importlib.import_module(cls.__module__.partition(".")[0]))
        client = http.Client(transport=transport(http, REPLIES.get(vendor, CHAT_REPLY)))
        return cls(api_key=api_key, max_retries=0, http_client=client, **kwargs)

    def gemini_client(api_key: str) -> Any:
        client = httpx.Client(transport=transport(httpx, REPLIES["gemini"]))
        return genai.Client(
            api_key=api_key, http_options=genai_types.HttpOptions(httpx_client=client)
        )

    real_cohere_client = cohere.ClientV2

    def cohere_client(**kwargs: Any) -> Any:
        client = httpx.Client(transport=transport(httpx, REPLIES["cohere"]))
        return real_cohere_client(**kwargs, httpx_client=client)

    def ollama_client(**kwargs: Any) -> Any:
        return ollama.Client(transport=transport(httpx, REPLIES["ollama"]), **kwargs)

    providers = "agent_actions.llm.providers"
    with (
        patch.object(client_base, "get_or_create_client", shared_sdk_client),
        patch(f"{providers}.gemini.client._build_client", gemini_client),
        patch(f"{providers}.cohere.client.cohere.ClientV2", cohere_client),
        patch(f"{providers}.ollama.client.Client", ollama_client),
        patch(f"{providers}.ollama.batch_client.Client", ollama_client),
        patch.dict("os.environ", {"SHARED_KEY_TEST": "k"}),
    ):
        yield sent


def _body(path: str, vendor: str, mode: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The body of one request, or one batch line."""
    config: dict[str, Any] = {
        "agent_type": "classify",
        "model_name": MODELS.get(vendor, "m"),
        "api_key": "SHARED_KEY_TEST",
        "json_mode": mode != "text",
        **settings,
    }
    schema = SCHEMAS.get(vendor, CHAT_SCHEMA) if mode == "schema" else None
    with _wire(vendor) as sent:
        if path == "online":
            if vendor == BASE_URL:
                vendor, config["base_url"] = "openai", "http://gateway.invalid/v1"
            if vendor == ENDPOINT:
                url = "http://lab.invalid/v1"
                load_project_endpoints({"endpoints": {ENDPOINT: {"url": url, "auth": "none"}}})
            _resolve_client(vendor).invoke(config, "p", {"t": "x"}, schema)
        else:
            client = BATCH[vendor]()
            row = {"target_id": "r1", "content": {"t": "x"}, "prompt": "p"}
            (line,) = client.prepare_tasks([row], {**config, "compiled_schema": schema})
            if path == "batch":
                return line
            result = client._process_single_task(line, 0, 1)
            assert result["error"] is None
    (body,) = sent
    return body


def _bodies() -> dict[str, dict[str, Any]]:
    return {
        f"{path}, {vendor}, {mode}, {name}": _body(path, vendor, mode, settings)
        for path, vendor, mode in CASES
        for name, settings in CONFIGS.items()
    }


@pytest.fixture(scope="module")
def saved() -> dict[str, dict[str, Any]]:
    return json.loads(SAVED.read_text(encoding="utf-8"))


@pytest.mark.parametrize(("path", "vendor", "mode"), CASES)
def test_a_request_is_the_one_saved(path, vendor, mode, saved):
    for name, settings in CONFIGS.items():
        assert _body(path, vendor, mode, settings) == saved[f"{path}, {vendor}, {mode}, {name}"]


def test_the_generation_hash_of_an_action_is_the_same():
    action = {
        "kind": "llm",
        "temperature": 0.4,
        "max_tokens": 64,
        "top_p": 0.9,
        "stop": "END",
        "frequency_penalty": 0.5,
        "presence_penalty": 0.25,
        "vendor_params": {"user": "u"},
    }

    assert _compute_generation_hash(action) == "befd4763d118cffb"
    # The load writes a null for each setting that an action leaves unset.
    unset = {"seed": None, "top_k": None, "reasoning": None}
    assert _compute_generation_hash({**action, **unset}) == "befd4763d118cffb"
    assert _compute_generation_hash({**action, "seed": 0}) != "befd4763d118cffb"
    assert _compute_generation_hash({**action, "top_k": 1}) != "befd4763d118cffb"


def _names_set(body: dict[str, Any], unset: dict[str, Any]) -> set[str]:
    """The names, at any depth, whose value *body* has and *unset* does not."""
    names: set[str] = set()
    for name, value in body.items():
        if isinstance(value, dict):
            names |= _names_set(value, unset.get(name) or {})
        elif value != unset.get(name):
            names.add(name)
    return names


def _row(vendor: str) -> dict[str, str]:
    if vendor == ENDPOINT:
        return capabilities.ENDPOINT["request_keys"]
    if vendor == BASE_URL:
        return capabilities.OPENAI_COMPATIBLE["request_keys"]
    return capabilities.SDK_VENDORS[vendor][0]["request_keys"]


@pytest.mark.parametrize(("path", "vendor", "mode"), CASES)
def test_a_request_holds_the_names_of_its_vendors_row(path, vendor, mode):
    row = _row(vendor)
    words = capabilities.reasoning_words(
        "openai" if vendor == BASE_URL else vendor, {"model_name": MODELS.get(vendor, "m")}
    )
    level = _names_set(words.get(SETTINGS["reasoning"], {}), {})
    names = {*row.values(), *level}
    if vendor in (BASE_URL, ENDPOINT, "llamafile"):
        # Another server at a base_url may know only the older name.
        names = names - {row["max_tokens"]} | {"max_tokens"}
    elif (path, vendor, mode) == ("online", "groq", "text"):
        names -= {"frequency_penalty", "presence_penalty"}
    elif vendor == "cohere":
        names -= {"presence_penalty"}  # Cohere takes one of the two.
    elif path == "batch" and vendor in ("ollama_local", "ollama_cloud"):
        # Its line holds agac's own names; the chat() call it makes holds Ollama's.
        names = {*row, "think"}
    if (path, vendor) == ("online", "gemini"):
        # The SDK sends the inside of thinking_config as it is written.
        names = {*(to_camel(name) for name in row.values()), *level}

    body = _body(path, vendor, mode, SETTINGS)

    assert _names_set(body, _body(path, vendor, mode, {})) == names


def test_each_shared_key_has_a_value_in_this_test():
    assert set(SETTINGS) == {*capabilities.SHARED_KEYS, "reasoning"}


if __name__ == "__main__":
    lines = (
        f"{json.dumps(name)}: {json.dumps(body, sort_keys=True)}"
        for name, body in _bodies().items()
    )
    SAVED.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
