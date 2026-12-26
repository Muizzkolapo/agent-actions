"""Each name in the key table of ``capabilities.py`` is one the vendor's installed SDK takes.

CI runs this file with the SDKs that ``uv.lock`` pins, and again in the job "Provider Tests
(newest SDKs)" with the newest versions that ``pyproject.toml`` allows. Both jobs run only on
a pull request and on a push to main, so a vendor's change shows at the next one of those.
An SDK above its upper version in ``pyproject.toml`` is not tested until that version is raised.
"""

from __future__ import annotations

import anthropic
import cohere
import groq
import ollama
import openai
import pytest
from google.genai import types as genai_types

from agent_actions.llm.providers import capabilities
from agent_actions.llm.providers.generation_params import sdk_keyword_params
from agent_actions.llm.providers.openai.client import OpenAIClient

TABLE = "agent_actions/llm/providers/capabilities.py"
THIS_FILE = "tests/unit/llm/providers/test_the_key_table_matches_the_newest_sdk.py"

# What each SDK's request takes, under the module name SDK_VENDORS gives it.
SDK_NAMES: dict[str, frozenset[str]] = {
    "openai": sdk_keyword_params(openai.resources.chat.completions.Completions.create),
    "anthropic": sdk_keyword_params(anthropic.resources.messages.Messages.create),
    "google.genai": frozenset(genai_types.GenerateContentConfig.model_fields),
    "groq": sdk_keyword_params(groq.resources.chat.completions.Completions.create),
    "cohere": sdk_keyword_params(cohere.ClientV2.chat),
    "ollama": frozenset(ollama.Options.model_fields),
}

# Names a row keeps though one of the two SDK sets lacks them.
ALLOWED: dict[str, frozenset[str]] = {
    # anthropic 2.25 takes none of these; VendorParamSpec.fit sends them in extra_body.
    "anthropic": frozenset({"temperature", "top_p", "top_k"}),
    # The OpenAI SDK takes no top_k; an OpenAI-compatible server gets it in extra_body.
    **dict.fromkeys(capabilities.PROFILES, frozenset({"top_k"})),
}


def _names_the_sdk_lacks(vendor: str) -> list[str]:
    table, sdk = capabilities.SDK_VENDORS[vendor]
    known = SDK_NAMES[sdk] | ALLOWED.get(vendor, frozenset())
    return [
        f"{vendor}: the installed {sdk} SDK takes no '{name}'. Change '{key}' in the "
        f"request_keys of {vendor} in {TABLE}. If the name still reaches the API another "
        f"way, add it to ALLOWED in {THIS_FILE}."
        for key, name in table["request_keys"].items()
        if name not in known
    ]


@pytest.mark.parametrize("vendor", list(capabilities.SDK_VENDORS))
def test_the_installed_sdk_takes_each_name_in_the_vendors_row(vendor: str):
    problems = _names_the_sdk_lacks(vendor)

    assert not problems, "\n".join(problems)


def test_a_name_the_sdk_lacks_is_reported_with_its_vendor_and_the_file_to_change(monkeypatch):
    monkeypatch.setitem(capabilities.GROQ["request_keys"], "stop", "stop_words")

    (problem,) = _names_the_sdk_lacks("groq")

    assert problem.startswith("groq: the installed groq SDK takes no 'stop_words'.")
    assert TABLE in problem


def test_the_openai_sdk_takes_the_limit_as_another_server_reads_it():
    """The table has OpenAI's name of ``max_tokens``; the client gives another server its own."""
    name = OpenAIClient._max_tokens_key({"base_url": "http://gateway.invalid/v1"})

    assert name in SDK_NAMES["openai"], (
        f"the installed openai SDK takes no '{name}': send it in extra_body from "
        "OpenAIClient._generation_params"
    )
