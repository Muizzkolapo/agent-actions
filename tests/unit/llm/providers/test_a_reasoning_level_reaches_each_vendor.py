"""Each word of an action's ``reasoning`` is in its request as the vendor names it.

The online request and the batch line hold the same value, and a word that the model cannot
do is in ``MAP`` as refused. A level is for the model of the action, so a judge or a tuner with
a model of its own gets none. It gets ``off``, when its model has it.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from agent_actions.expectations.judge import judge_call
from agent_actions.llm.batch.services.side_batch import submit_side_batch
from agent_actions.llm.providers import capabilities
from agent_actions.tune.tuner import tuner_config
from agent_actions.workflow.executor import _compute_generation_hash
from tests.unit.expectations.judging import invoke_judge
from tests.unit.llm.providers.test_the_key_table_changes_no_request import (
    BASE_URL,
    BATCH,
    CASES,
    ENDPOINT,
    _body,
    _wire,
)

WORDS = ("off", "low", "medium", "high", "max")


def _efforts(*efforts: str | None) -> dict[str, dict[str, Any] | None]:
    return {
        word: {"reasoning_effort": effort} if effort else None
        for word, effort in zip(WORDS, efforts, strict=True)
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
    return body["body"] if path == "batch" else body


@pytest.mark.parametrize(("vendor", "model", "word", "sent"), SENT)
def test_a_level_adds_its_names_to_each_request_and_nothing_else(vendor, model, word, sent):
    for path, mode in [(path, mode) for path, name, mode in CASES if name == vendor]:
        plain = _request(path, vendor, mode, model_name=model)

        assert _request(path, vendor, mode, model_name=model, reasoning=word) == {
            **plain,
            **sent,
        }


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
