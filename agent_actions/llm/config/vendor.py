"""
The vendor names agac knows, and the rules that go with each name.
"""

import re
from collections.abc import Mapping
from enum import Enum
from typing import Any

from agent_actions.config.types import RunMode
from agent_actions.llm.config.runtime_profiles import RUNTIME_PROFILES


class VendorType(str, Enum):
    """Supported LLM vendor types."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GEMINI = "gemini"
    GROQ = "groq"
    COHERE = "cohere"

    OLLAMA_LOCAL = "ollama_local"
    OLLAMA_CLOUD = "ollama_cloud"
    TOOL = "tool"
    HITL = "hitl"
    AGAC_PROVIDER = "agac-provider"


# Vendors that run no model: they reach no endpoint and have no batch API.
NON_LLM_VENDORS = frozenset(
    {VendorType.TOOL.value, VendorType.HITL.value, VendorType.AGAC_PROVIDER.value}
)


# Vendors whose actions the pipeline always runs online, whatever run_mode says.
ONLINE_ONLY_VENDORS = frozenset({VendorType.TOOL.value, VendorType.HITL.value})


def runs_in_batch(action_config: Mapping[str, Any]) -> bool:
    """Whether an action takes the batch path; tool and hitl actions never do."""
    if action_config.get("run_mode") != RunMode.BATCH:
        return False
    kind = getattr(action_config.get("kind"), "value", action_config.get("kind"))
    return kind not in ONLINE_ONLY_VENDORS


def effective_run_mode(action_config: Mapping[str, Any]) -> RunMode:
    """The mode an action runs in, whatever its run_mode says."""
    return RunMode.BATCH if runs_in_batch(action_config) else RunMode.ONLINE


# Dated snapshots and fine-tunes ("ft:o4-mini-...") included; gpt-5-chat-* does not reason.
_ALWAYS_REASONING = re.compile(r"^(?:ft:)?(?:o\d+|gpt-5(?!\.)(?!.*-chat))(?:[-:]|$)")
_REASONING_OPTIONAL = re.compile(r"^(?:ft:)?gpt-5\.\d+(?!.*-chat)(?:[-:]|$)")


def openai_model_reasons(model_name: str, reasoning_effort: Any = None) -> bool:
    """Whether an OpenAI model reasons on a request, so it takes only the default temperature.

    The o-series and gpt-5 always reason. gpt-5.1 and later default to reasoning_effort
    ``none``, which does not reason, so they count only when another effort is set.
    """
    name = model_name.lower()
    if _ALWAYS_REASONING.match(name):
        return True
    return bool(_REASONING_OPTIONAL.match(name)) and reasoning_effort not in (None, "none")


def vendor_names() -> list[str]:
    """Every name ``model_vendor`` accepts: vendor types, runtime profiles, declared endpoints."""
    from agent_actions.llm.config.endpoints import project_endpoints

    return [v.value for v in VendorType] + list(RUNTIME_PROFILES) + list(project_endpoints())


# Names the configuration reference gives a vendor that differ from its value.
VENDOR_ALIASES: dict[str, str] = {"google": VendorType.GEMINI.value}


def canonical_vendor(name: Any) -> Any:
    """The vendor's one name; anything that is not an alias comes back as it was."""
    return VENDOR_ALIASES.get(name, name) if isinstance(name, str) else name


# The variable each vendor's key is read from by default; None for a vendor that takes no key.
API_KEY_ENV_VARS: dict[str, str | None] = {
    VendorType.OPENAI.value: "OPENAI_API_KEY",
    VendorType.ANTHROPIC.value: "ANTHROPIC_API_KEY",
    VendorType.GEMINI.value: "GEMINI_API_KEY",
    VendorType.GROQ.value: "GROQ_API_KEY",
    VendorType.COHERE.value: "COHERE_API_KEY",
    VendorType.OLLAMA_LOCAL.value: None,
    VendorType.OLLAMA_CLOUD.value: "OLLAMA_API_KEY",
    VendorType.TOOL.value: None,
    VendorType.HITL.value: None,
    VendorType.AGAC_PROVIDER.value: None,
}


def api_key_env_var(vendor: str) -> str | None:
    """The variable a vendor's key is read from by default; None if it takes none or is unknown."""
    return API_KEY_ENV_VARS.get(canonical_vendor(vendor.lower()))


def vendor_needs_api_key(vendor: str) -> bool:
    """Whether an action on *vendor* must name an api_key; an unknown vendor is assumed to."""
    from agent_actions.llm.config.endpoints import project_endpoint

    name = canonical_vendor(vendor.lower())
    profile = RUNTIME_PROFILES.get(name)
    if profile is not None:
        return profile.api_key_required
    if project_endpoint(name) is not None:
        return False
    return name not in API_KEY_ENV_VARS or api_key_env_var(name) is not None


__all__ = [
    "VendorType",
    "API_KEY_ENV_VARS",
    "api_key_env_var",
    "vendor_needs_api_key",
]
