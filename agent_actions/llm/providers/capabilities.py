"""What each provider client can do, as plain data that imports no provider SDK.

Each client class takes its ``CAPABILITIES`` from here, and preflight reads them here
too, so checking a workflow never pays for importing a vendor SDK it does not call.

``request_keys`` is the vendor's name for each generation setting an action may set. A
setting with no name there is not sent to that vendor. ``request_ranges`` is the lowest and
the highest value the vendor takes, where the config accepts more: a value outside is not
sent, and preflight warns. ``ignored_keys`` are settings that are sent, but that no model of
the vendor uses.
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
    "request_keys": {
        "temperature": "temperature",
        # Another server at a base_url gets max_tokens: OpenAIClient._max_tokens_key.
        "max_tokens": "max_completion_tokens",
        "top_p": "top_p",
        "stop": "stop",
        "frequency_penalty": "frequency_penalty",
        "presence_penalty": "presence_penalty",
        "seed": "seed",
    },
}
# The OpenAI client at another server. The SDK takes no top_k, so it goes in extra_body.
OPENAI_COMPATIBLE: dict[str, Any] = {
    **OPENAI,
    "request_keys": {**OPENAI["request_keys"], "top_k": "top_k"},
}
ANTHROPIC: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
    "request_keys": {
        "temperature": "temperature",
        "max_tokens": "max_tokens",
        "top_p": "top_p",
        "top_k": "top_k",
        "stop": "stop_sequences",
    },
}
GEMINI: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
    "request_keys": {
        "temperature": "temperature",
        "max_tokens": "max_output_tokens",
        "top_p": "top_p",
        "top_k": "top_k",
        "stop": "stop_sequences",
        "seed": "seed",
    },
    "ignored_keys_since_3_6": ("temperature", "top_p", "top_k"),
}
GROQ: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": False,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
    "request_keys": {
        "temperature": "temperature",
        "max_tokens": "max_tokens",
        "top_p": "top_p",
        "stop": "stop",
        "frequency_penalty": "frequency_penalty",
        "presence_penalty": "presence_penalty",
        "seed": "seed",
    },
    "ignored_keys": ("frequency_penalty", "presence_penalty"),
}
COHERE: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": False,
    "supports_tools": True,
    "supports_vision": False,
    "required_fields": ["model_name"],
    "optional_fields": ["api_key", "temperature", "max_tokens"],
    "request_keys": {
        "temperature": "temperature",
        "max_tokens": "max_tokens",
        "top_p": "p",
        "top_k": "k",
        "stop": "stop_sequences",
        "frequency_penalty": "frequency_penalty",
        "presence_penalty": "presence_penalty",
        "seed": "seed",
    },
    # The config accepts a penalty from -2.0 to 2.0, and any top_k of 1 or more.
    "request_ranges": {
        "frequency_penalty": (0, 1),
        "presence_penalty": (0, 1),
        "top_k": (1, 500),
    },
}
# Ollama takes these inside the request's ``options``.
_OLLAMA_REQUEST_KEYS = {
    "temperature": "temperature",
    "max_tokens": "num_predict",
    "top_p": "top_p",
    "top_k": "top_k",
    "stop": "stop",
    "frequency_penalty": "frequency_penalty",
    "presence_penalty": "presence_penalty",
    "seed": "seed",
}
# The range of the config. The server refuses a value that is no number, such as a quoted one.
_OLLAMA_RANGES = {"frequency_penalty": (-2, 2), "presence_penalty": (-2, 2)}
OLLAMA_LOCAL: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["base_url", "temperature", "max_tokens"],
    "request_keys": _OLLAMA_REQUEST_KEYS,
    "request_ranges": _OLLAMA_RANGES,
}
OLLAMA_CLOUD: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["base_url", "temperature", "max_tokens", "api_key"],
    "request_keys": _OLLAMA_REQUEST_KEYS,
    "request_ranges": _OLLAMA_RANGES,
}
ENDPOINT: dict[str, Any] = {
    **OPENAI_COMPATIBLE,
    "supports_batch": False,
    "supports_tools": False,
    "supports_vision": False,
    "optional_fields": ["temperature", "max_tokens"],
}


def of_profile(profile: RuntimeProfile) -> dict[str, Any]:
    """An OpenAI-compatible runtime: the OpenAI client, with what the runtime measured."""
    return {
        **OPENAI_COMPATIBLE,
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


# Every setting a row names, under agac's own name.
SHARED_KEYS: tuple[str, ...] = tuple(
    dict.fromkeys(key for table, _ in SDK_VENDORS.values() for key in table["request_keys"])
)

# Not in Anthropic's row: the clients send each key of a row, and the generation hash counts it.
CLAUDE_ONLY_KEYS: tuple[str, ...] = ("enable_prompt_caching",)
