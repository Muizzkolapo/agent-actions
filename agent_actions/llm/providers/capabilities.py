"""What each provider client can do, as plain data that imports no provider SDK.

Each client class takes its ``CAPABILITIES`` from here, and preflight reads them here
too, so checking a workflow never pays for importing a vendor SDK it does not call.

``request_keys`` is the vendor's name for each generation setting an action may set. A
setting with no name there is not sent to that vendor. ``request_ranges`` is the lowest and
the highest value the vendor takes, where the config accepts more: a value outside is not
sent, and preflight warns. ``ignored_keys`` are settings that are sent, but that no model of
the vendor uses. ``one_of`` are settings of which a request takes one: agac sends the first
that is not 0.

``reasoning`` is what each word of an action's ``reasoning`` adds to a request, the lowest
word first. The first row whose pattern matches the start of the model's name holds its words.
Preflight refuses a word that the row does not have, and every word of a vendor with no rows.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from agent_actions.llm.config.runtime_profiles import RUNTIME_PROFILES, RuntimeProfile
from agent_actions.llm.config.vendor import openai_model_reasons


def _efforts(**efforts: str) -> dict[str, dict[str, Any]]:
    return {word: {"reasoning_effort": effort} for word, effort in efforts.items()}


# A server that speaks the OpenAI API, whatever its model, and an OpenAI model with no other row.
_OPENAI_FORM = _efforts(off="none", low="low", medium="medium", high="high", max="high")
# Claude 4.6 to 4.8 do not think for an effort alone.
_CLAUDE_LEVELS: dict[str, dict[str, Any]] = {
    word: {"thinking": {"type": "adaptive"}, "output_config": {"effort": word}}
    for word in ("low", "medium", "high", "max")
}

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
    # `reasoning_words` leaves "off" out for each model that always reasons.
    "reasoning": (
        (r"gpt-[34]|chatgpt-|gpt-5[^:]*-chat", {"off": {}}),
        (r"gpt-5\.2-pro", _efforts(medium="medium", high="high", max="xhigh")),
        (r"gpt-5\.([2-9]|\d\d)", {**_OPENAI_FORM, **_efforts(max="xhigh")}),
        (r"gpt-6", {**_OPENAI_FORM, **_efforts(max="max")}),
        (r"", _OPENAI_FORM),
    ),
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
    # "off" sends no effort: some models refuse it beside xhigh or max, and every default is lower.
    "reasoning": (
        # 4.5 and older think within a budget of tokens, not at a level.
        (r"claude-([1-3]\b|instant|[a-z]+-4\b(?!-([6-9]|\d\d)(?!\d)))", {"off": {}}),
        (r"claude-(fable|mythos|opus-5-[56]\b|sonnet-5-6\b)", _CLAUDE_LEVELS),
        (
            r"claude-sonnet-5-5\b",
            {"off": {"thinking": {"type": "between_tools"}}, **_CLAUDE_LEVELS},
        ),
        (r"", {"off": {"thinking": {"type": "disabled"}}, **_CLAUDE_LEVELS}),
    ),
}


def _gemini_levels(**levels: str) -> dict[str, dict[str, Any]]:
    return {word: {"thinking_config": {"thinking_level": level}} for word, level in levels.items()}


# Gemini 3 and later, and a name with no version. No level of these switches the thinking off.
_GEMINI_FORM = _gemini_levels(low="LOW", medium="MEDIUM", high="HIGH", max="HIGH")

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
    "reasoning": (
        (r"(models/)?gemini-(1\.|2\.0)", {"off": {}}),
        # Gemini 2.5 takes a budget and no level, and 2.5 Pro takes no budget of 0.
        (r"(models/)?gemini-2\.5-flash", {"off": {"thinking_config": {"thinking_budget": 0}}}),
        (r"(models/)?gemini-2\.5", {}),
        (r"(models/)?gemini-3-pro", _gemini_levels(low="LOW", high="HIGH", max="HIGH")),
        (
            r"(models/)?gemini-4-(neon|hydrogen)",
            {**_GEMINI_FORM, **_gemini_levels(max="XHIGH")},
        ),
        (r"(models/)?gemma-[1-3]", {"off": {}}),
        # On the Gemini API, minimal switches the thinking of Gemma 4 off and high switches it on.
        (r"(models/)?gemma-4", _gemini_levels(off="MINIMAL", high="HIGH", max="HIGH")),
        (r"", _GEMINI_FORM),
    ),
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
    "reasoning": (
        (r"openai/gpt-oss", _efforts(low="low", medium="medium", high="high", max="high")),
        (
            r"meta-models/muse-spark",
            _efforts(low="low", medium="medium", high="high", max="xhigh"),
        ),
        (r"qwen/qwen3\.8-27b", _OPENAI_FORM),
        (r"qwen/qwen3", _efforts(off="none")),
        (r"", {"off": {}}),
    ),
}


def _cohere_thinking(token_budget: int | None = None) -> dict[str, Any]:
    budget = {} if token_budget is None else {"token_budget": token_budget}
    return {"thinking": {"type": "enabled", **budget}}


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
    # Newer models refuse a request that has both.
    "one_of": ("frequency_penalty", "presence_penalty"),
    "reasoning": (
        (r"command-r(-|7b|$)|command-a-(03|translate|vision)|c4ai-", {"off": {}}),
        (
            r"",
            {
                "off": {"thinking": {"type": "disabled"}},
                "low": _cohere_thinking(1024),
                "medium": _cohere_thinking(4096),
                "high": _cohere_thinking(16384),
                "max": _cohere_thinking(),
            },
        ),
    ),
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
# An argument of chat(), not one of the ``options``. The ollama SDK 0.6.1 refuses "max".
_OLLAMA_LEVELS = {
    "low": {"think": "low"},
    "medium": {"think": "medium"},
    "high": {"think": "high"},
    "max": {"think": "high"},
}
_OLLAMA_REASONING = (
    # Told not to think, gpt-oss thinks at its lowest level. Its name can follow a namespace.
    (r"(.*/)?gpt-oss", _OLLAMA_LEVELS),
    (r"", {"off": {"think": False}, **_OLLAMA_LEVELS}),
)
OLLAMA_LOCAL: dict[str, Any] = {
    "supports_json_mode": True,
    "supports_batch": True,
    "supports_tools": True,
    "supports_vision": True,
    "required_fields": ["model_name"],
    "optional_fields": ["base_url", "temperature", "max_tokens"],
    "request_keys": _OLLAMA_REQUEST_KEYS,
    "request_ranges": _OLLAMA_RANGES,
    "reasoning": _OLLAMA_REASONING,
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
    "reasoning": _OLLAMA_REASONING,
}
ENDPOINT: dict[str, Any] = {
    **OPENAI_COMPATIBLE,
    "supports_batch": False,
    "supports_tools": False,
    "supports_vision": False,
    "optional_fields": ["temperature", "max_tokens"],
    "reasoning": ((r"", _OPENAI_FORM),),
}


def of_profile(profile: RuntimeProfile) -> dict[str, Any]:
    """An OpenAI-compatible runtime: the OpenAI client, with what the runtime measured."""
    return {
        **OPENAI_COMPATIBLE,
        "supports_batch": profile.supports_batch,
        "supports_tools": profile.supports_tools,
        "supports_vision": False,
        "reasoning": ENDPOINT["reasoning"],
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


# A pattern for the start of a model's name, and what each word adds to a request to it.
_ReasoningRows = tuple[tuple[str, dict[str, dict[str, Any]]], ...]


def _reasoning_rows(vendor: str, agent_config: Mapping[str, Any]) -> _ReasoningRows:
    table = SDK_VENDORS[vendor][0] if vendor in SDK_VENDORS else ENDPOINT
    if vendor == "openai" and agent_config.get("base_url"):
        table = ENDPOINT
    rows: _ReasoningRows = table.get("reasoning", ())
    return rows


def reasoning_words(vendor: str, agent_config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Each word of ``reasoning`` that the action's model can do, with what it adds to a request.

    Empty for a model that can do none.
    """
    rows = _reasoning_rows(vendor, agent_config)
    model = str(agent_config.get("model_name") or "").lower().removeprefix("ft:")
    words = next((words for models, words in rows if re.match(models, model)), {})
    # The rule that refuses the temperature of a model that reasons also says which always do.
    if rows is OPENAI["reasoning"] and openai_model_reasons(model, "none"):
        return {word: sent for word, sent in words.items() if word != "off"}
    return words


def reasoning_names(vendor: str, agent_config: Mapping[str, Any]) -> list[str]:
    """Every name that a word of ``reasoning`` can add to a request to the action's vendor."""
    rows = _reasoning_rows(vendor, agent_config)
    return list(
        dict.fromkeys(name for _, words in rows for sent in words.values() for name in sent)
    )
