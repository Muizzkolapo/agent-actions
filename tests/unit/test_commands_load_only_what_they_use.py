"""A command pays only for what it uses: a check imports no vendor SDK, a trace list no --stats."""

import importlib
import subprocess
import sys

import pytest

from agent_actions.llm.providers import capabilities
from agent_actions.llm.realtime.services.invocation import CLIENT_REGISTRY
from agent_actions.validation.preflight import vendor_compatibility_validator as validator


def _modules_after(code: str) -> set[str]:
    """The modules a fresh interpreter holds after running *code*."""
    out = subprocess.run(
        [sys.executable, "-c", f"{code}\nimport sys\nprint('\\n'.join(sys.modules))"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return set(out.split())


def test_reading_a_vendors_capabilities_imports_no_sdk():
    loaded = _modules_after(
        "from agent_actions.validation.preflight.vendor_compatibility_validator import "
        "supports_batch\n"
        "assert supports_batch('openai') is True\n"
        "assert supports_batch('anthropic') is True\n"
        "assert supports_batch('cohere') is False"
    )

    assert not {"openai", "anthropic", "cohere"} & loaded


def test_the_traces_command_loads_no_stats_stack_until_stats_runs():
    loaded = _modules_after("import agent_actions.cli.traces")

    assert "numpy" not in loaded
    assert "agent_actions.services.workflow_inspector" not in loaded
    assert "agent_actions.traces.report" not in loaded


def _client(vendor):
    """The client class of *vendor*; a call may already have put it in the registry."""
    entry = CLIENT_REGISTRY[vendor]
    if not isinstance(entry, str):
        return entry
    module_path, class_name = entry.split(":", 1)
    try:
        return getattr(importlib.import_module(module_path), class_name)
    except ImportError:
        pytest.skip(f"the SDK of {vendor} is not installed")


@pytest.mark.parametrize("vendor", sorted(capabilities.SDK_VENDORS))
def test_each_clients_table_is_the_one_preflight_reads(vendor):
    client = _client(vendor)

    assert validator._resolve_capabilities(vendor) == client.CAPABILITIES


def test_a_vendor_whose_sdk_is_missing_has_no_capabilities(monkeypatch):
    # A vendor not yet called: its entry is still the lazy string.
    monkeypatch.setitem(
        CLIENT_REGISTRY, "groq", "agent_actions.llm.providers.groq.client:GroqClient"
    )
    monkeypatch.setattr(validator, "_installed", lambda module: module != "groq")

    assert validator._resolve_capabilities("groq") is None
    assert validator._resolve_capabilities("openai") == capabilities.OPENAI
