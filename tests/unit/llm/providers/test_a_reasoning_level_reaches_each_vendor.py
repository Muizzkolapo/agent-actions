"""Each word of an action's ``reasoning`` is in its request as the vendor names it.

The online request and the batch line hold the same value, and a word that the model cannot
do is in ``MAP`` as refused. A level is for the model of the action, so a judge or a tuner with
a model of its own gets none. It gets ``off``, when its model has it.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import anthropic
import pytest
from pydantic.alias_generators import to_snake

from agent_actions.expectations.judge import judge_call
from agent_actions.llm.batch.services.side_batch import submit_side_batch
from agent_actions.llm.config.endpoints import load_project_endpoints
from agent_actions.llm.providers import capabilities, client_base
from agent_actions.llm.providers.anthropic.client import AnthropicClient
from agent_actions.llm.realtime.services.invocation import _resolve_client
from agent_actions.tune.tuner import tuner_config
from agent_actions.workflow.executor import _compute_generation_hash
from tests._support.sdk_http import http_library
from tests.unit.expectations.judging import invoke_judge
from tests.unit.llm.providers.test_an_sdk_imported_before_agent_actions import _MESSAGE_STREAM
from tests.unit.llm.providers.test_anthropic_repair_reads_the_first_calls_cache_entry import (
    FEEDBACK,
    PAGES,
    STATIC,
    _anthropic_batch,
    _config,
    _marked_texts,
    _online,
)
from tests.unit.llm.providers.test_the_key_table_changes_no_request import (
    ANSWER,
    BASE_URL,
    BATCH,
    CASES,
    CHAT_REPLY,
    ENDPOINT,
    REPLIES,
    SCHEMAS,
    _body,
    _wire,
)

WORDS = ("off", "low", "medium", "high", "max")


def _efforts(*efforts: str | None) -> dict[str, dict[str, Any] | None]:
    return {
        word: {"reasoning_effort": effort} if effort else None
        for word, effort in zip(WORDS, efforts, strict=True)
    }


def _levels(*levels: str | None) -> dict[str, dict[str, Any] | None]:
    """Gemini's words. ``off`` is None: no level of a model that takes one switches it off."""
    return {
        word: {"thinking_config": {"thinking_level": level}} if level else None
        for word, level in zip(WORDS, (None, *levels), strict=True)
    }


def _think(*values: bool | str | None) -> dict[str, dict[str, Any] | None]:
    return {
        word: None if value is None else {"think": value}
        for word, value in zip(WORDS, values, strict=True)
    }


def _claude(off: str | None) -> dict[str, dict[str, Any] | None]:
    """A Claude model with levels, and the ``thinking`` type that is off on it."""
    return {
        "off": {"thinking": {"type": off}} if off else None,
        **{
            word: {"thinking": {"type": "adaptive"}, "output_config": {"effort": word}}
            for word in WORDS[1:]
        },
    }


