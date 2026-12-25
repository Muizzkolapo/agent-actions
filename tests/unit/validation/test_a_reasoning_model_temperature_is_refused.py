"""A temperature other than 1 on an OpenAI reasoning model is refused at preflight.

OpenAI refuses it on every record of an o-series or gpt-5 model. The batch client
dropped it for three exact model names and sent it for every other one, so the same
action ran with another temperature than it asked for, or failed every record.
gpt-5.1 and later 5.x reason only when a reasoning_effort other than none is set.
gpt-6-luna, gpt-6-sol and gpt-6.1-terra reason unless it is none. Each GPT-6 Astra,
gpt-6.1-sol and gpt-6.2-sol take no none, so they always reason.
"""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from click.testing import CliRunner

from agent_actions.cli.main import cli
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService


@pytest.fixture(autouse=True)
def _skip_key_presence_checks(monkeypatch):
    monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")


def _check(**config: Any):
    action = {"model_vendor": "openai", "model_name": "o3-mini", **config}
    return WorkflowResolutionService(action_configs={"classify": action}).resolve_all()


def _temperature_errors(**config: Any) -> list:
    result = _check(**{"temperature": 0.2, **config})
    return [e for e in result.errors if "temperature" in e.location.config_field]


def _warnings(**config: Any) -> list[tuple[str, str | None]]:
    result = _check(**config)
    assert result.errors == []
    return [(w.message, w.hint) for w in result.warnings]


@pytest.mark.parametrize(
    "model",
    [
        "o1",
        "o3-mini",
        "o4-mini-2025-04-16",
        "gpt-5",
        "gpt-5-nano",
        "gpt-5-2025-08-07",
        "gpt-5.2-pro",
        "gpt-6.2-sol",
        "gpt-6.2-astra",
    ],
)
def test_a_reasoning_model_refuses_a_temperature_other_than_1(model):
    errors = _temperature_errors(model_name=model)

    assert [e.message for e in errors] == [
        f"Action 'classify': model '{model}' is a reasoning model "
        "and takes only the default temperature (1), not 0.2."
    ]
    assert errors[0].hint == (
        "Set temperature: 1 on this action, or use a model that does not reason."
    )


@pytest.mark.parametrize("effort", [None, "none", "low"])
@pytest.mark.parametrize(
    "model",
    [
        "gpt-5.2-pro-2025-12-11",
        "gpt-6-astra",
        "gpt-6.2-astra-2026-10-01",
        "gpt-6.3-astra-law",
        "gpt-6.1-sol",
        "gpt-6.2-sol-healthcare",
        "ft:gpt-6.2-sol:acme::a1b2",
        "ft:gpt-5-mini-2025-08-07:acme:support-chat:a1b2",
    ],
)
def test_a_model_without_effort_none_always_reasons(model, effort):
    assert _temperature_errors(model_name=model, vendor_params={"reasoning_effort": effort})


@pytest.mark.parametrize(
    "model",
    [
        "gpt-6-luna",
        "gpt-6-sol",
        "gpt-6.1-terra",
        "gpt-6-luna-2026-10-01",
        "gpt-6-luna-healthcare",
        "ft:gpt-6-luna:acme::a1b2",
    ],
)
def test_a_gpt_6_model_that_takes_effort_none_reasons_until_it_is_set(model):
    (error,) = _temperature_errors(model_name=model)

    assert error.hint == (
        "Set temperature: 1 on this action, set vendor_params.reasoning_effort: none, "
        "or use a model that does not reason."
    )
    assert _temperature_errors(model_name=model, vendor_params={"reasoning_effort": "low"})
    for off in ({"reasoning_effort": "none"}, {"extra_body": {"reasoning_effort": "none"}}):
        assert _temperature_errors(model_name=model, vendor_params=off) == []


@pytest.mark.parametrize("model", ["gpt-5.1", "gpt-5.4", "ft:gpt-5.4:acme:support-chat:a1b2"])
def test_a_later_gpt_5_model_is_refused_once_it_is_told_to_reason(model):
    assert _temperature_errors(model_name=model, vendor_params={"reasoning_effort": "low"})
    (error,) = _temperature_errors(
        model_name=model, vendor_params={"extra_body": {"reasoning_effort": "low"}}
    )
    assert "set vendor_params.extra_body.reasoning_effort: none" in error.hint


@pytest.mark.parametrize(
    "config",
    [
        {"temperature": 1},
        {"temperature": None},
        {"model_name": "gpt-6-luna", "temperature": 1},
        {"model_name": "gpt-6-luna", "temperature": 1.0, "vendor_params": {"extra_body": None}},
        {"model_name": "gpt-6-luna", "temperature": None, "vendor_params": None},
        {"model_name": "gpt-4o-mini"},
        {"model_name": "gpt-5-chat-latest"},
        {"model_name": "gpt-5.1"},
        {"model_name": "gpt-5.1", "vendor_params": {"reasoning_effort": "none"}},
        {"model_name": "gpt-5.3-chat-latest", "vendor_params": {"reasoning_effort": "low"}},
        {"base_url": "http://localhost:8080/v1"},
        {"model_name": "gpt-6-luna", "base_url": "http://localhost:8080/v1"},
        {"model_vendor": "groq"},
    ],
)
def test_anything_else_passes(config):
    assert _temperature_errors(**config) == []


