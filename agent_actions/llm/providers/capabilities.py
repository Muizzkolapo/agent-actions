"""What each provider client can do, as plain data that imports no provider SDK.

Each client class takes its ``CAPABILITIES`` from here, and preflight reads them here
too, so checking a workflow never pays for importing a vendor SDK it does not call.
"""

from __future__ import annotations

from typing import Any

from agent_actions.llm.config.runtime_profiles import RUNTIME_PROFILES, RuntimeProfile

OPENAI: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "base_url", "temperature", "max_tokens"],
}
ANTHROPIC: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
}
GEMINI: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
}
GROQ: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": False,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
}
COHERE: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": False,
    "supports_tools": True,
    "supports_vision": False,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
}
OLLAMA_LOCAL: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["base_url", "temperature", "max_tokens"],
}
OLLAMA_CLOUD: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["base_url", "temperature", "max_tokens", "api_key"],
}
ENDPOINT: dict[str, Any] = {
    **OPENAI,
    "supports_batch": False,
    "supports_tools": False,
    "supports_vision": False,
    "optional_fields": ["temperature", "max_tokens"],
}


def of_profile(profile: RuntimeProfile) -> dict[str, Any]:
    """An OpenAI-compatible runtime: the OpenAI client, with what the runtime measured."""
    return {
        **OPENAI,
        "supports_batch": profile.supports_batch,
        "supports_tools": profile.supports_tools,
        "supports_vision": False,
    }


# One table per runtime profile, shared by its client class and by preflight.
PROFILES: dict[str, dict[str, Any]] = {
    vendor: of_profile(profile) for vendor, profile in RUNTIME_PROFILES.items()
}

# The vendors whose client lives behind an SDK, with the module that SDK installs.
SDK_VENDORS: dict[str, tuple[dict[str, Any], str]] = {
    "openai": (OPENAI, "openai"),
    "anthropic": (ANTHROPIC, "anthropic"),
    "gemini": (GEMINI, "google.genai"),
    "groq": (GROQ, "groq"),
    "cohere": (COHERE, "cohere"),
    "ollama_local": (OLLAMA_LOCAL, "ollama"),
    "ollama_cloud": (OLLAMA_CLOUD, "ollama"),
    **{vendor: (table, "openai") for vendor, table in PROFILES.items()},
}


def sends_to_base_url(vendor: str) -> bool:
    """Whether the vendor's client sends its requests to a configured ``base_url``."""
    capabilities, _module = SDK_VENDORS.get(vendor, ({}, ""))
    return "base_url" in capabilities.get("optional_fields", [])
