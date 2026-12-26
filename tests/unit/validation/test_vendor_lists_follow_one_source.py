"""Every vendor list and batch rule reads one source, so a runtime profile vendor appears in
each."""

from __future__ import annotations

import pytest

from agent_actions.llm.config.runtime_profiles import RUNTIME_PROFILES
from agent_actions.llm.config.vendor import NON_LLM_VENDORS, VendorType
from agent_actions.llm.providers.capabilities import SDK_VENDORS
from agent_actions.output.response.config_schema import AgentConfig
from agent_actions.tooling.docs.scanner.component_scanners import scan_vendors
from agent_actions.validation.action_validators.vendor_compatibility_validator import (
    VendorCompatibilityValidator,
)
from agent_actions.validation.orchestration.action_entry_validation_orchestrator import (
    ActionEntryValidationContext,
)
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService

ALL_VENDORS = [v.value for v in VendorType] + list(RUNTIME_PROFILES)
BATCH_REFUSAL = "does not support run_mode: batch. Set run_mode: online."


def _entry_result(vendor: str, run_mode: str = "batch"):
    context = ActionEntryValidationContext(
        entry={"run_mode": run_mode, "model_vendor": vendor},
        agent_name_context="classify_local",
    )
    return VendorCompatibilityValidator().validate(context)


class TestVendorLists:
    def test_the_docs_vendor_scan_lists_every_vendor(self):
        scanned = scan_vendors()

        assert sorted(scanned) == sorted(ALL_VENDORS)

    def test_the_docs_vendor_scan_gives_llamafile_its_default_url(self):
        llamafile = scan_vendors()["llamafile"]

        assert "http://localhost:8080/v1" in llamafile["docstring"]

    @pytest.mark.parametrize("vendor", list(SDK_VENDORS))
    def test_the_docs_vendor_scan_lists_the_shared_keys_a_request_carries(self, vendor: str):
        listed = [field["name"] for field in scan_vendors()[vendor]["fields"]]

        assert listed == list(SDK_VENDORS[vendor][0]["request_keys"])
        assert "temperature" in listed

    @pytest.mark.parametrize("vendor", sorted(NON_LLM_VENDORS))
    def test_the_docs_vendor_scan_lists_no_key_for_a_vendor_that_runs_no_model(self, vendor: str):
        assert scan_vendors()[vendor]["fields"] == []

    @pytest.mark.parametrize("vendor", ALL_VENDORS)
    def test_the_model_vendor_help_text_names_every_vendor(self, vendor: str):
        description = AgentConfig.model_fields["model_vendor"].description

        assert f"'{vendor}'" in description


class TestEntryValidatorBatch:
    @pytest.mark.parametrize("vendor", ["llamafile", "cohere"])
    def test_batch_on_a_vendor_that_cannot_batch_is_refused(self, vendor: str):
        result = _entry_result(vendor)

        assert [e for e in result.errors if BATCH_REFUSAL in e] == [
            f"{_entry_description()}: vendor '{vendor}' {BATCH_REFUSAL}"
        ]

    @pytest.mark.parametrize("vendor", ["openai", "anthropic", "gemini", "groq", "ollama_local"])
    def test_batch_on_a_vendor_that_can_batch_passes(self, vendor: str):
        result = _entry_result(vendor)

        assert result.errors == []
        assert result.warnings == []

    def test_online_on_llamafile_passes(self):
        result = _entry_result("llamafile", run_mode="online")

        assert result.errors == []

    def test_an_unknown_vendor_still_only_warns(self):
        result = _entry_result("some_unknown_vendor")

        assert result.errors == []
        assert any("some_unknown_vendor" in w for w in result.warnings)


def _entry_description() -> str:
    context = ActionEntryValidationContext(
        entry={"run_mode": "batch", "model_vendor": "llamafile"},
        agent_name_context="classify_local",
    )
    return context.description


class TestOneRule:
    def test_preflight_and_the_entry_validator_refuse_llamafile_batch_with_one_text(
        self, monkeypatch
    ):
        monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")
        preflight = WorkflowResolutionService(
            action_configs={
                "classify_local": {
                    "kind": "llm",
                    "model_vendor": "llamafile",
                    "model_name": "local",
                    "run_mode": "batch",
                    "json_mode": False,
                }
            }
        ).resolve_all()
        refusal = next(e for e in preflight.errors if "batch" in e.message)

        entry_error = _entry_result("llamafile").errors[0]

        preflight_text = f"{refusal.message} {refusal.hint}"
        assert preflight_text.endswith(BATCH_REFUSAL)
        assert entry_error.endswith(BATCH_REFUSAL)