_NO_REASONING = {"off": {}, **dict.fromkeys(WORDS[1:])}
_ANY_SERVER = _efforts("none", "low", "medium", "high", "high")
_NO_THINKING_BUDGET = {
    "off": {"thinking_config": {"thinking_budget": 0}},
    **dict.fromkeys(WORDS[1:]),
}
_COHERE = {
    "off": {"thinking": {"type": "disabled"}},
    "low": {"thinking": {"type": "enabled", "token_budget": 1024}},
    "medium": {"thinking": {"type": "enabled", "token_budget": 4096}},
    "high": {"thinking": {"type": "enabled", "token_budget": 16384}},
    "max": {"thinking": {"type": "enabled"}},
}
# What each word adds to a request, by vendor and model. None: preflight refuses the word.
MAP: dict[tuple[str, str], dict[str, dict[str, Any] | None]] = {
    ("openai", "gpt-3.5-turbo"): _NO_REASONING,
    ("openai", "gpt-4"): _NO_REASONING,
    ("openai", "gpt-4o-mini"): _NO_REASONING,
    ("openai", "gpt-4.1-2025-04-14"): _NO_REASONING,
    ("openai", "ft:gpt-4o-mini-2024-07-18:acme::a1b2"): _NO_REASONING,
    ("openai", "chatgpt-4o-latest"): _NO_REASONING,
    ("openai", "gpt-5-chat-latest"): _NO_REASONING,
    ("openai", "gpt-5.2-chat-latest"): _NO_REASONING,
    ("openai", "ft:gpt-5-mini-2025-08-07:acme:support-chat:a1b2"): _efforts(
        None, "low", "medium", "high", "high"
    ),
    ("openai", "o1"): _efforts(None, "low", "medium", "high", "high"),
    ("openai", "o3-mini"): _efforts(None, "low", "medium", "high", "high"),
    ("openai", "o4-mini-2025-04-16"): _efforts(None, "low", "medium", "high", "high"),
    ("openai", "ft:o4-mini-2025-04-16:acme::a1b2"): _efforts(
        None, "low", "medium", "high", "high"
    ),
    ("openai", "gpt-5"): _efforts(None, "low", "medium", "high", "high"),
    ("openai", "gpt-5-nano"): _efforts(None, "low", "medium", "high", "high"),
    ("openai", "GPT-5-mini-2025-08-07"): _efforts(None, "low", "medium", "high", "high"),
    ("openai", "gpt-5.1"): _efforts("none", "low", "medium", "high", "high"),
    ("openai", "gpt-5.1-2025-11-13"): _efforts("none", "low", "medium", "high", "high"),
    ("openai", "gpt-5.2"): _efforts("none", "low", "medium", "high", "xhigh"),
    ("openai", "gpt-5.4-mini"): _efforts("none", "low", "medium", "high", "xhigh"),
    ("openai", "gpt-5.5"): _efforts("none", "low", "medium", "high", "xhigh"),
    ("openai", "gpt-5.2-pro"): _efforts(None, None, "medium", "high", "xhigh"),
    ("openai", "gpt-5.2-pro-2025-12-11"): _efforts(None, None, "medium", "high", "xhigh"),
    ("openai", "gpt-6-luna"): _efforts("none", "low", "medium", "high", "max"),
    ("openai", "gpt-6-luna-healthcare"): _efforts("none", "low", "medium", "high", "max"),
    ("openai", "gpt-6-sol"): _efforts("none", "low", "medium", "high", "max"),
    ("openai", "gpt-6.1-terra"): _efforts("none", "low", "medium", "high", "max"),
    ("openai", "gpt-6-astra"): _efforts(None, "low", "medium", "high", "max"),
    ("openai", "gpt-6.2-astra"): _efforts(None, "low", "medium", "high", "max"),
    ("openai", "gpt-6.3-astra-law"): _efforts(None, "low", "medium", "high", "max"),
    ("openai", "gpt-6.1-sol"): _efforts(None, "low", "medium", "high", "max"),
    ("openai", "gpt-6.2-sol-healthcare"): _efforts(None, "low", "medium", "high", "max"),
    ("openai", "gpt-6-cyber"): _efforts("none", "low", "medium", "high", "max"),
    ("openai", "gpt-6.3-sol"): _efforts("none", "low", "medium", "high", "max"),
    ("openai", "gpt-7"): _ANY_SERVER,
    (BASE_URL, "gpt-5"): _ANY_SERVER,
    (BASE_URL, "gpt-4o"): _ANY_SERVER,
    (ENDPOINT, "gpt-5.2-pro"): _ANY_SERVER,
    ("llamafile", "gpt-6-luna"): _ANY_SERVER,
    ("gemini", "gemini-3.8-flash"): _levels("LOW", "MEDIUM", "HIGH", "HIGH"),
    ("gemini", "models/gemini-3.6-flash"): _levels("LOW", "MEDIUM", "HIGH", "HIGH"),
    ("gemini", "gemini-3.5-flash-lite"): _levels("LOW", "MEDIUM", "HIGH", "HIGH"),
    ("gemini", "gemini-3.1-pro-preview"): _levels("LOW", "MEDIUM", "HIGH", "HIGH"),
    ("gemini", "gemini-3-pro-preview"): _levels("LOW", None, "HIGH", "HIGH"),
    ("gemini", "models/gemini-3-pro-preview"): _levels("LOW", None, "HIGH", "HIGH"),
    ("gemini", "gemini-4-carbon"): _levels("LOW", "MEDIUM", "HIGH", "HIGH"),
    ("gemini", "gemini-4-argon"): _levels("LOW", "MEDIUM", "HIGH", "HIGH"),
    ("gemini", "gemini-4-neon"): _levels("LOW", "MEDIUM", "HIGH", "XHIGH"),
    ("gemini", "models/Gemini-4-Hydrogen-001"): _levels("LOW", "MEDIUM", "HIGH", "XHIGH"),
    ("gemini", "models/gemma-4-31b-it"): {
        **_levels(None, None, "HIGH", "HIGH"),
        "off": {"thinking_config": {"thinking_level": "MINIMAL"}},
    },
    ("gemini", "gemma-3-27b-it"): _NO_REASONING,
    ("gemini", "models/gemma-3n-e4b-it"): _NO_REASONING,
    ("gemini", "gemini-flash-latest"): _levels("LOW", "MEDIUM", "HIGH", "HIGH"),
    ("gemini", "gemini-2.5-flash"): _NO_THINKING_BUDGET,
    ("gemini", "models/gemini-2.5-flash-lite"): _NO_THINKING_BUDGET,
    ("gemini", "gemini-2.5-flash-preview-09-2025"): _NO_THINKING_BUDGET,
    ("gemini", "gemini-2.5-pro"): dict.fromkeys(WORDS),
    ("gemini", "gemini-2.0-flash"): _NO_REASONING,
    ("gemini", "models/gemini-1.5-pro-002"): _NO_REASONING,
    ("groq", "openai/gpt-oss-20b"): _efforts(None, "low", "medium", "high", "high"),
    ("groq", "openai/gpt-oss-120b"): _efforts(None, "low", "medium", "high", "high"),
    ("groq", "meta-models/muse-spark-open"): _efforts(None, "low", "medium", "high", "xhigh"),
    ("groq", "qwen/qwen3.8-27b"): _efforts("none", "low", "medium", "high", "high"),
    ("groq", "qwen/qwen3-32b"): _efforts("none", None, None, None, None),
    ("groq", "qwen/qwen3.6-27b"): _efforts("none", None, None, None, None),
    ("groq", "llama-3.3-70b-versatile"): _NO_REASONING,
    ("groq", "meta-llama/llama-4-scout-17b-16e-instruct"): _NO_REASONING,
    ("cohere", "command-a-plus-05-2026"): _COHERE,
    ("cohere", "command-a-reasoning-08-2025"): _COHERE,
    ("cohere", "north-mini-code-1.0"): _COHERE,
    ("cohere", "command-a-03-2025"): _NO_REASONING,
    ("cohere", "command-a-vision-07-2025"): _NO_REASONING,
    ("cohere", "command-r-plus-08-2024"): _NO_REASONING,
    ("cohere", "command-r7b-12-2024"): _NO_REASONING,
    ("cohere", "c4ai-aya-expanse-32b"): _NO_REASONING,
    **{
        (vendor, model): words
        for vendor in ("ollama_local", "ollama_cloud")
        for model, words in {
            "qwen3:8b": _think(False, "low", "medium", "high", "high"),
            "deepseek-r1": _think(False, "low", "medium", "high", "high"),
            "gpt-oss:20b": _think(None, "low", "medium", "high", "high"),
            "gpt-oss:120b-cloud": _think(None, "low", "medium", "high", "high"),
            "hf.co/acme/gpt-oss-20b-GGUF:Q4_K_M": _think(None, "low", "medium", "high", "high"),
        }.items()
    },
    ("anthropic", "claude-2.1"): _NO_REASONING,
    ("anthropic", "claude-instant-1.2"): _NO_REASONING,
    ("anthropic", "claude-3-haiku-20240307"): _NO_REASONING,
    ("anthropic", "claude-3-7-sonnet-20250219"): _NO_REASONING,
    ("anthropic", "claude-opus-4-0"): _NO_REASONING,
    ("anthropic", "claude-sonnet-4-20250514"): _NO_REASONING,
    ("anthropic", "claude-opus-4-1-20250805"): _NO_REASONING,
    ("anthropic", "claude-sonnet-4-5"): _NO_REASONING,
    ("anthropic", "claude-haiku-4-5-20251001"): _NO_REASONING,
    ("anthropic", "claude-opus-4-5-20251101"): _NO_REASONING,
    ("anthropic", "claude-opus-4-6"): _claude("disabled"),
    ("anthropic", "Claude-Sonnet-4-6"): _claude("disabled"),
    ("anthropic", "claude-opus-4-7"): _claude("disabled"),
    ("anthropic", "claude-opus-4-8-20260601"): _claude("disabled"),
    ("anthropic", "claude-opus-5"): _claude("disabled"),
    ("anthropic", "claude-sonnet-5"): _claude("disabled"),
    ("anthropic", "claude-haiku-5-5"): _claude("disabled"),
    ("anthropic", "claude-sonnet-5-5"): _claude("between_tools"),
    ("anthropic", "claude-opus-5-5"): _claude(None),
    ("anthropic", "claude-opus-5-6"): _claude(None),
    ("anthropic", "claude-sonnet-5-6"): _claude(None),
    ("anthropic", "claude-fable-5"): _claude(None),
    ("anthropic", "claude-fable-5-2"): _claude(None),
    ("anthropic", "claude-mythos-preview"): _claude(None),
    ("anthropic", "claude-mythos-5-1"): _claude(None),
    # Names that agac does not know: the form of the newest models, and no refusal.
    ("anthropic", "claude-opus-4-10"): _claude("disabled"),
    ("anthropic", "claude-sonnet-5-7"): _claude("disabled"),
    ("anthropic", "claude-opus-6"): _claude("disabled"),
    ("anthropic", "my-claude"): _claude("disabled"),
}
SENT = [
    pytest.param(vendor, model, word, sent, id=f"{vendor}-{model}-{word}")
    for (vendor, model), words in MAP.items()
    for word, sent in words.items()
    if sent is not None
]
REFUSED = [
    pytest.param(vendor, model, word, id=f"{vendor}-{model}-{word}")
    for (vendor, model), words in MAP.items()
    for word, sent in words.items()
    if sent is None
]


