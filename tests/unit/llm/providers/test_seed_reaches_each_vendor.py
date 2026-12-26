"""An action's ``seed`` is in each request it sends, and in no judge request.

The votes of a judge are one prompt sent more than once. With one seed they are the same vote.
"""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import patch

import pytest

from agent_actions.expectations.judge import judge_call
from agent_actions.llm.batch.services.side_batch import submit_side_batch
from tests.unit.expectations.judging import invoke_judge
from tests.unit.llm.providers.test_the_key_table_changes_no_request import (
    BATCH,
    CASES,
    _body,
    _wire,
)

# Where a request holds the seed: a chat body, unless the vendor is named here.
IN_OPTIONS = "options.seed"
PLACES = {
    ("online", "gemini"): "generationConfig.seed",
    ("batch", "gemini"): "request.generation_config.seed",
    ("online", "ollama_local"): IN_OPTIONS,
    ("online", "ollama_cloud"): IN_OPTIONS,
    ("batch chat", "ollama_local"): IN_OPTIONS,
    ("batch chat", "ollama_cloud"): IN_OPTIONS,
}
WITH_A_SEED = [case for case in CASES if case[1] != "anthropic"]


def _seeds(body: Any, place: str = "") -> dict[str, Any]:
    """Every value under the name ``seed`` in *body*, by where it is."""
    if isinstance(body, list):
        body = dict(enumerate(body))
    if not isinstance(body, dict):
        return {}
    found: dict[str, Any] = {}
    for name, value in body.items():
        if name == "seed":
            found[f"{place}{name}"] = value
        found |= _seeds(value, f"{place}{name}.")
    return found


def _place(path: str, vendor: str) -> str:
    return PLACES.get((path, vendor), "body.seed" if path == "batch" else "seed")


def _in_vendor_params(vendor: str, seed: int) -> dict[str, Any]:
    """A seed as an action sets it with ``vendor_params``."""
    return {"vendor_params": {"options": {"seed": seed}} if "ollama" in vendor else {"seed": seed}}


@pytest.mark.parametrize("seed", [7, 0])
@pytest.mark.parametrize(("path", "vendor", "mode"), WITH_A_SEED)
def test_the_request_holds_the_seed(path, vendor, mode, seed):
    assert _seeds(_body(path, vendor, mode, {"seed": seed})) == {_place(path, vendor): seed}


@pytest.mark.parametrize(("path", "vendor", "mode"), [c for c in CASES if c[1] == "anthropic"])
def test_claude_gets_no_seed(path, vendor, mode):
    assert _body(path, vendor, mode, {"seed": 7}) == _body(path, vendor, mode, {})


@pytest.mark.parametrize(
    ("path", "vendor", "mode"),
    [case for case in WITH_A_SEED if not (case[0] == "batch" and "ollama" in case[1])],
)
def test_a_seed_in_vendor_params_wins(path, vendor, mode):
    theirs = _in_vendor_params(vendor, 2)

    both = _body(path, vendor, mode, {**theirs, "seed": 1})

    assert _seeds(both) == {_place(path, vendor): 2}
    assert both == _body(path, vendor, mode, theirs)


def _action(vendor: str, **settings: Any) -> dict[str, Any]:
    return {
        "agent_type": "classify",
        "model_vendor": vendor,
        "model_name": "m",
        "api_key": "SHARED_KEY_TEST",
        "json_mode": True,
        "temperature": 0.4,
        "seed": 7,
        **_in_vendor_params(vendor, 8),
        **settings,
    }


@pytest.mark.parametrize("vendor", ["openai", "gemini", "groq", "cohere", "ollama_local"])
def test_no_online_vote_carries_a_seed(vendor):
    with _wire(vendor) as sent:
        invoke_judge(_action(vendor), "It is short.", "text", votes=3)

    assert [_seeds(body) for body in sent] == [{}] * 3


@pytest.mark.parametrize("vendor", ["openai", "gemini", "groq", "ollama_local"])
def test_no_line_of_a_judge_batch_carries_a_seed(vendor):
    """All its lines are sent under the settings of its first call, here one of a single vote."""
    calls = [
        judge_call("It is short.", "text", key="one", votes=1),
        judge_call("It is polite.", "text", key="three", votes=3),
    ]
    with patch(
        "agent_actions.llm.batch.services.shared.submit_recovery_batch",
        return_value=("batch-1", "submitted"),
    ) as submit:
        submit_side_batch(
            BATCH[vendor](),
            "judge",
            {call.key: call for call in calls},
            _action(vendor),
            file_name="f.json",
            attempt=1,
            output_directory="out",
        )

    assert [_seeds(line) for line in submit.call_args.kwargs["tasks"]] == [{}] * 4


def test_a_judge_call_keeps_the_other_settings_and_the_actions_own_config():
    vendor_params = {
        "seed": 7,
        "user": "u",
        "options": {"seed": 7, "num_ctx": 8192},
        "extra_body": {"seed": 7, "min_p": 0.05},
    }
    action = _action("openai", vendor_params=vendor_params)
    before = copy.deepcopy(action)

    config = judge_call("It is short.", "text", key="k").request_config(action)

    assert config["temperature"] == 0.4
    assert config["vendor_params"] == {
        "user": "u",
        "options": {"num_ctx": 8192},
        "extra_body": {"min_p": 0.05},
    }
    assert action == before
