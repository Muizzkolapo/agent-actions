"""An SDK that is older than the reasoning parameter is named before the run.

Ollama, Cohere and Gemini have no ``extra_body``: their SDKs raise on each record.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from agent_actions.llm.providers.groq.client import GroqClient
from agent_actions.llm.realtime.services.invocation import _resolve_client
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService

MODELS = {
    "ollama_local": "gemma4:e2b",
    "ollama_cloud": "gemma4:31b-cloud",
    "cohere": "command-a-plus-05-2026",
    "gemini": "gemini-3.8-flash",
}


@pytest.fixture(autouse=True)
def _no_key_checks(monkeypatch):
    monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")


def _errors(vendor: str, word: str = "low") -> list[tuple[str, str | None]]:
    action = {"model_vendor": vendor, "model_name": MODELS[vendor], "reasoning": word}
    action |= {"schema": {"label": "string"}, "max_tokens": 9000}
    result = WorkflowResolutionService(action_configs={"classify": action}).resolve_all()
    return [(e.message, e.hint) for e in result.errors]


def _old_sdk(monkeypatch, vendor: str, **changes: Any) -> None:
    client = _resolve_client(vendor)
    monkeypatch.setattr(
        client, "VENDOR_PARAMS", dataclasses.replace(client.VENDOR_PARAMS, **changes)
    )


@pytest.mark.parametrize("vendor", MODELS)
def test_the_installed_sdk_passes(vendor):
    assert _errors(vendor) == []


@pytest.mark.parametrize(
    ("vendor", "name", "package"),
    [
        ("ollama_local", "think", "ollama"),
        ("ollama_cloud", "think", "ollama"),
        ("cohere", "thinking", "cohere"),
        ("gemini", "thinking_config", "google-genai"),
    ],
)
def test_an_sdk_without_the_parameter_is_refused(monkeypatch, vendor, name, package):
    accepted = _resolve_client(vendor).VENDOR_PARAMS.accepted
    _old_sdk(monkeypatch, vendor, accepted=accepted - {name})

    assert _errors(vendor) == [
        (
            f"Action 'classify': the installed {package} SDK cannot send reasoning: low: "
            f"its request takes no {name}.",
            f"Update the SDK (pip install -U {package}), or write reasoning: null on this action.",
        )
    ]


class _OldThinkingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thinking_budget: int | None = None


class _OldGenerateContentConfig(BaseModel):
    thinking_config: _OldThinkingConfig | None = None


def test_a_gemini_sdk_that_knows_only_a_budget_is_refused(monkeypatch):
    _old_sdk(monkeypatch, "gemini", request_type=_OldGenerateContentConfig)

    ((message, _),) = _errors("gemini")

    assert "thinking_config.thinking_level" in message


def _old_ollama_chat(think: bool | None = None) -> None: ...


def test_an_ollama_sdk_that_takes_only_true_or_false_refuses_a_level(monkeypatch):
    _old_sdk(monkeypatch, "ollama_local", request_type=_old_ollama_chat)

    assert _errors("ollama_local", "off") == []
    ((message, _),) = _errors("ollama_local", "low")
    assert "think: 'low'" in message


def test_a_groq_sdk_without_the_parameter_sends_it_in_the_body(monkeypatch):
    spec = GroqClient.VENDOR_PARAMS
    monkeypatch.setattr(
        GroqClient,
        "VENDOR_PARAMS",
        dataclasses.replace(spec, accepted=spec.accepted - {"reasoning_effort"}),
    )

    sent = GroqClient._fitted({"model": "m", "reasoning_effort": "low"}, {})

    assert sent == {"model": "m", "extra_body": {"reasoning_effort": "low"}}
