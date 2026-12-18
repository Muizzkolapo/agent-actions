"""``agac run --model ACTION=MODEL`` sets ``model_name`` of LLM actions for one run."""

import pytest

from agent_actions.config.model_override import (
    apply_model_overrides,
    default_label,
    parse_model_overrides,
)
from agent_actions.errors import ConfigurationError


def _configs() -> dict[str, dict]:
    return {
        "read": {"kind": "tool", "model_name": "read_ticket"},
        "classify": {"model_vendor": "openai", "model_name": "gpt-a"},
        "score_1": {"kind": "llm", "model_vendor": "openai", "model_name": "gpt-a"},
        "score_2": {"kind": "llm", "model_vendor": "openai", "model_name": "gpt-a"},
        "review": {"kind": "hitl"},
    }


def _models(configs: dict[str, dict]) -> dict[str, object]:
    return {name: config.get("model_name") for name, config in configs.items()}


@pytest.mark.parametrize(
    ("values", "parsed"),
    [
        (["classify=gpt-b"], (("classify", "gpt-b"),)),
        ([" classify = gpt-b "], (("classify", "gpt-b"),)),
        (["*=gpt-b", "classify=gpt-c"], (("*", "gpt-b"), ("classify", "gpt-c"))),
        # A model name may hold '=' or ':' after the first '='.
        (["classify=org/model:v=2"], (("classify", "org/model:v=2"),)),
        (["classify=gpt-b", "classify=gpt-b"], (("classify", "gpt-b"),)),
    ],
)
def test_each_value_is_an_action_and_a_model(values, parsed):
    assert parse_model_overrides(values) == parsed


@pytest.mark.parametrize("value", ["classify", "classify=", "=gpt-b", " = "])
def test_a_value_that_is_not_action_equals_model_is_refused(value):
    with pytest.raises(ValueError, match="is not ACTION=MODEL"):
        parse_model_overrides([value])


def test_one_action_given_two_models_is_refused():
    with pytest.raises(ValueError, match="'classify' is given two models: gpt-b and gpt-c"):
        parse_model_overrides(["classify=gpt-b", "classify=gpt-c"])


def test_only_the_named_action_changes_and_its_vendor_stays():
    configs = _configs()

    applied = apply_model_overrides(configs, [("classify", "gpt-b")], "wf")

    assert applied == {"classify": ("gpt-a", "gpt-b")}
    assert _models(configs) == {
        "read": "read_ticket",
        "classify": "gpt-b",
        "score_1": "gpt-a",
        "score_2": "gpt-a",
        "review": None,
    }
    assert configs["classify"]["model_vendor"] == "openai"


def test_a_star_sets_every_llm_action_and_no_other_kind():
    configs = _configs()

    apply_model_overrides(configs, [("*", "gpt-b")], "wf")

    assert _models(configs) == {
        "read": "read_ticket",
        "classify": "gpt-b",
        "score_1": "gpt-b",
        "score_2": "gpt-b",
        "review": None,
    }


def test_a_version_base_name_sets_each_version():
    configs = _configs()

    apply_model_overrides(configs, [("score", "gpt-b")], "wf")

    assert _models(configs)["score_1"] == _models(configs)["score_2"] == "gpt-b"
    assert configs["classify"]["model_name"] == "gpt-a"


@pytest.mark.parametrize(
    "overrides",
    [
        [("*", "gpt-b"), ("score", "gpt-c"), ("score_2", "gpt-d")],
        # The order the flags are given in does not matter.
        [("score_2", "gpt-d"), ("score", "gpt-c"), ("*", "gpt-b")],
    ],
)
def test_an_exact_name_wins_over_a_version_base_name_and_that_over_a_star(overrides):
    configs = _configs()

    apply_model_overrides(configs, overrides, "wf")

    assert _models(configs) == {
        "read": "read_ticket",
        "classify": "gpt-b",
        "score_1": "gpt-c",
        "score_2": "gpt-d",
        "review": None,
    }


@pytest.mark.parametrize("name", ["read", "review", "nope"])
def test_a_name_that_is_no_llm_action_is_refused_and_lists_the_llm_actions(name):
    configs = _configs()

    with pytest.raises(ConfigurationError) as raised:
        apply_model_overrides(configs, [("classify", "gpt-b"), (name, "gpt-b")], "wf")

    assert str(raised.value) == (
        f"--model: '{name}' names no LLM action of wf. LLM actions: classify, score_1, score_2"
    )
    # Refused before any config changes.
    assert configs["classify"]["model_name"] == "gpt-a"


def test_a_star_in_a_workflow_without_llm_actions_is_refused():
    configs = {"read": {"kind": "tool", "model_name": "read_ticket"}}

    with pytest.raises(ConfigurationError, match="LLM actions: none"):
        apply_model_overrides(configs, [("*", "gpt-b")], "wf")


def test_the_default_label_names_each_override():
    assert default_label((("*", "gpt-b"), ("score_2", "gpt-d"))) == "model *=gpt-b,score_2=gpt-d"