def _snake(value: Any) -> Any:
    if isinstance(value, dict):
        return {to_snake(name): _snake(inner) for name, inner in value.items()}
    return value


def _request(path: str, vendor: str, mode: str, **settings: Any) -> dict[str, Any]:
    body = _body(path, vendor, mode, settings)
    if vendor == "gemini":
        # The SDK sends the names of a batch line in camel case.
        request = body["request"] if path == "batch" else _snake(body)
        generation_config = request.pop("generation_config", {})
        return {**request, **generation_config}
    if path == "batch":
        return body["params" if vendor == "anthropic" else "body"]
    return body


@pytest.mark.parametrize(("vendor", "model", "word", "sent"), SENT)
def test_a_level_adds_its_names_to_each_request_and_nothing_else(vendor, model, word, sent):
    for path, mode in [(path, mode) for path, name, mode in CASES if name == vendor]:
        plain = _request(path, vendor, mode, model_name=model)

        assert _request(path, vendor, mode, model_name=model, reasoning=word) == {
            **plain,
            **sent,
        }


@pytest.mark.parametrize("word", ["off", "low", "max"])
def test_a_claude_request_that_streams_holds_the_level(word):
    """The SDK refuses a max_tokens this large in a request that does not stream."""
    http = http_library(anthropic)
    sent: list[dict[str, Any]] = []

    def handler(request: Any) -> Any:
        sent.append(json.loads(request.content))
        events = (f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in _MESSAGE_STREAM)
        headers = {"content-type": "text/event-stream"}
        return http.Response(200, headers=headers, text="".join(events))

    sdk = anthropic.Anthropic(
        api_key="k", http_client=http.Client(transport=http.MockTransport(handler))
    )
    config = {"model_name": "claude-opus-4-6", "max_tokens": 32_000, "reasoning": word}
    with patch.object(client_base, "get_or_create_client", lambda *_a, **_k: sdk):
        AnthropicClient.call_json("k", config, "p", {"t": "x"}, SCHEMAS["anthropic"])

    (body,) = sent
    assert body["stream"] is True
    level = MAP["anthropic", "claude-opus-4-6"][word]
    assert {key: body[key] for key in ("thinking", "output_config") if key in body} == level


