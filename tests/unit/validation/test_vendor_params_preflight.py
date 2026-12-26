"""Preflight refuses a `vendor_params` key the vendor's request does not take, or agac sets.

Before, an unknown key in an action had no effect and drew no warning. A value or a nested
name that the installed SDK's request type does not know passed, and every record failed.
"""

from __future__ import annotations

from typing import get_args

import anthropic
import pytest
import yaml
from anthropic.types import ThinkingConfigParam

from agent_actions.llm.config.endpoints import load_project_endpoints
from agent_actions.llm.realtime.services import invocation
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService


@pytest.fixture(autouse=True)
def _skip_key_presence_checks(monkeypatch):
    monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")


def _errors(vendor: str, vendor_params: dict) -> list:
    configs = {
        "write_quiz": {"model_vendor": vendor, "model_name": "m", "vendor_params": vendor_params}
    }
    result = WorkflowResolutionService(action_configs=configs).resolve_all()
    return [e for e in result.errors if e.location.config_field == "vendor_params"]


# One parameter each vendor's request takes that agac never sent before.
ACCEPTED = {
    "anthropic": {"thinking": {"type": "disabled"}, "tool_choice": {"type": "auto"}},
    "openai": {"reasoning_effort": "low", "seed": 7},
    "llamafile": {"seed": 7},
    "groq": {"reasoning_format": "parsed"},
    "gemini": {"thinking_config": {"thinking_budget": 0}, "safety_settings": []},
    "cohere": {"k": 5, "safety_mode": "OFF"},
    "ollama_local": {"think": True, "options": {"num_ctx": 8192}},
    "ollama_cloud": {"keep_alive": "5m"},
    "agac-provider": {"anything": 1},
}


@pytest.mark.parametrize("vendor", sorted(ACCEPTED))
def test_a_parameter_the_vendor_takes_passes(vendor):
    assert _errors(vendor, ACCEPTED[vendor]) == []


def test_an_unknown_key_is_refused_with_the_valid_keys():
    (error,) = _errors("anthropic", {"thinkng": {"type": "disabled"}})

    assert error.message.startswith(
        "Action 'write_quiz': vendor_params for 'anthropic': 'thinkng' is not a request "
        "parameter; valid keys: "
    )
    assert "thinking" in error.message
    assert "tool_choice" in error.message
    assert error.location.agent_name == "write_quiz"


@pytest.mark.parametrize("key", ["model", "messages", "tools", "system", "stream", "timeout"])
def test_a_key_agac_sets_is_refused(key):
    (error,) = _errors("anthropic", {key: "x"})

    assert error.message == (
        f"Action 'write_quiz': vendor_params for 'anthropic': '{key}' is set by agac and "
        "cannot be passed through."
    )


def test_a_reserved_key_is_not_offered_as_valid():
    (error,) = _errors("openai", {"nonesuch": 1})

    valid = error.message.split("valid keys: ", 1)[1]
    assert "model" not in valid.split(", ")
    assert "stream_options" not in valid.split(", ")


def test_gemini_keys_are_its_generation_config_fields():
    (error,) = _errors("gemini", {"reasoning_effort": "low"})

    assert "'reasoning_effort' is not a request parameter" in error.message
    assert "thinking_config" in error.message


def test_each_bad_key_is_named():
    errors = _errors("cohere", {"nope": 1, "model": "x", "k": 5})

    assert len(errors) == 2


@pytest.mark.parametrize("vendor", ["tool", "hitl"])
def test_an_action_that_sends_no_request_may_inherit_the_block(vendor):
    assert _errors(vendor, {"thinking": {"type": "disabled"}}) == []


def _batch_errors(vendor: str, vendor_params: dict, **config) -> list:
    configs = {
        "write_quiz": {
            "model_vendor": vendor,
            "model_name": "m",
            "run_mode": "batch",
            "vendor_params": vendor_params,
            **config,
        }
    }
    result = WorkflowResolutionService(action_configs=configs).resolve_all()
    return [e for e in result.errors if e.location.config_field == "vendor_params"]