@pytest.mark.parametrize("effort", [None, "low"])
@pytest.mark.parametrize("model", ["gpt-6-cyber", "gpt-6-rosalind", "gpt-6.3-sol", "gpt-7"])
def test_a_model_with_no_documented_rule_passes(model, effort):
    assert _temperature_errors(model_name=model, vendor_params={"reasoning_effort": effort}) == []


@pytest.mark.parametrize(
    ("vendor_params", "place"),
    [
        ({"temperature": 0.3}, "vendor_params"),
        ({"extra_body": {"temperature": 0.3}}, "vendor_params.extra_body"),
    ],
)
def test_a_temperature_in_vendor_params_is_refused_and_its_place_is_named(vendor_params, place):
    (error,) = _temperature_errors(temperature=1, vendor_params=vendor_params)

    assert error.message == (
        "Action 'classify': model 'o3-mini' is a reasoning model and takes only the default "
        f"temperature (1), not 0.3 from {place}."
    )
    assert error.location.config_field == f"{place}.temperature"
    assert error.hint == (f"Remove temperature from {place}, or use a model that does not reason.")


@pytest.mark.parametrize(
    ("run_mode", "vendor_params", "sent"),
    [
        ("online", {"temperature": 1}, 1),
        ("online", {"temperature": None}, None),
        ("online", {"temperature": 0.3, "extra_body": {"temperature": 1}}, 1),
        ("online", {"temperature": 1, "extra_body": {"temperature": 0.3}}, 0.3),
        ("batch", {"temperature": 1, "extra_body": {"temperature": 0.3}}, 1),
        ("batch", {"temperature": 0.3, "extra_body": {"temperature": 1}}, 0.3),
    ],
)
def test_the_value_the_request_sends_is_the_one_checked(run_mode, vendor_params, sent):
    errors = _temperature_errors(run_mode=run_mode, vendor_params=vendor_params)

    assert bool(errors) is (sent == 0.3)


def test_a_top_p_that_a_reasoning_model_refuses_is_warned():
    assert _warnings(model_name="gpt-6-luna", top_p=0.9) == [
        (
            "Action 'classify': model 'gpt-6-luna' is a reasoning model and takes only the "
            "default top_p (1): OpenAI refuses top_p: 0.9 on every record.",
            "Write top_p: null on this action.",
        )
    ]


def test_a_stop_on_a_model_that_takes_none_is_warned():
    assert _warnings(
        model_name="gpt-6-luna",
        vendor_params={"reasoning_effort": "none", "extra_body": {"stop": ["END"]}},
    ) == [
        (
            "Action 'classify': model 'gpt-6-luna' takes no stop: OpenAI refuses "
            "vendor_params.extra_body.stop: ['END'] on every record.",
            "Remove stop from vendor_params.extra_body.",
        )
    ]


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"top_p": 1, "stop": None},
        {"top_p": 0.9, "vendor_params": {"reasoning_effort": "none"}},
        {"model_name": "gpt-6.2-sol", "stop": "END"},
        {"model_name": "gpt-4o-mini", "top_p": 0.9, "stop": "END"},
        {"base_url": "http://localhost:8080/v1", "top_p": 0.9, "stop": "END"},
    ],
)
def test_a_setting_the_model_takes_is_not_warned(config):
    assert _warnings(**{"model_name": "gpt-6-luna", **config}) == []


def _inspect_a_new_project(tmp_path, monkeypatch, **action: Any):
    """`agac inspect` on what `agac init` writes, and one action that names no model."""
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    created = runner.invoke(cli, ["init", "demo"])
    assert created.exit_code == 0, created.output

    project = tmp_path / "demo"
    config = project / "agent_workflow/triage/agent_config/triage.yml"
    config.parent.mkdir(parents=True)
    (project / "agent_workflow/triage/agent_io/staging").mkdir(parents=True)
    classify = {
        "name": "classify",
        "intent": "classify the source",
        "kind": "llm",
        "model_vendor": "openai",
        "context_scope": {"observe": ["source.*"]},
        "schema": {"fields": [{"id": "label", "type": "string"}]},
        **action,
    }
    config.write_text(
        yaml.safe_dump({"name": "triage", "description": "triage", "actions": [classify]})
    )
    monkeypatch.chdir(project)
    result = runner.invoke(cli, ["inspect", "-w", "triage"])
    return result.exit_code, " ".join(result.output.split())


@pytest.mark.parametrize(
    "action", [{}, {"temperature": 1}, {"temperature": None}], ids=["unset", "one", "null"]
)
def test_a_new_project_passes(tmp_path, monkeypatch, action):
    exit_code, output = _inspect_a_new_project(tmp_path, monkeypatch, **action)

    assert exit_code == 0, output
    assert "reasoning model" not in output


def test_a_new_project_with_a_custom_temperature_is_refused(tmp_path, monkeypatch):
    exit_code, output = _inspect_a_new_project(tmp_path, monkeypatch, temperature=0.3)

    assert exit_code != 0
    assert "model 'gpt-6-luna' is a reasoning model" in output


def test_a_new_project_with_top_p_and_stop_is_warned_and_passes(tmp_path, monkeypatch):
    exit_code, output = _inspect_a_new_project(tmp_path, monkeypatch, top_p=0.9, stop="END")

    assert exit_code == 0, output
    assert output.count("OpenAI refuses top_p: 0.9 on every record.") == 1
    assert output.count("OpenAI refuses stop: END on every record.") == 1