@pytest.mark.parametrize("word", ["off", "low"])
def test_a_claude_repair_and_a_cached_prompt_hold_the_level(word, tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_KEY", "k")
    config = {**_config(STATIC), "model_name": "claude-opus-4-6", "reasoning": word}
    plain = {**config, "reasoning": None}
    feedback = dict.fromkeys(PAGES, FEEDBACK)

    def bodies(settings: dict[str, Any]) -> list[dict[str, Any]]:
        """The first call and its repair, online and as the SDK submits the batch."""
        return [
            *_online(settings),
            *_anthropic_batch(tmp_path, settings),
            *_anthropic_batch(tmp_path, settings, feedback),
        ]

    held = bodies(config)
    level = MAP["anthropic", "claude-opus-4-6"][word]

    assert held == [{**body, **level} for body in bodies(plain)]
    assert all(_marked_texts(body) for body in held)


def test_each_word_of_the_map_is_in_its_order():
    """The refusal names the first level that works, so it is the lowest."""
    for vendor, model in MAP:
        settings = {"model_name": model}
        if vendor == BASE_URL:
            vendor, settings["base_url"] = "openai", "http://gateway.invalid/v1"
        words = [*capabilities.reasoning_words(vendor, settings)]

        assert words == [word for word in WORDS if word in words]


def _action(**settings: Any) -> dict[str, Any]:
    return {
        "agent_type": "classify",
        "model_vendor": "openai",
        "model_name": "gpt-6-luna",
        "api_key": "SHARED_KEY_TEST",
        "json_mode": True,
        "temperature": 0.4,
        "reasoning": "off",
        **settings,
    }


JUDGES = [
    ("off", None, "none"),
    ("off", "gpt-6-sol", "none"),
    ("off", "gpt-5", None),
    ("low", None, "low"),
    ("low", "gpt-6-sol", None),
]


@pytest.mark.parametrize(("word", "model", "effort"), JUDGES)
def test_an_online_judge_with_its_own_model_gets_only_off(word, model, effort):
    with _wire("openai") as sent:
        invoke_judge(_action(reasoning=word), "It is short.", "text", model=model)

    (body,) = sent
    assert body.get("reasoning_effort") == effort
    assert body["temperature"] == 0.4


@pytest.mark.parametrize(("word", "model", "effort"), JUDGES)
def test_a_judge_batch_with_its_own_model_gets_only_off(word, model, effort):
    call = judge_call("It is short.", "text", key="k", model=model)
    with patch(
        "agent_actions.llm.batch.services.shared.submit_recovery_batch",
        return_value=("batch-1", "submitted"),
    ) as submit:
        submit_side_batch(
            BATCH["openai"](),
            "judge",
            {"k": call},
            _action(reasoning=word),
            file_name="f.json",
            attempt=1,
            output_directory="out",
        )

    (line,) = submit.call_args.kwargs["tasks"]
    assert line["body"].get("reasoning_effort") == effort


# An action of each vendor whose model takes a level, and the model of a judge that takes none.
OWN_FORM = [
    ("gemini", "gemini-3.8-flash", "gemini-2.0-flash"),
    ("groq", "openai/gpt-oss-20b", "llama-3.3-70b-versatile"),
    ("cohere", "command-a-plus-05-2026", "command-r-08-2024"),
    ("ollama_local", "qwen3:8b", "llama3"),
    ("ollama_cloud", "qwen3:8b", "llama3"),
]


@pytest.mark.parametrize(("vendor", "model", "judge"), OWN_FORM)
def test_a_judge_of_each_vendor_gets_the_level_only_with_the_actions_model(vendor, model, judge):
    def online(level: str | None, judge_model: str | None) -> dict[str, Any]:
        action = _action(model_vendor=vendor, model_name=model, reasoning=level)
        with _wire(vendor) as sent:
            invoke_judge(action, "It is short.", "text", model=judge_model)
        return sent[0]

    def in_batch(level: str | None, judge_model: str | None) -> dict[str, Any]:
        action = _action(model_name=model, reasoning=level)
        config = judge_call("It is short.", "text", key="k", model=judge_model).request_config(
            action
        )
        row = {"target_id": "r1", "content": {}, "prompt": "p"}
        return BATCH[vendor]().prepare_tasks([row], config)[0]

    for request in (online, in_batch) if vendor in BATCH else (online,):
        assert request("low", None) != request(None, None)
        assert request("low", judge) == request(None, judge)


def test_an_endpoint_at_an_ollama_url_gets_the_openai_form():
    load_project_endpoints(
        {"endpoints": {ENDPOINT: {"url": "http://localhost:11434/v1", "auth": "none"}}}
    )
    config = _action(model_vendor=ENDPOINT, model_name="gpt-oss:20b")
    with _wire(ENDPOINT) as sent:
        _resolve_client(ENDPOINT).invoke(config, "p", {"t": "x"}, None)

    (body,) = sent
    assert body["reasoning_effort"] == "none"
    assert "think" not in body


THOUGHT = "It is short, so a."
THOUGHTFUL = {
    "groq": {
        **CHAT_REPLY,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": ANSWER, "reasoning": THOUGHT},
                "finish_reason": "stop",
            }
        ],
    },
    "cohere": {
        **REPLIES["cohere"],
        "message": {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": THOUGHT},
                {"type": "text", "text": ANSWER},
            ],
        },
    },
    "ollama": {
        **REPLIES["ollama"],
        "message": {"role": "assistant", "content": ANSWER, "thinking": THOUGHT},
    },
}