@pytest.mark.parametrize("vendor", ["openai", "anthropic", "groq"])
@pytest.mark.parametrize("key", ["extra_headers", "extra_query"])
def test_a_batch_action_refuses_what_a_batch_line_cannot_carry(vendor, key):
    """A batch line is the request's JSON body: the header or query would be dropped."""
    (error,) = _batch_errors(vendor, {key: {"x-tenant": "a"}})

    assert error.message == (
        f"Action 'write_quiz': vendor_params '{key}' cannot be sent in run_mode: batch."
    )
    assert "run_mode: online" in error.hint


@pytest.mark.parametrize("key", ["extra_headers", "extra_query"])
def test_an_online_action_still_sends_them(key):
    assert _errors("openai", {key: {"x-tenant": "a"}}) == []


def test_a_batch_action_keeps_extra_body():
    assert _batch_errors("openai", {"extra_body": {"service_tier": "flex"}}) == []


def _anthropic_errors(vendor_params: dict, **settings) -> list[str]:
    config = {"model_vendor": "anthropic", "model_name": "m", "vendor_params": vendor_params}
    config.update({"temperature": None, "top_p": None, "max_tokens": None, **settings})
    result = WorkflowResolutionService(action_configs={"write_quiz": config}).resolve_all()
    return [e.message for e in result.errors if e.location.config_field == "vendor_params"]


THINKING = {"thinking": {"type": "enabled", "budget_tokens": 2048}}


class TestAnthropicThinkingConflicts:
    """With thinking on, the API takes temperature 1, top_p >= 0.95, no top_k, no forced tool."""

    def test_thinking_with_the_defaults_passes(self):
        assert _anthropic_errors(THINKING) == []

    def test_a_temperature_other_than_1_is_refused(self):
        (message,) = _anthropic_errors(THINKING, temperature=0.2)

        assert message == (
            "Action 'write_quiz': vendor_params for 'anthropic': with thinking on, "
            "temperature must be 1 or unset, not 0.2."
        )

    def test_temperature_1_passes(self):
        assert _anthropic_errors(THINKING, temperature=1.0) == []

    def test_a_temperature_in_extra_body_is_read_too(self):
        (message,) = _anthropic_errors({**THINKING, "extra_body": {"temperature": 0}})

        assert "temperature must be 1 or unset, not 0" in message

    def test_a_low_top_p_is_refused_and_095_passes(self):
        (message,) = _anthropic_errors(THINKING, top_p=0.9)

        assert "top_p must be 0.95 or more, or unset, not 0.9" in message
        assert _anthropic_errors(THINKING, top_p=0.95) == []

    def test_top_k_is_refused(self):
        (message,) = _anthropic_errors({**THINKING, "extra_body": {"top_k": 40}})

        assert "top_k must be unset, not 40" in message

    def test_the_actions_own_top_k_is_refused_and_a_null_passes(self):
        (message,) = _anthropic_errors(THINKING, top_k=40)

        assert message == (
            "Action 'write_quiz': vendor_params for 'anthropic': with thinking on, "
            "top_k must be unset, not 40."
        )
        assert _anthropic_errors(THINKING, top_k=None) == []

    def test_a_forced_tool_is_refused(self):
        (message,) = _anthropic_errors({**THINKING, "tool_choice": {"type": "tool", "name": "q"}})

        assert "tool_choice cannot force a tool (type 'tool')" in message

    def test_a_budget_at_the_default_max_tokens_is_refused(self):
        (message,) = _anthropic_errors({"thinking": {"type": "enabled", "budget_tokens": 4096}})

        assert message.endswith(
            "thinking.budget_tokens (4096) must be below max_tokens (4096, the default)."
        )

    def test_a_budget_below_the_actions_max_tokens_passes(self):
        thinking = {"thinking": {"type": "enabled", "budget_tokens": 8000}}

        assert _anthropic_errors(thinking, max_tokens=16000) == []
        assert _anthropic_errors(thinking, max_tokens=8000) != []

    def test_the_interleaved_thinking_beta_lets_the_budget_run_past(self):
        params = {
            "thinking": {"type": "enabled", "budget_tokens": 8000},
            "extra_headers": {"anthropic-beta": "interleaved-thinking-2025-05-14"},
        }

        assert _anthropic_errors(params) == []

    def test_disabled_thinking_checks_nothing(self):
        params = {"thinking": {"type": "disabled"}, "extra_body": {"top_k": 40}}

        assert _anthropic_errors(params, temperature=0.2) == []

    def test_adaptive_thinking_checks_sampling_but_has_no_budget(self):
        (message,) = _anthropic_errors({"thinking": {"type": "adaptive"}}, temperature=0.5)

        assert "temperature must be 1 or unset" in message


