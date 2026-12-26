"""Preflight names each shared setting that the vendor, or the model, of an action ignores.

The config takes every shared setting on every vendor. One that the vendor does not take did
nothing, and no message said so.
"""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from agent_actions.cli.main import cli
from agent_actions.llm.config.endpoints import load_project_endpoints
from agent_actions.llm.config.vendor import gemini_is_3_6_or_later
from agent_actions.llm.providers import capabilities
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService

ENDPOINT = "lab"
OWN_SERVER = "openai at a base_url"
SETTINGS: dict[str, Any] = {
    "temperature": 0.4,
    "max_tokens": 64,
    "top_p": 0.9,
    "top_k": 40,
    "stop": "END",
    "frequency_penalty": 0.5,
    "presence_penalty": 0.25,
    "seed": 7,
    "enable_prompt_caching": True,
}
PENALTIES = {"frequency_penalty", "presence_penalty"}


@pytest.fixture(autouse=True)
def _skip_key_presence_checks(monkeypatch):
    monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")


def _warnings(vendor: str, model_name: str = "m", **settings: Any) -> list[tuple[str, str]]:
    action: dict[str, Any] = {
        "model_vendor": vendor,
        "model_name": model_name,
        "schema_name": "label",
        **settings,
    }
    if vendor == OWN_SERVER:
        action |= {"model_vendor": "openai", "base_url": "http://gateway.invalid/v1"}
    if vendor == ENDPOINT:
        url = "http://lab.invalid/v1"
        load_project_endpoints({"endpoints": {ENDPOINT: {"url": url, "auth": "none"}}})
    result = WorkflowResolutionService(action_configs={"classify": action}).resolve_all()
    assert not result.errors
    return [(w.message, w.hint or "") for w in result.warnings]


def _table(vendor: str) -> dict[str, Any]:
    if vendor == ENDPOINT:
        return capabilities.ENDPOINT
    if vendor == OWN_SERVER:
        return capabilities.OPENAI_COMPATIBLE
    return capabilities.SDK_VENDORS[vendor][0]


@pytest.mark.parametrize("vendor", [*capabilities.SDK_VENDORS, ENDPOINT, OWN_SERVER])
@pytest.mark.parametrize("key", [*capabilities.SHARED_KEYS, *capabilities.CLAUDE_ONLY_KEYS])
def test_each_key_a_vendor_does_not_take_is_named(vendor, key):
    table = _table(vendor)
    if key in capabilities.CLAUDE_ONLY_KEYS:
        taken = vendor == "anthropic"
    else:
        taken = key in table["request_keys"] and key not in table.get("ignored_keys", ())

    named = "openai" if vendor == OWN_SERVER else vendor
    assert _warnings(vendor, **{key: SETTINGS[key]}) == (
        []
        if taken
        else [
            (
                f"Action 'classify': vendor '{named}' takes no {key}, so it has no effect.",
                f"Write {key}: null on this action.",
            )
        ]
    )


@pytest.mark.parametrize(
    ("vendor", "not_taken"),
    [
        ("openai", {"top_k", "enable_prompt_caching"}),
        ("anthropic", PENALTIES | {"seed"}),
        ("gemini", PENALTIES | {"enable_prompt_caching"}),
        ("groq", PENALTIES | {"top_k", "enable_prompt_caching"}),
        ("cohere", {"enable_prompt_caching", "presence_penalty"}),  # not beside the other one
        ("ollama_local", {"enable_prompt_caching"}),
        ("ollama_cloud", {"enable_prompt_caching"}),
        ("llamafile", {"enable_prompt_caching"}),
        (ENDPOINT, {"enable_prompt_caching"}),
        (OWN_SERVER, {"enable_prompt_caching"}),
    ],
)
def test_the_keys_of_each_vendor(vendor, not_taken):
    hints = {hint for _, hint in _warnings(vendor, **SETTINGS)}

    assert hints == {f"Write {key}: null on this action." for key in not_taken}


@pytest.mark.parametrize("key", ["frequency_penalty", "seed"])
def test_a_0_is_a_value_that_the_user_set(key):
    assert len(_warnings("anthropic", **{key: 0})) == 1


@pytest.mark.parametrize("key", ["temperature", "top_p", "top_k"])
def test_a_newer_gemini_model_ignores_the_sampling_settings(key):
    assert _warnings("gemini", "gemini-3.8-flash", **{key: 0}) == [
        (
            f"Action 'classify': model 'gemini-3.8-flash' takes no {key}: Gemini 3.6 and later "
            "ignore it.",
            f"Write {key}: null on this action.",
        )
    ]
    assert _warnings("gemini", "gemini-3.5-flash", **{key: 0}) == []