@pytest.mark.parametrize("json_mode", [True, False], ids=["json", "text"])
@pytest.mark.parametrize("vendor", ["groq", "cohere", "ollama_local", "ollama_cloud"])
def test_the_thinking_of_a_reply_is_not_part_of_the_answer(vendor, json_mode):
    model = next(model for name, model, _ in OWN_FORM if name == vendor)
    config = _action(model_vendor=vendor, model_name=model, reasoning="low", json_mode=json_mode)
    wire = vendor.partition("_")[0]
    with patch.dict(REPLIES, THOUGHTFUL), _wire(wire):
        answer = _resolve_client(vendor).invoke(config, "p", {"t": "x"}, None)
        if "ollama" in vendor:
            client = BATCH[vendor]()
            row = {"target_id": "r1", "content": {"t": "x"}, "prompt": "p"}
            line = client._process_single_task(client.prepare_tasks([row], config)[0], 0, 1)
            assert line["response"]["body"]["choices"][0]["message"]["content"] == ANSWER

    assert answer == [{"label": "a"} if json_mode else {"raw_response": ANSWER}]


@pytest.mark.parametrize("model", [None, "claude-haiku-5-5", "claude-opus-5-5"])
def test_a_claude_judge_with_its_own_model_gets_off_when_it_has_it(model):
    action = _action(model_vendor="anthropic", model_name="claude-opus-4-6", temperature=None)
    with _wire("anthropic") as sent:
        invoke_judge(action, "It is short.", "text", model=model)

    (body,) = sent
    always_thinks = model == "claude-opus-5-5"
    assert body.get("thinking") == (None if always_thinks else {"type": "disabled"})


def test_a_tuner_with_its_own_model_gets_only_off():
    action = _action()

    assert tuner_config(action, None)["reasoning"] == "off"
    assert tuner_config(action, "gpt-6-sol")["reasoning"] == "off"
    assert tuner_config(action, "gpt-5")["reasoning"] is None
    assert tuner_config(_action(reasoning="low"), None)["reasoning"] == "low"
    assert tuner_config(_action(reasoning="low"), "gpt-6-sol")["reasoning"] is None
    assert action["reasoning"] == "off"


def test_a_level_is_in_the_generation_hash_and_no_level_is_not():
    plain = {"kind": "llm", "temperature": 0.4}

    assert _compute_generation_hash({**plain, "reasoning": None}) == _compute_generation_hash(
        plain
    )
    hashes = {_compute_generation_hash({**plain, "reasoning": word}) for word in WORDS}
    assert len(hashes | {_compute_generation_hash(plain)}) == len(WORDS) + 1