def _warnings(vendor: str, vendor_params: dict, **config) -> list[str]:
    action = {"model_vendor": vendor, "model_name": "m", "vendor_params": vendor_params, **config}
    result = WorkflowResolutionService(action_configs={"write_quiz": action}).resolve_all()
    assert [e for e in result.errors if e.location.config_field == "vendor_params"] == []
    return [w.message for w in result.warnings if w.location.config_field == "vendor_params"]


# SDK 0.75 of Anthropic has no output_config, and knows no adaptive thinking.
_KNOWS_OUTPUT_CONFIG = (
    "output_config" in invocation._resolve_client("anthropic").VENDOR_PARAMS.accepted
)
_KNOWS_ADAPTIVE = len(get_args(ThinkingConfigParam)) > 2


class TestValuesAndNestedNames:
    """A value or a nested name the installed SDK's type does not know draws a warning."""

    def test_a_misspelt_value_is_named_with_the_valid_values(self):
        (message,) = _warnings("openai", {"reasoning_effort": "hihg"})

        assert message.startswith(
            "Action 'write_quiz': vendor_params for 'openai': reasoning_effort: 'hihg' is not a "
            "value the installed SDK knows; valid values: "
        )
        assert "low, medium, high" in message

    def test_a_misspelt_nested_name_is_named_with_the_valid_names(self):
        (message,) = _warnings("gemini", {"thinking_config": {"thinkng_level": "LOW"}})

        assert message.startswith(
            "Action 'write_quiz': vendor_params for 'gemini': 'thinkng_level' is not a name in "
            "thinking_config; valid names: "
        )
        assert "thinking_level" in message.split("valid names: ")[1]

    @pytest.mark.skipif(not _KNOWS_OUTPUT_CONFIG, reason="preflight refuses the key on this SDK")
    def test_a_nested_name_of_a_typed_dict_is_checked_too(self):
        (message,) = _warnings("anthropic", {"output_config": {"efort": "low"}})

        assert "'efort' is not a name in output_config; valid names: effort" in message

    @pytest.mark.parametrize("vendor", ["openai", "groq"])
    def test_a_misspelt_service_tier_is_named(self, vendor):
        (message,) = _warnings(vendor, {"service_tier": "flx"})

        assert "service_tier: 'flx'" in message
        assert "flex" in message.split("valid values: ")[1]

    def test_an_unknown_gemini_level_the_sdk_only_warns_about_is_named(self, recwarn):
        (message,) = _warnings("gemini", {"thinking_config": {"thinking_level": "LOWW"}})

        assert "thinking_config.thinking_level: 'LOWW'" in message
        assert "HIGH" in message.split("valid values: ")[1]
        assert [w for w in recwarn if "LOWW" in str(w.message)] == []

    def test_a_gemini_threshold_that_yaml_reads_as_false_is_named(self):
        settings = yaml.safe_load("[{category: HARM_CATEGORY_HARASSMENT, threshold: OFF}]")
        (message,) = _warnings("gemini", {"safety_settings": settings})

        assert "safety_settings[0].threshold: False" in message
        assert "OFF" in message.split("valid values: ")[1]

    @pytest.mark.parametrize("params", [{"seed": "abc"}, {"logit_bias": {50256: "much"}}])
    def test_a_value_of_the_wrong_kind_says_what_it_must_be(self, params):
        (message,) = _warnings("openai", params)

        assert "Input should be a valid integer" in message

    def test_an_ollama_option_of_the_wrong_kind_is_named(self):
        (message,) = _warnings("ollama_local", {"options": {"num_ctx": "big", "min_p": 0.05}})

        assert "options.num_ctx: 'big'" in message

    def test_a_name_the_request_needs_is_named(self):
        (message,) = _warnings("anthropic", {"thinking": {"type": "enabled"}})

        assert message.endswith("thinking needs 'budget_tokens'.")

    def test_a_number_as_a_key_is_the_name_json_gives_it(self):
        assert _warnings("openai", {"logit_bias": {50256: -100}}) == []

    def test_the_branch_of_the_values_type_is_followed(self):
        schema = {"type": "json_schema", "json_schema": {"name": "quiz", "schema": {}}}
        named = {"type": "function", "function": {"name": "quiz"}}
        assert _warnings("openai", {"response_format": schema, "tool_choice": named}) == []
        assert _warnings("groq", {"response_format": schema, "tool_choice": named}) == []

        schema["json_schema"]["strct"] = True
        (message,) = _warnings("openai", {"response_format": schema})

        assert "'strct' is not a name in response_format.json_schema" in message

    def test_a_type_no_branch_has_is_named_with_each_branchs_type(self):
        (message,) = _warnings("anthropic", {"thinking": {"type": "on", "budget_tokens": 2048}})

        assert "thinking.type: 'on' is not a value" in message
        assert "enabled, disabled" in message

    def test_an_item_of_a_list_is_checked(self):
        settings = [{"category": "HARM_CATEGORY_HARASSMENT", "treshold": "OFF"}]
        (message,) = _warnings("gemini", {"safety_settings": settings})

        assert "'treshold' is not a name in safety_settings[0]" in message

    def test_geminis_camel_case_names_pass(self):
        assert _warnings("gemini", {"thinking_config": {"thinkingBudget": 0}}) == []

    def test_the_hint_says_that_an_older_sdk_may_not_know_a_new_value(self):
        action = {"model_vendor": "openai", "vendor_params": {"reasoning_effort": "hihg"}}
        result = WorkflowResolutionService(action_configs={"write_quiz": action}).resolve_all()

        (warning,) = [w for w in result.warnings if w.location.config_field == "vendor_params"]
        assert "older SDK" in warning.hint

    @pytest.mark.parametrize("vendor", sorted(ACCEPTED))
    def test_a_parameter_the_vendor_takes_draws_no_warning(self, vendor):
        assert _warnings(vendor, ACCEPTED[vendor]) == []

    @pytest.mark.parametrize(
        ("vendor", "params"),
        [
            (
                "anthropic",
                {
                    "thinking": {"type": "enabled", "budget_tokens": 2048},
                    "service_tier": "auto",
                },
            ),
            ("openai", {"reasoning_effort": "low", "seed": 7}),
            ("groq", {"reasoning_effort": "default", "reasoning_format": "parsed"}),
            ("groq", {"reasoning_effort": "low", "seed": 7}),
            ("gemini", {"thinking_config": {"thinking_budget": 0}, "top_k": 40}),
            ("gemini", {"thinking_config": {"thinking_level": "LOW"}, "seed": 7}),
            ("cohere", {"k": 40, "seed": 7, "safety_mode": "CONTEXTUAL"}),
            (
                "ollama_cloud",
                {
                    "think": False,
                    "keep_alive": "10m",
                    "options": {"num_ctx": 8192, "repeat_penalty": 1.1},
                },
            ),
        ],
    )
    def test_an_example_of_the_configuration_page_draws_no_warning(self, vendor, params):
        assert _warnings(vendor, params) == []

    def test_adaptive_thinking_warns_only_on_an_sdk_that_does_not_know_it(self):
        messages = _warnings("anthropic", {"thinking": {"type": "adaptive"}})

        assert len(messages) == (0 if _KNOWS_ADAPTIVE else 1), anthropic.__version__

    @pytest.mark.parametrize(
        ("vendor", "config"),
        [
            ("llamafile", {}),
            ("openai", {"base_url": "http://localhost:8000/v1"}),
            ("agac-provider", {}),
        ],
    )
    def test_a_server_that_is_not_the_vendors_is_not_checked(self, vendor, config):
        assert _warnings(vendor, {"reasoning_effort": "hihg"}, **config) == []

    def test_a_declared_endpoint_is_not_checked(self):
        load_project_endpoints({"endpoints": {"local": {"url": "http://h/v1", "auth": "none"}}})
        try:
            assert _warnings("local", {"reasoning_effort": "hihg"}) == []
        finally:
            load_project_endpoints({})

    def test_an_action_without_the_block_loads_no_sdk(self, monkeypatch):
        monkeypatch.setattr(invocation, "_resolve_client", lambda vendor: pytest.fail(vendor))

        assert _warnings("openai", {}) == []

    def test_what_the_sdk_adds_to_a_request_is_not_checked(self):
        params = {"extra_body": {"reasoning_effort": "hihg"}, "extra_headers": {"x-tenant": "a"}}

        assert _warnings("openai", params) == []
