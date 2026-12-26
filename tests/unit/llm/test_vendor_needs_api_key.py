"""A vendor that takes no key is not asked for one; a vendor that takes one reads its own.

Expansion and preflight decide "this action needs an api_key" from one rule. The mock
(`agac-provider`), a local Ollama daemon and a llamafile server send no key, so an action
on one of them expands and inspects with no `api_key` at any level. An action on a vendor
that sends a key reads that vendor's usual variable when no `api_key` is written.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent_actions.errors import ConfigValidationError
from agent_actions.logging.errors import format_user_error
from agent_actions.output.response.expander_validation import (
    fill_usual_api_key,
    validate_required_fields,
)
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService
from tests._support.agac_cli import run_agac

FIXTURE = Path(__file__).resolve().parents[2] / "integration" / "fixtures" / "expectation_authors"

KEYLESS = ["agac-provider", "ollama_local", "llamafile"]
KEYED = [
    ("openai", "OPENAI_API_KEY"),
    ("anthropic", "ANTHROPIC_API_KEY"),
    ("ollama_cloud", "OLLAMA_API_KEY"),
]


def _expanded(**agent: str) -> dict:
    fill_usual_api_key(agent, "classify")
    validate_required_fields(agent, "classify")
    return agent


class TestExpansion:
    @pytest.mark.parametrize("vendor", KEYLESS)
    def test_a_vendor_that_takes_no_key_expands_without_one(self, vendor):
        assert "api_key" not in _expanded(model_vendor=vendor, model_name="m")

    @pytest.mark.parametrize(("vendor", "variable"), KEYED)
    def test_a_vendor_that_takes_a_key_reads_its_own_variable(self, vendor, variable):
        assert _expanded(model_vendor=vendor, model_name="m")["api_key"] == variable

    @pytest.mark.parametrize("vendor", ["agac-provider", "openai"])
    def test_a_vendor_still_needs_a_model_name(self, vendor):
        with pytest.raises(ConfigValidationError) as info:
            _expanded(model_vendor=vendor)

        assert info.value.context["missing_fields"] == ["model_name"]

    def test_with_no_vendor_no_key_is_asked_for(self):
        with pytest.raises(ConfigValidationError) as info:
            _expanded()

        assert info.value.context["missing_fields"] == ["model_vendor", "model_name"]
        assert "api_key" not in format_user_error(info.value)


class TestPreflight:
    @pytest.mark.parametrize("vendor", [*KEYLESS, "tool", "hitl"])
    def test_a_vendor_that_takes_no_key_is_not_checked_for_one(self, monkeypatch, vendor):
        monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)

        svc = WorkflowResolutionService(action_configs={"a": {"model_vendor": vendor}})

        assert svc._check_api_keys()[0] == []

    @pytest.mark.parametrize(
        ("vendor", "variable"),
        [("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY")],
    )
    def test_a_vendor_that_takes_a_key_is_checked_for_its_own(self, monkeypatch, vendor, variable):
        monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)
        monkeypatch.delenv(variable, raising=False)

        svc = WorkflowResolutionService(action_configs={"a": {"model_vendor": vendor}})

        assert [e.location.raw_reference for e in svc._check_api_keys()[0]] == [variable]


def _project(tmp_path: Path, vendor: str) -> Path:
    """The fixture project with *vendor* as the workflow's vendor and no api_key anywhere."""
    root = tmp_path / "project"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("logs"))
    project = root / "agent_actions.yml"
    project.write_text(
        "".join(line for line in project.read_text().splitlines(True) if "api_key" not in line)
    )
    workflow = root / "agent_workflow" / "repair_auto" / "agent_config" / "repair_auto.yml"
    text = workflow.read_text().replace("  api_key: OLLAMA_API_KEY\n", "")
    workflow.write_text(text.replace("model_vendor: ollama_cloud", f"model_vendor: {vendor}"))
    assert "api_key" not in project.read_text() + workflow.read_text()
    return root


NO_KEYS = {"OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": "", "OLLAMA_API_KEY": ""}


class TestInspect:
    @pytest.mark.parametrize("vendor", ["agac-provider", "ollama_local", "llamafile"])
    def test_a_keyless_workflow_inspects_with_no_key_at_any_level(self, tmp_path, vendor):
        result = run_agac(_project(tmp_path, vendor), "inspect", "-w", "repair_auto", env=NO_KEYS)

        assert "missing required configuration" not in result.stdout + result.stderr
        assert result.returncode == 0, result.stdout + result.stderr

    def test_a_workflow_on_openai_inspects_and_is_told_its_own_variable(self, tmp_path):
        result = run_agac(
            _project(tmp_path, "openai"), "inspect", "-w", "repair_auto", env=NO_KEYS
        )
        output = result.stdout + result.stderr

        assert result.returncode == 0, output
        assert "API key environment variable 'OPENAI_API_KEY' is not set" in output
        assert "ANTHROPIC_API_KEY" not in output
