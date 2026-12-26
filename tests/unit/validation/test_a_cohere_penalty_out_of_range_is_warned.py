"""A penalty that Cohere does not take is named at preflight, and the request leaves it out.

The config accepts a penalty from -2.0 to 2.0, and Cohere takes one from 0 to 1. A run with
another value still runs, as it did when no penalty reached Cohere.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import cohere
import httpx
import pytest

from agent_actions.llm.providers.cohere.client import CohereClient
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService

PENALTIES = ("frequency_penalty", "presence_penalty")
ANSWER = {
    "id": "c1",
    "finish_reason": "COMPLETE",
    "message": {"role": "assistant", "content": [{"type": "text", "text": '{"label": "a"}'}]},
    "usage": {"tokens": {"input_tokens": 1, "output_tokens": 1}},
}


@pytest.fixture(autouse=True)
def _a_made_up_key(monkeypatch):
    monkeypatch.setenv("COHERE_API_KEY", "k")


def _action(**settings: Any) -> dict[str, Any]:
    return {
        "agent_type": "classify",
        "model_vendor": "cohere",
        "model_name": "command-a-03-2025",
        "api_key": "COHERE_API_KEY",
        **settings,
    }


def _warnings(**settings: Any) -> list[tuple[str, str | None]]:
    configs = {"classify": _action(**settings)}
    result = WorkflowResolutionService(action_configs=configs).resolve_all()
    assert not result.errors
    return [(w.message, w.hint) for w in result.warnings]


def _sent(**settings: Any) -> dict[str, Any]:
    """The penalties in the request that the real SDK sends; the action must get its answer."""
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=ANSWER)

    real = cohere.ClientV2

    def client_on_mock_wire(**kwargs: Any) -> cohere.ClientV2:
        return real(**kwargs, httpx_client=httpx.Client(transport=httpx.MockTransport(handler)))

    with patch("agent_actions.llm.providers.cohere.client.cohere.ClientV2", client_on_mock_wire):
        assert CohereClient.invoke(_action(**settings), "p", {"t": "x"}, None)
    (body,) = bodies
    return {key: body[key] for key in PENALTIES if key in body}


@pytest.mark.parametrize("json_mode", [True, False], ids=["json", "text"])
@pytest.mark.parametrize("value", [1.5, -0.5])
@pytest.mark.parametrize("key", PENALTIES)
def test_a_value_out_of_range_warns_and_is_not_sent(key, value, json_mode):
    assert _warnings(**{key: value}) == [
        (
            f"Action 'classify': vendor 'cohere' takes a {key} from 0 to 1, so agac does not "
            f"send {key}: {value}.",
            f"Write a {key} from 0 to 1 on this action, or {key}: null.",
        )
    ]
    assert _sent(json_mode=json_mode, **{key: value}) == {}


@pytest.mark.parametrize("key", PENALTIES)
@pytest.mark.parametrize("value", [0, 0.5, 1])
def test_a_value_in_range_is_sent_without_a_warning(key, value):
    assert _warnings(**{key: value}) == []
    assert _sent(**{key: value}) == {key: value}


@pytest.mark.parametrize("json_mode", [True, False], ids=["json", "text"])
def test_of_two_penalties_one_is_sent(json_mode):
    """Cohere: "cannot specify both frequency_penalty and presence_penalty"."""
    both = {"frequency_penalty": 0.2, "presence_penalty": 0.3}

    assert _warnings(**both) == [
        (
            "Action 'classify': vendor 'cohere' takes frequency_penalty or presence_penalty, "
            "not both, so agac does not send presence_penalty: 0.3.",
            "Write presence_penalty: null on this action.",
        )
    ]
    assert _sent(json_mode=json_mode, **both) == {"frequency_penalty": 0.2}


def test_a_penalty_of_0_gives_way_and_does_not_warn():
    both = {"frequency_penalty": 0, "presence_penalty": 0.3}

    assert _warnings(**both) == []
    assert _sent(**both) == {"presence_penalty": 0.3}


def test_the_penalty_in_vendor_params_is_the_one_that_is_sent():
    settings = {"frequency_penalty": 0.2, "vendor_params": {"presence_penalty": 0.3}}

    ((message, _),) = _warnings(**settings)

    assert message.endswith("so agac does not send frequency_penalty: 0.2.")
    assert _sent(**settings) == {"presence_penalty": 0.3}


def test_only_the_value_out_of_range_is_left_out():
    settings = {"frequency_penalty": 1.5, "presence_penalty": 0.5}

    assert len(_warnings(**settings)) == 1
    assert _sent(**settings) == {"presence_penalty": 0.5}


@pytest.mark.parametrize("value", ["0.5", False, True, "${PENALTY}"])
def test_a_value_that_is_no_number_warns_and_is_not_sent(value):
    """The default_agent_config of a project may hold one."""
    ((message, _),) = _warnings(frequency_penalty=value)

    assert message.endswith(f"so agac does not send frequency_penalty: {value!r}.")
    assert _sent(frequency_penalty=value) == {}


def test_the_versions_of_an_action_warn_once():
    version = _action(frequency_penalty=1.5, version_base_name="classify")
    configs = {"classify_1": version, "classify_2": version}

    result = WorkflowResolutionService(action_configs=configs).resolve_all()

    assert [w.message.partition(": ")[0] for w in result.warnings] == ["Action 'classify'"]


def test_a_null_and_a_vendor_that_takes_the_value_do_not_warn():
    assert _warnings(frequency_penalty=None) == []
    assert _warnings(model_vendor="ollama_local", frequency_penalty=1.5) == []
