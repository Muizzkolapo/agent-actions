"""Preflight names a sampling setting or a thinking budget that Claude 4.7 and later refuse.

The API refuses both on every record, on each API version, and preflight said nothing.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from agent_actions.cli.main import cli
from agent_actions.llm.config.vendor import claude_is_4_7_or_later
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService

BUDGET = {"type": "enabled", "budget_tokens": 2048}


@pytest.fixture(autouse=True)
def _skip_key_presence_checks(monkeypatch):
    monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")


def _warnings(**config: Any) -> list[tuple[str, str | None]]:
    action = {"model_vendor": "anthropic", "model_name": "claude-opus-5-5", **config}
    result = WorkflowResolutionService(action_configs={"classify": action}).resolve_all()
    return [(w.message, w.hint) for w in result.warnings if "Claude" in w.message]


PLACES = [
    pytest.param(lambda setting: setting, "", id="action"),
    pytest.param(lambda setting: {"vendor_params": setting}, "vendor_params", id="vendor_params"),
    pytest.param(
        lambda setting: {"vendor_params": {"extra_body": setting}},
        "vendor_params.extra_body",
        id="extra_body",
    ),
]


@pytest.mark.parametrize(("key", "value"), [("temperature", 0.3), ("top_p", 0.9), ("top_k", 40)])
@pytest.mark.parametrize(("placed", "place"), PLACES)
def test_a_sampling_setting_is_named_with_its_place_and_its_fix(key, value, placed, place):
    written = f"{place}.{key}" if place else key

    assert _warnings(**placed({key: value})) == [
        (
            f"Action 'classify': model 'claude-opus-5-5' takes only the default {key}: Claude "
            f"4.7 and later refuse {written}: {value} on every record.",
            f"Remove {key} from {place}." if place else f"Write {key}: null on this action.",
        )
    ]


@pytest.mark.parametrize(("placed", "place"), PLACES[1:])
def test_a_thinking_budget_is_named_with_its_place_and_its_fix(placed, place):
    assert _warnings(**placed({"thinking": BUDGET})) == [
        (
            "Action 'classify': model 'claude-opus-5-5' takes no thinking budget: Claude 4.7 "
            f"and later refuse {place}.thinking with type: enabled on every record.",
            f"Write thinking: {{type: adaptive}} in {place}.",
        )
    ]


def test_the_value_the_request_sends_is_the_one_checked():
    assert _warnings(temperature=0.3, vendor_params={"extra_body": {"temperature": 1}}) == []
    ((message, _),) = _warnings(temperature=1, vendor_params={"extra_body": {"temperature": 0.3}})
    assert "vendor_params.extra_body.temperature: 0.3" in message


def test_claude_haiku_5_5_takes_no_top_p_of_1():
    ((message, _),) = _warnings(model_name="claude-haiku-5-5", top_p=1)
    assert "refuse top_p: 1 on every record" in message
    assert _warnings(model_name="claude-haiku-5-5", top_p=0.99) == []


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"temperature": None, "top_p": None, "vendor_params": None},
        {"temperature": 1},
        {"temperature": 1.0, "top_p": 1.0},
        {"top_p": 0.99},
        {"vendor_params": {"thinking": {"type": "adaptive"}}},
        {"vendor_params": {"thinking": {"type": "disabled"}, "extra_body": None}},
        {"model_vendor": "openai", "model_name": "gpt-4o-mini", "temperature": 0.3},
        {"model_vendor": "agac-provider", "temperature": 0.3},
    ],
)
def test_a_default_an_unset_value_and_another_vendor_pass(config):
    assert _warnings(**config) == []


@pytest.mark.parametrize(
    "model",
    ["claude-haiku-4-5", "claude-sonnet-4-20250514", "claude-3-7-sonnet-20250219"],
)
def test_an_older_claude_model_passes(model):
    assert _warnings(model_name=model, temperature=0.3) == []
    assert _warnings(model_name=model, max_tokens=8192, vendor_params={"thinking": BUDGET}) == []


@pytest.mark.parametrize(
    ("model", "newer"),
    [
        ("claude-opus-4-7", True),
        ("claude-opus-4-8-20260601", True),
        ("claude-opus-4-10", True),
        ("claude-sonnet-5", True),
        ("claude-sonnet-5-20260601", True),
        ("claude-haiku-5-5", True),
        ("claude-fable-5-2", True),
        ("claude-opus-4-6", False),
        ("claude-opus-4-1-20250805", False),
        ("claude-opus-4-20250514", False),
        ("claude-3-5-haiku-latest", False),
        ("claude-3-opus-20240229", False),
        ("claude-instant-1.2", False),
        ("claude-mythos-preview", False),
        ("gpt-6-luna", False),
    ],
)
def test_the_version_is_read_from_the_model_name(model, newer):
    assert claude_is_4_7_or_later(model) is newer


def test_the_check_loads_no_anthropic_sdk():
    code = textwrap.dedent("""\
        import sys
        from agent_actions.validation.preflight.resolution_service import (
            WorkflowResolutionService,
        )
        action = {
            "model_vendor": "anthropic", "model_name": "claude-opus-5-5", "temperature": 0.3
        }
        result = WorkflowResolutionService(action_configs={"classify": action}).resolve_all()
        assert "takes only the default temperature" in result.warnings[0].message
        assert "anthropic" not in sys.modules
    """)

    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)

    assert run.returncode == 0, run.stderr


def _inspect(root: Path, monkeypatch, defaults: str = "", action: str = "") -> str:
    (root / "agent_actions.yml").write_text("version: '1.0'\nschema_path: schema\n")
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
          model_vendor: anthropic
          model_name: claude-opus-5-5
          api_key: ANTHROPIC_API_KEY
          {defaults}
        actions:
          - name: classify
            intent: classify the source
            kind: llm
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


@pytest.mark.parametrize(
    ("action", "written"),
    [
        ("temperature: 0.3", "temperature: 0.3"),
        (
            "vendor_params: {extra_body: {temperature: 0.3}}",
            "vendor_params.extra_body.temperature: 0.3",
        ),
    ],
)
def test_agac_inspect_warns_and_passes(tmp_path, monkeypatch, action, written):
    output = _inspect(tmp_path, monkeypatch, action=action)

    assert output.count(f"Claude 4.7 and later refuse {written} on every record.") == 1


def test_a_null_on_the_action_drops_the_value_of_defaults(tmp_path, monkeypatch):
    output = _inspect(
        tmp_path, monkeypatch, defaults="temperature: 0.3", action="temperature: null"
    )

    assert "takes only the default temperature" not in output


def test_the_value_of_defaults_warns_without_the_null(tmp_path, monkeypatch):
    output = _inspect(tmp_path, monkeypatch, defaults="temperature: 0.3")

    assert "Hint: Write temperature: null on this action." in output
