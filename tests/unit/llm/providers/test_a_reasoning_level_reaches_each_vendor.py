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

from agent_actions.expectations.judge import judge_call
from agent_actions.llm.batch.services.side_batch import submit_side_batch
from agent_actions.llm.providers import capabilities, client_base
from agent_actions.llm.providers.anthropic.client import AnthropicClient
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
    BASE_URL,
    BATCH,
    CASES,
    ENDPOINT,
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


def _request(path: str, vendor: str, mode: str, **settings: Any) -> dict[str, Any]:
    body = _body(path, vendor, mode, settings)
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
