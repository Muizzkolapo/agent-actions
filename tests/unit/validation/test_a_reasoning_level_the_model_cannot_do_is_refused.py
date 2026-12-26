"""An action's ``reasoning`` that its model cannot do is refused before the run.

A word that means the opposite on some models costs money without a word, so ``off`` on a
model that always reasons is an error that names the lowest level. So is a level beside the
vendor's own name for it in ``vendor_params``.

YAML reads a bare ``off`` as false, wherever the key is written.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agent_actions.config.manager import ConfigManager
from agent_actions.config.schema import ActionConfig, DefaultsConfig
from agent_actions.errors import ConfigurationError
from agent_actions.llm.config.endpoints import load_project_endpoints
from agent_actions.llm.providers.capabilities import SDK_VENDORS
from agent_actions.output.response.config_schema import AgentConfig, DefaultAgentConfig
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService
from agent_actions.workflow.executor import _compute_generation_hash
from tests.unit.llm.providers.test_a_reasoning_level_reaches_each_vendor import (
    MAP,
    REFUSED,
    SENT,
    WORDS,
)
from tests.unit.llm.providers.test_the_key_table_changes_no_request import BASE_URL, ENDPOINT

URL = "http://lab.invalid/v1"


@pytest.fixture(autouse=True)
def _no_key_checks_and_one_endpoint(monkeypatch):
    monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")
    load_project_endpoints({"endpoints": {ENDPOINT: {"url": URL, "auth": "none"}}})


def _result(**config: Any):
    schema = {"label": "string"}
    action = {"model_vendor": "openai", "model_name": "gpt-6-luna", "schema": schema, **config}
    if action["model_vendor"] == BASE_URL:
        action |= {"model_vendor": "openai", "base_url": URL}
    return WorkflowResolutionService(action_configs={"classify": action}).resolve_all()


def _errors(**config: Any) -> list[tuple[str, str, str | None]]:
    return [(e.location.config_field, e.message, e.hint) for e in _result(**config).errors]


# ── What the model can do ─────────────────────────────────────────────


@pytest.mark.parametrize(("vendor", "model", "word"), REFUSED)
def test_a_word_the_model_cannot_do_is_refused_and_the_lowest_level_is_named(vendor, model, word):
    taken = [name for name in WORDS if MAP[vendor, model][name] is not None]

    ((field, message, hint),) = _errors(model_vendor=vendor, model_name=model, reasoning=word)

    assert field == "reasoning"
    assert f"model '{model}' takes no reasoning: {word}" in message
    assert all(name in message for name in taken)
    levels = [name for name in taken if name != "off"]
    assert (f"Write reasoning: {levels[0]}" if levels else "Write reasoning: null") in hint


@pytest.mark.parametrize(("vendor", "model", "word", "sent"), SENT)
def test_a_word_the_model_can_do_passes(vendor, model, word, sent):
    assert _errors(model_vendor=vendor, model_name=model, reasoning=word) == []


def test_off_on_gpt_5_names_low():
    assert _errors(model_name="gpt-5", reasoning="off") == [
        (
            "reasoning",
            "Action 'classify': model 'gpt-5' takes no reasoning: off, only low, medium, high or "
            "max.",
            "Write reasoning: low on this action, the lowest that agac can set on this model, or "
            "use another model.",
        )
    ]


def test_a_level_on_a_model_that_does_not_reason_names_the_ways_out():
    assert _errors(model_name="gpt-4o", reasoning="low") == [
        (
            "reasoning",
            "Action 'classify': model 'gpt-4o' takes no reasoning: low, only off.",
            "Write reasoning: null on this action, or use a model that takes a level. If this "
            "model takes reasoning_effort, set it in vendor_params.",
        )
    ]


@pytest.mark.parametrize(
    ("vendor", "model", "word", "message", "hint"),
    [
        (
            "gemini",
            "gemini-3.8-flash",
            "off",
            "model 'gemini-3.8-flash' takes no reasoning: off, only low, medium, high or max.",
            "Write reasoning: low on this action, the lowest that agac can set on this model, or "
            "use another model.",
        ),
        (
            "gemini",
            "gemini-2.5-pro",
            "low",
            "model 'gemini-2.5-pro' takes no reasoning: low.",
            "Write reasoning: null on this action, or use a model that takes a level. If this "
            "model takes thinking_config, set it in vendor_params.",
        ),
        (
            "gemini",
            "gemini-2.5-flash",
            "high",
            "model 'gemini-2.5-flash' takes no reasoning: high, only off.",
            "Write reasoning: null on this action, or use a model that takes a level. If this "
            "model takes thinking_config, set it in vendor_params.",
        ),
        (
            "groq",
            "llama-3.3-70b-versatile",
            "low",
            "model 'llama-3.3-70b-versatile' takes no reasoning: low, only off.",
            "Write reasoning: null on this action, or use a model that takes a level. If this "
            "model takes reasoning_effort, set it in vendor_params.",
        ),
        (
            "ollama_local",
            "gpt-oss:20b",
            "off",
            "model 'gpt-oss:20b' takes no reasoning: off, only low, medium, high or max.",
            "Write reasoning: low on this action, the lowest that agac can set on this model, or "
            "use another model.",
        ),
    ],
)
def test_the_refusal_on_each_vendor_names_its_way_out(vendor, model, word, message, hint):
    assert _errors(model_vendor=vendor, model_name=model, reasoning=word) == [
        ("reasoning", f"Action 'classify': {message}", hint)
    ]


@pytest.mark.parametrize("vendor", ["tool", "hitl", "agac-provider"])
def test_an_action_that_sends_no_request_passes(vendor):
    for word in WORDS:
        config = {"reasoning": word, "vendor_params": {"reasoning_effort": "low"}}
        assert _errors(model_vendor=vendor, model_name="gpt-5", **config) == []


@pytest.mark.parametrize("vendor", [*SDK_VENDORS, ENDPOINT, BASE_URL])
def test_no_level_is_never_refused(vendor):
    assert _errors(model_vendor=vendor, model_name="m", reasoning=None) == []


def test_the_check_loads_no_sdk():
    """`agac inspect` of a workflow must not pay for an SDK, or need one."""
    script = """
        import os, sys
        os.environ["AA_SKIP_ENV_VALIDATION"] = "1"
        from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService
        actions = {
            "a": {"model_vendor": "openai", "model_name": "gpt-5", "reasoning": "off"},
            "b": {"model_vendor": "anthropic", "model_name": "claude-opus-4-6",
                  "reasoning": "low", "temperature": 0.3},
            "c": {"model_vendor": "openai", "model_name": "gpt-5.1", "reasoning": "low",
                  "temperature": 0.3},
            "d": {"model_vendor": "gemini", "model_name": "gemini-3.8-flash", "reasoning": "off"},
            "e": {"model_vendor": "groq", "model_name": "openai/gpt-oss-20b", "reasoning": "off"},
            "f": {"model_vendor": "cohere", "model_name": "command-r", "reasoning": "low"},
            "g": {"model_vendor": "ollama_local", "model_name": "gpt-oss", "reasoning": "off"},
        }
        result = WorkflowResolutionService(action_configs=actions).resolve_all()
        sdks = {"openai", "anthropic", "google.genai", "groq", "cohere", "ollama"}
        print(len(result.errors), sorted(sdks & set(sys.modules)))
    """
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)], capture_output=True, text=True, check=True
    )
    assert done.stdout.split("\n")[-2] == "7 []"


# ── Beside another setting ────────────────────────────────────────────


@pytest.mark.parametrize("vendor", ["openai", BASE_URL, ENDPOINT, "llamafile"])
@pytest.mark.parametrize(
    ("vendor_params", "place"),
    [
        ({"reasoning_effort": "high"}, "vendor_params"),
        ({"reasoning_effort": None}, "vendor_params"),
        ({"extra_body": {"reasoning_effort": "high"}}, "vendor_params.extra_body"),
    ],
)
def test_a_level_beside_the_vendors_own_name_is_refused(vendor, vendor_params, place):
    config = {"model_vendor": vendor, "vendor_params": vendor_params}

    assert _errors(**config, reasoning="low") == [
        (
            f"{place}.reasoning_effort",
            f"Action 'classify': reasoning: low and {place}.reasoning_effort set the same thing.",
            "Remove one of the two, or write reasoning: null on this action.",
        )
    ]
    assert _errors(**config, reasoning=None) == []


@pytest.mark.parametrize("word", ["off", "low"])
@pytest.mark.parametrize("name", ["thinking", "output_config"])
@pytest.mark.parametrize("place", ["vendor_params", "vendor_params.extra_body"])
def test_a_level_beside_either_name_of_claude_is_refused(place, name, word):
    value = {name: {"type": "adaptive"} if name == "thinking" else {"format": {}}}
    config = {
        "model_vendor": "anthropic",
        "model_name": "claude-opus-4-6",
        "max_tokens": 16000,
        "vendor_params": value if place == "vendor_params" else {"extra_body": value},
    }

    def errors(level: str | None) -> list[tuple[str, str, str | None]]:
        # The oldest SDK that agac takes knows no output_config, and says so on its own.
        return [e for e in _errors(**config, reasoning=level) if e[0] != "vendor_params"]

    assert errors(word) == [
        (
            f"{place}.{name}",
            f"Action 'classify': reasoning: {word} and {place}.{name} set the same thing.",
            "Remove one of the two, or write reasoning: null on this action.",
        )
    ]
    assert errors(None) == []


@pytest.mark.parametrize(
    ("vendor", "model", "name", "value"),
    [
        ("gemini", "gemini-3.8-flash", "thinking_config", {"thinking_level": "HIGH"}),
        ("gemini", "gemini-3.8-flash", "thinking_config", {"thinking_budget": 512}),
        ("gemini", "gemini-3.8-flash", "thinking_config", {"include_thoughts": True}),
        ("gemini", "gemini-3.8-flash", "thinking_config", None),
        ("groq", "openai/gpt-oss-20b", "reasoning_effort", "high"),
        ("cohere", "command-a-plus-05-2026", "thinking", {"type": "disabled"}),
        ("cohere", "command-a-plus-05-2026", "thinking", {"token_budget": 9}),
        ("ollama_local", "qwen3:8b", "think", False),
        ("ollama_cloud", "gpt-oss:120b-cloud", "think", "high"),
    ],
)
def test_a_level_beside_the_name_of_each_vendor_is_refused(vendor, model, name, value):
    """vendor_params replace the whole value, so a part of it also removes the level."""
    action = {"model_vendor": vendor, "model_name": model}
    for run_mode in ("online", "batch") if vendor != "cohere" else ("online",):
        config = {**action, "run_mode": run_mode, "vendor_params": {name: value}}

        ((field, message, _),) = _errors(**config, reasoning="low")

        assert field == f"vendor_params.{name}"
        assert f"reasoning: low and vendor_params.{name} set the same thing." in message
        assert _errors(**config, reasoning=None) == []

    nested = {"extra_body": {name: value}}
    fields = [field for field, _, _ in _errors(**action, reasoning="low", vendor_params=nested)]
    # The request of the others takes no extra_body, which is an error of its own.
    refused = [] if vendor == "groq" else ["vendor_params"]
    assert fields == [*refused, f"vendor_params.extra_body.{name}"]


@pytest.mark.parametrize(
    ("vendor", "model", "vendor_params"),
    [
        ("gemini", "gemini-3.8-flash", {"top_k": 40}),
        ("groq", "openai/gpt-oss-20b", {"reasoning_format": "parsed"}),
        ("cohere", "command-a-plus-05-2026", {"k": 40}),
        ("ollama_local", "qwen3:8b", {"options": {"num_ctx": 8192}, "keep_alive": "10m"}),
    ],
)
def test_another_name_of_each_vendor_stays(vendor, model, vendor_params):
    config = {"model_vendor": vendor, "model_name": model, "vendor_params": vendor_params}

    assert _errors(**config, reasoning="low") == []


@pytest.mark.parametrize("model", ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-flash-latest"])
def test_a_level_changes_no_warning_of_a_gemini_temperature(model):
    config = {"model_vendor": "gemini", "model_name": model, "temperature": 0.3, "top_p": 0.9}
    plain, level = (_result(**config, reasoning=word) for word in (None, "low"))

    assert plain.errors == level.errors == []
    assert [w.message for w in level.warnings] == [w.message for w in plain.warnings]
    ignored = ["temperature", "top_p"] if model == "gemini-3.8-flash" else []
    assert [w.location.config_field for w in level.warnings] == ignored


def test_other_vendor_params_stay():
    params = {"service_tier": "flex", "extra_body": {"verbosity": "low"}}

    assert _errors(reasoning="low", vendor_params=params) == []


@pytest.mark.parametrize(
    ("model", "word", "refused"),
    [
        ("gpt-5.1", None, False),
        ("gpt-5.1", "off", False),
        ("gpt-5.1", "low", True),
        ("gpt-5.4", "max", True),
        ("gpt-6-luna", None, True),
        ("gpt-6-luna", "off", False),
        ("gpt-6-luna", "low", True),
        ("gpt-6-sol", "off", False),
        ("gpt-6.1-terra", "off", False),
        ("gpt-4o", "off", False),
        ("gpt-6-cyber", "low", False),
    ],
)
def test_a_temperature_is_refused_while_the_level_makes_the_model_reason(model, word, refused):
    errors = _errors(model_name=model, reasoning=word, temperature=0.3)

    assert [field for field, _, _ in errors] == ["temperature"] * refused
    if refused:
        ((_, message, hint),) = errors
        assert "takes only the default temperature (1), not 0.3." in message
        assert hint == (
            "Set temperature: 1 on this action, set reasoning: off, "
            "or use a model that does not reason."
        )


def test_a_temperature_on_a_model_that_cannot_stop_reasoning_is_not_told_to():
    ((field, _, hint),) = _errors(model_name="gpt-5", reasoning="low", temperature=0.3)

    assert field == "temperature"
    assert "reasoning: off" not in hint


def test_a_temperature_in_vendor_params_beside_a_level_is_refused():
    errors = _errors(reasoning="low", vendor_params={"temperature": 0.3})

    assert [field for field, _, _ in errors] == ["vendor_params.temperature"]


def test_a_top_p_is_warned_of_only_while_the_level_makes_the_model_reason():
    def fields(word: str) -> list[str]:
        return [w.location.config_field for w in _result(reasoning=word, top_p=0.9).warnings]

    assert fields("low") == ["top_p"]
    assert fields("off") == []


# ── Beside another setting, on Claude ─────────────────────────────────


def _claude(model: str = "claude-opus-4-6", **config: Any) -> dict[str, Any]:
    return {"model_vendor": "anthropic", "model_name": model, "max_tokens": 16000, **config}


@pytest.mark.parametrize(
    ("config", "field", "problem", "fix"),
    [
        (
            {"temperature": 0.3},
            "temperature",
            "temperature must be 1 or unset, not 0.3",
            "Write temperature: null on this action",
        ),
        (
            {"top_p": 0.9},
            "top_p",
            "top_p must be 0.95 or more, or unset, not 0.9",
            "Write top_p: null on this action",
        ),
        (
            {"vendor_params": {"extra_body": {"top_k": 40}}},
            "vendor_params.extra_body.top_k",
            "top_k must be unset, not 40",
            "Remove top_k from vendor_params.extra_body",
        ),
        (
            {"vendor_params": {"tool_choice": {"type": "any"}}},
            "vendor_params.tool_choice",
            "tool_choice cannot force a tool (type 'any'); use auto or none",
            "Remove tool_choice from vendor_params",
        ),
    ],
)
@pytest.mark.parametrize("word", WORDS)
def test_what_claude_refuses_beside_thinking_is_refused_beside_a_level(
    word, config, field, problem, fix
):
    expected = [
        (
            field,
            f"Action 'classify': with reasoning: {word}, {problem}.",
            f"{fix}, or write reasoning: off.",
        )
    ]

    assert _errors(**_claude(reasoning=word, **config)) == (expected if word != "off" else [])


@pytest.mark.parametrize(
    "config",
    [
        {"temperature": 1},
        {"temperature": None, "top_p": None},
        {"top_p": 0.95},
        {"vendor_params": {"tool_choice": {"type": "auto"}, "service_tier": "auto"}},
    ],
)
def test_what_claude_takes_beside_thinking_passes(config):
    assert _errors(**_claude(reasoning="low", **config)) == []


@pytest.mark.parametrize("model", ["claude-opus-4-7", "claude-opus-5-5", "claude-mythos-preview"])
def test_a_fix_that_does_not_help_the_claude_model_is_not_named(model):
    """Claude 4.7 and later take no temperature with thinking off, and some have no off."""
    ((field, _, hint),) = _errors(**_claude(model, reasoning="low", temperature=0.3))

    assert (field, hint) == ("temperature", "Write temperature: null on this action.")


@pytest.mark.parametrize(
    ("model", "refused"),
    [
        ("claude-opus-4-6", True),
        ("claude-sonnet-5-5", True),
        ("claude-opus-5-5", True),
        ("claude-fable-5-1", True),
        ("claude-haiku-5-5", False),
        ("claude-sonnet-5", False),
        ("claude-opus-5", False),
        ("claude-fable-5", False),
        ("claude-mythos-5", False),
    ],
)
def test_a_forced_tool_beside_thinking_is_refused_only_where_the_api_refuses_it(model, refused):
    forced = {"tool_choice": {"type": "tool", "name": "classify"}}

    level = _errors(**_claude(model, vendor_params=forced), reasoning="low")
    by_hand = _errors(**_claude(model, vendor_params={**forced, "thinking": {"type": "adaptive"}}))

    assert [field for field, _, _ in level] == ["vendor_params.tool_choice"] * refused
    assert [field for field, _, _ in by_hand] == ["vendor_params"] * refused


@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize("model", ["claude-opus-4-6", "claude-sonnet-5-5"])
def test_a_claude_level_with_no_max_tokens_is_warned_of(model, word):
    def warned(**config: Any) -> list[tuple[str, str, str | None]]:
        result = _result(**{**_claude(model, reasoning=word), **config})
        return [(w.location.config_field, w.message, w.hint) for w in result.warnings]

    expected = [
        (
            "max_tokens",
            f"Action 'classify': reasoning: {word} with no max_tokens: agac sends max_tokens: "
            "4096, and the thinking counts against it.",
            "Set max_tokens on this action, with room for the thinking and the answer.",
        )
    ]

    assert warned(max_tokens=None) == (expected if word != "off" else [])
    assert warned(max_tokens=2048) == []
    assert warned(max_tokens=None, vendor_params={"max_tokens": 2048}) == []


def test_no_level_and_another_vendor_need_no_max_tokens():
    assert _result(**_claude(max_tokens=None)).warnings == []
    assert _result(reasoning="low").warnings == []


# ── Where the key is written ──────────────────────────────────────────

PROJECT = "project_name: p\ndefault_agent_config:\n  api_key: OPENAI_API_KEY\n{0}"
WORKFLOW = """\
name: w
description: "Levels"
defaults:
  model_vendor: openai
  model_name: gpt-6-luna
{defaults}actions:
{actions}"""
BRANCH = """\
branch: pair
description: "One action"
actions:
  - name: inner
    intent: "Label it"
    prompt: $pair.Label
    schema: { label: string }
    context_scope: { observe: [source.text] }