def test_a_newer_gemini_model_ignores_them_in_vendor_params_too():
    params = {"vendor_params": {"temperature": 0.2, "seed": 7}}

    assert _warnings("gemini", "gemini-3.8-flash", temperature=0.4, **params) == [
        (
            "Action 'classify': model 'gemini-3.8-flash' takes no temperature: Gemini 3.6 and "
            "later ignore it.",
            "Remove temperature from vendor_params.",
        )
    ]
    assert _warnings("gemini", "gemini-3.5-flash", **params) == []


def test_a_newer_claude_model_warns_once_of_a_top_k():
    ((message, _),) = _warnings("anthropic", "claude-opus-5-5", top_k=40)

    assert "Claude 4.7 and later refuse top_k: 40 on every record." in message
    assert _warnings("anthropic", "claude-haiku-4-5", top_k=40) == []


def test_a_top_k_above_500_is_not_sent_to_cohere():
    assert _warnings("cohere", top_k=500) == []
    assert _warnings("cohere", top_k=501) == [
        (
            "Action 'classify': vendor 'cohere' takes a top_k from 1 to 500, so agac does not "
            "send top_k: 501.",
            "Write a top_k from 1 to 500 on this action, or top_k: null.",
        )
    ]


@pytest.mark.parametrize(
    ("model", "newer"),
    [
        ("gemini-3.6-flash", True),
        ("gemini-3.8-flash-preview-11-2026", True),
        ("models/gemini-3.8-flash", True),
        ("gemini-3.10-pro", True),
        ("gemini-4-pro", True),
        ("Gemini-3.6-Pro", True),
        ("gemini-3.5-flash", False),
        ("gemini-3-pro-preview", False),
        ("gemini-2.5-flash-lite", False),
        ("gemini-flash-latest", False),
        ("gemini-exp-1206", False),
        ("gpt-6-luna", False),
    ],
)
def test_the_version_is_read_from_the_model_name(model, newer):
    assert gemini_is_3_6_or_later(model) is newer


def test_an_unset_setting_and_caching_turned_off_give_no_warning():
    unset = {**dict.fromkeys(SETTINGS), "enable_prompt_caching": False}

    for vendor in ("groq", "gemini", "anthropic"):
        assert _warnings(vendor, "gemini-3.8-flash", **unset) == []


@pytest.mark.parametrize("vendor", ["agac-provider", "tool", "hitl"])
def test_an_action_that_sends_no_request_gives_no_warning(vendor):
    assert _warnings(vendor, "gemini-3.8-flash", **SETTINGS) == []


def _inspect(root: Path, monkeypatch, action: str = "") -> str:
    (root / "agent_actions.yml").write_text(
        "version: '1.0'\nschema_path: schema\n"
        "default_agent_config: {presence_penalty: 0.5, enable_prompt_caching: true}\n"
    )
    for name in ("templates", "rendered_workflows", "prompt_store", "schema"):
        (root / name).mkdir()
    (root / "agent_workflow/demo/agent_io/staging").mkdir(parents=True)
    config = root / "agent_workflow/demo/agent_config/demo.yml"
    config.parent.mkdir()
    config.write_text(
        textwrap.dedent(f"""\
        name: demo
        description: demo
        defaults:
          model_vendor: gemini
          model_name: gemini-3.8-flash
          api_key: GEMINI_API_KEY
          temperature: 0.3
        actions:
          - name: classify
            intent: classify the source
            prompt: Classify the source.
            versions: {{param: rater, range: [1, 2]}}
            {action}
            context_scope:
              observe: ["source.*"]
            schema:
              fields:
                - id: label
                  type: string
        """)
    )
    monkeypatch.chdir(root)

    result = CliRunner().invoke(cli, ["inspect", "-w", "demo"])

    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


def test_agac_inspect_warns_once_of_an_inherited_value_and_passes(tmp_path, monkeypatch):
    output = _inspect(tmp_path, monkeypatch)

    for named in (
        "vendor 'gemini' takes no presence_penalty, so it has no effect.",
        "vendor 'gemini' takes no enable_prompt_caching, so it has no effect.",
        "model 'gemini-3.8-flash' takes no temperature: Gemini 3.6 and later ignore it.",
    ):
        assert output.count(f"Action 'classify': {named}") == 1


def test_a_null_on_the_action_drops_an_inherited_value(tmp_path, monkeypatch):
    nulls = "\n            ".join(
        f"{key}: null" for key in ("temperature", "presence_penalty", "enable_prompt_caching")
    )

    assert "takes no" not in _inspect(tmp_path, monkeypatch, nulls)
