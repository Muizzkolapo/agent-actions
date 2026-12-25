"""An action whose api_key names the usual variable of another vendor is warned.

A key in default_agent_config reaches each action, so a Claude action beside OpenAI ones sent
the OpenAI key to Anthropic, and agac inspect said that the workflow was valid.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from agent_actions.cli.main import cli
from agent_actions.llm.config import runtime_profiles, vendor
from agent_actions.llm.config.endpoints import load_project_endpoints
from agent_actions.validation.preflight.resolution_service import (
    _SERVER_ENV_VARS,
    WorkflowResolutionService,
)

CLAUDE = {"model_vendor": "anthropic", "api_key": "OPENAI_API_KEY"}


@pytest.fixture(autouse=True)
def _set_keys(monkeypatch):
    monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)
    for name in _SERVER_ENV_VARS.values():
        monkeypatch.delenv(name, raising=False)
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GROQ_API_KEY", "TEAM_KEY"):
        monkeypatch.setenv(name, "set-for-this-test")


def _warnings(**actions: dict) -> list[tuple[str, str | None]]:
    result = WorkflowResolutionService(action_configs=actions).resolve_all()
    return [(w.message, w.hint) for w in result.warnings if w.referenced_field == "api_key"]


@pytest.mark.parametrize("api_key", ["OPENAI_API_KEY", "${OPENAI_API_KEY}"])
def test_the_warning_names_the_action_the_variable_and_both_vendors(api_key):
    assert _warnings(review={"model_vendor": "anthropic", "api_key": api_key}) == [
        (
            "Action 'review' sends the key in OPENAI_API_KEY to vendor 'anthropic', but "
            "OPENAI_API_KEY is the usual variable of vendor 'openai'.",
            "Name ANTHROPIC_API_KEY in api_key on each 'anthropic' action.",
        )
    ]


def test_actions_that_share_a_variable_and_a_vendor_give_one_warning():
    ((message, _),) = _warnings(score_1=CLAUDE, score_2=CLAUDE, score_3=CLAUDE)

    assert message.startswith(
        "3 actions (score_1, score_2, score_3) send the key in OPENAI_API_KEY"
    )


def test_a_long_list_of_actions_is_cut():
    ((message, _),) = _warnings(**{f"score_{n}": CLAUDE for n in range(1, 6)})

    assert message.startswith("5 actions (score_1, score_2, score_3, ...) send")


def test_each_vendor_gets_its_own_warning():
    warnings = _warnings(
        review=CLAUDE, translate={"model_vendor": "google", "api_key": "OPENAI_API_KEY"}
    )

    assert [hint.split()[1] for _, hint in warnings] == ["ANTHROPIC_API_KEY", "GEMINI_API_KEY"]


def test_a_vendor_with_no_usual_variable_is_named_in_the_fix(monkeypatch):
    profile = runtime_profiles.RUNTIME_PROFILES["llamafile"]
    monkeypatch.setitem(
        vendor.RUNTIME_PROFILES,
        "keyed-runtime",
        type(profile)(**{**vars(profile), "api_key_required": True}),
    )

    ((_, hint),) = _warnings(review={"model_vendor": "keyed-runtime", "api_key": "OPENAI_API_KEY"})

    assert (
        hint == "Name the variable of 'keyed-runtime' in api_key on each 'keyed-runtime' action."
    )


@pytest.mark.parametrize(
    "config",
    [
        {"model_vendor": "openai", "api_key": "OPENAI_API_KEY"},
        {"model_vendor": "OpenAI", "api_key": "${OPENAI_API_KEY}"},
        {"model_vendor": "google", "api_key": "GEMINI_API_KEY"},
        {"model_vendor": "anthropic"},
        {"model_vendor": "anthropic", "api_key": "TEAM_KEY"},
        {
            "model_vendor": "openai",
            "api_key": "GROQ_API_KEY",
            "base_url": "https://api.groq.com/openai/v1",
        },
        *(
            {"model_vendor": name, "api_key": "OPENAI_API_KEY"}
            for name in ("llamafile", "ollama_local", "tool", "hitl", "agac-provider", "lab")
        ),
    ],
    ids=lambda config: f"{config['model_vendor']}-{config.get('api_key')}",
)
def test_no_other_action_is_warned(config):
    load_project_endpoints(
        {"endpoints": {"lab": {"url": "http://gpu-box:8000/v1", "auth": "none"}}}
    )

    assert _warnings(review=config) == []


@pytest.mark.parametrize("name", filter(vendor.vendor_needs_api_key, vendor.vendor_names()))
def test_a_server_named_in_the_environment_may_take_any_key(monkeypatch, name):
    other = "GROQ_API_KEY" if name == "openai" else "OPENAI_API_KEY"
    assert _warnings(a={"model_vendor": name, "api_key": other})

    monkeypatch.setenv(_SERVER_ENV_VARS[name], "http://gateway.invalid/v1")

    assert _warnings(a={"model_vendor": name, "api_key": other}) == []


def _inspect(root: Path, monkeypatch, *options: str) -> str:
    (root / "agent_actions.yml").write_text(
        "version: '1.0'\nschema_path: schema\ndefault_agent_config:\n  api_key: OPENAI_API_KEY\n"
    )
    for name in ("templates", "rendered_workflows", "prompt_store", "schema"):
        (root / name).mkdir()
    (root / "agent_workflow/demo/agent_io/staging").mkdir(parents=True)
    config = root / "agent_workflow/demo/agent_config/demo.yml"
    config.parent.mkdir()
    config.write_text("""\
name: demo
description: demo
defaults:
  model_vendor: openai
  model_name: gpt-6-luna
actions:
  - name: extract
    intent: extract the facts
    prompt: Extract the facts.
    context_scope:
      observe: ["source.*"]
    schema:
      fields:
        - {id: facts, type: string}
  - name: score
    intent: score the facts
    model_vendor: anthropic
    model_name: claude-haiku-5-5
    prompt: Score the facts.
    versions: {param: rater, range: [1, 3]}
    dependencies: [extract]
    context_scope:
      observe: [extract.facts]
    schema:
      fields:
        - {id: score, type: number}
""")
    monkeypatch.chdir(root)

    result = CliRunner().invoke(cli, ["inspect", "-w", "demo", *options])

    assert result.exit_code == 0, result.output
    return " ".join(result.output.split())


def test_agac_inspect_warns_once_shows_the_right_variable_and_passes(tmp_path, monkeypatch):
    output = _inspect(tmp_path, monkeypatch)

    assert (
        "3 actions (score_1, score_2, score_3) send the key in OPENAI_API_KEY to vendor "
        "'anthropic', but OPENAI_API_KEY is the usual variable of vendor 'openai'."
    ) in output
    assert output.count("Hint: Name ANTHROPIC_API_KEY in api_key on each 'anthropic' action.") == 1
    assert "***" not in output


def test_a_sandbox_run_sends_no_key_and_is_not_warned(tmp_path, monkeypatch):
    assert "usual variable" not in _inspect(tmp_path, monkeypatch, "--sandbox")