"""


def _action(name: str, *lines: str) -> str:
    own = "".join(f"    {line}\n" for line in lines)
    return f"""\
  - name: {name}
    intent: "Label it"
    prompt: "Label it."
    schema: {{ label: string }}
    context_scope: {{ observe: [source.text] }}
{own}"""


def _load(root: Path, actions: str, defaults: str = "", project: str = "") -> dict[str, dict]:
    """Every action as the run gets it, from YAML text."""
    config = root / "agent_workflow" / "w" / "agent_config"
    config.mkdir(parents=True)
    for folder in ("templates", "prompt_store", "branches"):
        (root / folder).mkdir()
    (root / "branches" / "pair.yml").write_text(BRANCH)
    (root / "prompt_store" / "pair.md").write_text("{prompt Label}\nLabel it.\n{end_prompt}\n")
    (root / "agent_actions.yml").write_text(PROJECT.format(project))
    (config / "w.yml").write_text(WORKFLOW.format(defaults=defaults, actions=actions))
    manager = ConfigManager(
        str(config / "w.yml"), str(root / "agent_actions.yml"), project_root=root
    )
    manager.load_configs()
    manager.merge_agent_configs(manager.get_user_agents())
    return manager.get_all_agent_configs_as_dicts()


INCLUDE = "  - include: pair\n"
# Each place that takes the key: how a value is written there, and the action that gets it.
PLACES: dict[str, tuple[str, dict[str, str]]] = {
    "action": ("a", {"actions": _action("a", "reasoning: {}")}),
    "defaults": ("a", {"actions": _action("a"), "defaults": "  reasoning: {}\n"}),
    "default_agent_config": ("a", {"actions": _action("a"), "project": "  reasoning: {}\n"}),
    "include defaults": (
        "inner",
        {"actions": f"{INCLUDE}    defaults:\n      reasoning: {{}}\n"},
    ),
    "include override": (
        "inner",
        {"actions": f"{INCLUDE}    override:\n      inner:\n        reasoning: {{}}\n"},
    ),
}


def _load_with(root: Path, place: str, value: str) -> dict[str, Any]:
    name, parts = PLACES[place]
    # Not str.format: the text of an action holds braces.
    return _load(root, **{k: v.replace("{}", value) for k, v in parts.items()})[name]


@pytest.mark.parametrize(
    ("written", "word"), [("off", "off"), ("false", "off"), ('"off"', "off"), ("low", "low")]
)
@pytest.mark.parametrize("place", PLACES)
def test_a_bare_off_loads_as_off(tmp_path, place, written, word):
    action = _load_with(tmp_path, place, written)

    assert action["reasoning"] == word
    assert _compute_generation_hash(action) == _compute_generation_hash(
        {**action, "reasoning": word}
    )


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("on", "true is not a level; YAML reads a bare on, yes or true as true"),
        ("true", "true is not a level; YAML reads a bare on, yes or true as true"),
        ("minimal", "Input should be 'off', 'low', 'medium', 'high' or 'max'"),
        ("none", "Input should be 'off', 'low', 'medium', 'high' or 'max'"),
        ("3", "Input should be 'off', 'low', 'medium', 'high' or 'max'"),
    ],
)
@pytest.mark.parametrize("place", PLACES)
def test_a_wrong_word_is_refused(tmp_path, place, written, said):
    with pytest.raises((ConfigurationError, ValidationError)) as caught:
        _load_with(tmp_path, place, written)

    error: BaseException | None = caught.value
    texts = []
    while error is not None:
        texts.append(f"{error} {getattr(error, 'context', '')}")
        error = error.__cause__
    assert "reasoning" in " ".join(texts)
    assert said in " ".join(texts)


@pytest.mark.parametrize("model", [ActionConfig, DefaultsConfig, DefaultAgentConfig, AgentConfig])
def test_each_model_that_takes_the_key_reads_and_refuses_the_same_words(model):
    needed = {ActionConfig: {"name": "a", "intent": "i"}, AgentConfig: {"agent_type": "a"}}
    base = needed.get(model, {})

    for value, word in [(False, "off"), (None, None), *((w, w) for w in WORDS)]:
        assert model.model_validate({**base, "reasoning": value}).reasoning == word
    for value in (True, "on", "OFF", "none", "", 1, ["low"]):
        with pytest.raises(ValidationError, match="reasoning"):
            model.model_validate({**base, "reasoning": value})


def test_null_on_an_action_drops_the_level_that_it_inherits(tmp_path):
    actions = _action("inherits") + _action("drops", "reasoning: null")
    levels = {"project": "  reasoning: low\n", "defaults": "  reasoning: high\n"}

    for level in ({"project": levels["project"]}, {"defaults": levels["defaults"]}, levels):
        loaded = _load(tmp_path / "-".join(level), actions, **level)
        plain = _load(tmp_path / "-".join(level) / "plain", _action("drops"))

        assert loaded["inherits"]["reasoning"] == ("high" if "defaults" in level else "low")
        assert loaded["drops"]["reasoning"] is None
        assert _compute_generation_hash(loaded["drops"]) == _compute_generation_hash(
            plain["drops"]
        )


@pytest.mark.parametrize("value", ['"{{ i }}"', "{{ i }}", "${i}"])
def test_each_version_takes_its_own_word(tmp_path, value):
    versions = 'versions: { param: i, range: ["off", low, max] }'

    loaded = _load(tmp_path, _action("a", f"reasoning: {value}", versions))

    assert {name: action["reasoning"] for name, action in loaded.items()} == {
        "a_off": "off",
        "a_low": "low",
        "a_max": "max",
    }


@pytest.mark.parametrize("value", ['"{{ i }}"', "{{ i }}", "${i}"])
def test_a_bare_off_among_the_versions_is_refused_with_its_fix(tmp_path, value):
    """The range of `versions:` holds text and numbers, so false is 0 there."""
    versions = "versions: { param: i, range: [off, low, max] }"

    with pytest.raises(ConfigurationError) as caught:
        _load(tmp_path, _action("a", f"reasoning: {value}", versions))

    assert 'Write "off" in quotes there' in str(caught.value.context)


def test_a_level_and_an_effort_from_two_places_are_refused(tmp_path):
    effort = "vendor_params: { reasoning_effort: high }"
    pairs = [
        {"actions": _action("a", effort), "defaults": "  reasoning: low\n"},
        {"actions": _action("a", "reasoning: low"), "defaults": f"  {effort}\n"},
        {"actions": _action("a", "reasoning: low"), "project": f"  {effort}\n"},
        {"actions": _action("a"), "project": f"  {effort}\n", "defaults": "  reasoning: low\n"},
    ]
    for number, parts in enumerate(pairs):
        loaded = _load(tmp_path / str(number), **parts)
        result = WorkflowResolutionService(action_configs=loaded).resolve_all()

        assert ["vendor_params.reasoning_effort"] == [
            error.location.config_field for error in result.errors
        ]


def test_one_level_in_defaults_is_read_by_each_vendor(tmp_path):
    claude = (
        "model_vendor: anthropic",
        "model_name: claude-opus-5-5",
        "api_key: ANTHROPIC_API_KEY",
    )
    actions = _action("asks_openai") + _action("asks_claude", *claude)

    def refused(level: str) -> dict[str | None, tuple[str, str | None]]:
        loaded = _load(tmp_path / level, actions, f"  reasoning: {level}\n  max_tokens: 9000\n")
        assert {action["reasoning"] for action in loaded.values()} == {level}
        result = WorkflowResolutionService(action_configs=loaded).resolve_all()
        assert result.warnings == []
        return {e.referenced_agent: (e.location.config_field, e.hint) for e in result.errors}

    assert refused("low") == {}
    assert refused("off") == {
        "asks_claude": (
            "reasoning",
            "Write reasoning: low on this action, the lowest that agac can set on this model, or "
            "use another model.",
        )
    }


def test_a_level_of_the_defaults_is_checked_for_the_model_of_each_action(tmp_path):
    models = {
        "luna": ("openai", "gpt-6-luna"),
        "flash": ("gemini", "gemini-3.8-flash"),
        "alias": ("google", "gemini-3-pro-preview"),
        "budget": ("gemini", "gemini-2.5-flash"),
        "oss": ("groq", "openai/gpt-oss-120b"),
        "llama": ("groq", "llama-3.3-70b-versatile"),
        "command": ("cohere", "command-a-plus-05-2026"),
        "daemon": ("ollama_local", "gpt-oss:20b"),
        "cloud": ("ollama_cloud", "qwen3:8b"),
    }
    refused = {
        "off": {"flash", "alias", "oss", "daemon"},
        "medium": {"alias", "budget", "llama"},
        "max": {"budget", "llama"},
    }
    for word, names in refused.items():
        for own in ("", "reasoning: null"):
            actions = "".join(
                _action(
                    name,
                    f"model_vendor: {vendor}",
                    f"model_name: {model}",
                    *([own] if own and name in names else []),
                )
                for name, (vendor, model) in models.items()
            )
            loaded = _load(tmp_path / f"{word}{len(own)}", actions, f"  reasoning: {word}\n")
            errors = WorkflowResolutionService(action_configs=loaded).resolve_all().errors

            assert {error.referenced_agent for error in errors} == (set() if own else names)


def test_a_tool_a_review_and_a_built_in_step_may_have_a_level(tmp_path):
    """They send no request to a model, and they inherit the level of the others."""
    project = "mcp_servers:\n  dbt: { command: uvx }\n"
    search = _action("search", "dependencies: [label]").replace(
        "observe: [source.text]",
        "observe: [label.label], "
        "retrieve: { near: { from: label, text: label, query: label.label } }",
    )
    own = "    context_scope: { observe: [source.text] }\n    reasoning: off\n"
    others = f"""\
  - name: clean
    kind: tool
    impl: clean
    intent: "Clean it"
    schema: {{ text: string }}
{own}  - name: review
    kind: hitl
    intent: "Review it"
    hitl: {{ instructions: "Look at it" }}
{own}  - name: ask
    kind: mcp
    server: dbt
    tool: get_lineage
    intent: "Ask the server"
    schema: {{ text: string }}
{own}"""

    loaded = _load(tmp_path, _action("label") + search + others, "  reasoning: off\n", project)

    kinds = {name: action["kind"] for name, action in loaded.items()}
    assert kinds == {
        "label": "llm",
        "search__near": "tool",
        "search": "llm",
        "clean": "tool",
        "review": "hitl",
        "ask": "tool",
    }
    assert {action["reasoning"] for action in loaded.values()} == {"off"}
    # A model that cannot switch it off is refused on the actions that call one, and no other.
    for action in loaded.values():
        action["model_name"] = "gpt-5"
    errors = WorkflowResolutionService(action_configs=loaded).resolve_all().errors
    assert {error.referenced_agent for error in errors} == {"label", "search"}


COHERE = {"model_vendor": "cohere", "model_name": "command-a-plus-05-2026"}


@pytest.mark.parametrize(
    ("word", "settings", "warned"),
    [
        ("high", {"max_tokens": 1000}, "max_tokens: 1000"),
        ("low", {"max_tokens": 2023}, "max_tokens: 2023"),
        ("low", {"max_tokens": 9, "vendor_params": {"max_tokens": 9000}}, None),
        ("low", {"vendor_params": {"max_tokens": 500}}, "vendor_params.max_tokens: 500"),
        ("low", {"max_tokens": 2024}, None),
        ("high", {}, None),
        ("max", {"max_tokens": 1000}, None),
        ("off", {"max_tokens": 1000}, None),
        (None, {"max_tokens": 1000}, None),
    ],
)
def test_a_cohere_level_that_leaves_no_room_for_the_answer_warns(word, settings, warned):
    result = _result(**COHERE, **settings, reasoning=word)

    assert result.errors == []
    if warned is None:
        assert result.warnings == []
    else:
        (warning,) = result.warnings
        assert f"and {warned} leaves too few for the answer" in warning.message
        assert "or write a lower level" in warning.hint
