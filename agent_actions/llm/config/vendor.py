"""
Vendor configuration models for LLM providers.
"""

import re
from collections.abc import Mapping
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

from agent_actions.config.defaults import OllamaCloudDefaults, OllamaDefaults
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


# An alias such as gemini-flash-latest names no version, so it is not read as a newer model.
_GEMINI_VERSION = re.compile(r"^(?:models/)?gemini-(\d{1,2})(?:\.(\d{1,2}))?(?!\d)")


def gemini_is_3_6_or_later(model_name: str) -> bool:
    """Whether a Gemini model ignores the temperature and top_p of a request."""
    version = _GEMINI_VERSION.match(model_name.lower())
    return version is not None and (int(version[1]), int(version[2] or 0)) >= (3, 6)


# Dated snapshots, fine-tunes ("ft:o4-mini-...") and variants ("gpt-6.3-astra-law") included;
# gpt-5-chat-* does not reason. A GPT-6 name with no documented rule is in none of these.
_ALWAYS_REASONING = re.compile(
    r"^(?:ft:)?(?:o\d+|gpt-5(?!\.)(?![^:]*-chat)|gpt-5\.2-pro|gpt-6(?:\.\d+)?-astra|gpt-6\.[12]-sol)"
    r"(?:[-:]|$)"
)
_REASONING_UNLESS_NONE = re.compile(r"^(?:ft:)?(?:gpt-6-(?:luna|sol)|gpt-6\.1-terra)(?:[-:]|$)")
_REASONING_OPTIONAL = re.compile(r"^(?:ft:)?gpt-5\.\d+(?![^:]*-chat)(?:[-:]|$)")
_TAKES_NO_STOP = re.compile(r"^(?:ft:)?(?:gpt-6-luna|gpt-6\.3-astra)(?:[-:]|$)")


def openai_model_takes_no_stop(model_name: str) -> bool:
    """Whether OpenAI names the model as one that supports no stop sequences."""
    return _TAKES_NO_STOP.match(model_name.lower()) is not None


def openai_model_reasons(model_name: str, reasoning_effort: Any = None) -> bool:
    """Whether an OpenAI model reasons on a request, so it takes only the default temperature.

    The o-series, gpt-5, GPT-6 Astra, gpt-6.1-sol and gpt-6.2-sol always reason. gpt-6-luna,
    gpt-6-sol and gpt-6.1-terra reason unless reasoning_effort is ``none``. gpt-5.1 and later
    5.x default to ``none``, so they count only when another effort is set.
    """
    name = model_name.lower()
    if _ALWAYS_REASONING.match(name):
        return True
    if _REASONING_UNLESS_NONE.match(name):
        return bool(reasoning_effort != "none")
    return bool(_REASONING_OPTIONAL.match(name)) and reasoning_effort not in (None, "none")


# claude-sonnet-4-20250514 has a date where a minor version stands; claude-3-7-sonnet puts
# the version before the family, as only older models do.
_CLAUDE_VERSION = re.compile(r"^claude-[a-z]+-(\d{1,2})(?:-(\d{1,2}))?(?!\d)")


def claude_is_4_7_or_later(model_name: str) -> bool:
    """Whether a Claude model takes only the default sampling values and no thinking budget."""
    version = _CLAUDE_VERSION.match(model_name.lower())
    return version is not None and (int(version[1]), int(version[2] or 0)) >= (4, 7)


_TAKES_A_FORCED_TOOL = re.compile(
    r"^claude-(?:haiku-5-5|(?:opus|sonnet|fable|mythos)-5(?!-\d{1,2}(?!\d)))(?!\d)"
)


def claude_takes_a_forced_tool(model_name: str) -> bool:
    """Whether Anthropic documents that the model takes a forced tool with thinking on."""
    return _TAKES_A_FORCED_TOOL.match(model_name.lower()) is not None


def vendor_names() -> list[str]:
    """Every name ``model_vendor`` accepts: vendor types, runtime profiles, declared endpoints."""
    from agent_actions.llm.config.endpoints import project_endpoints

    return [v.value for v in VendorType] + list(RUNTIME_PROFILES) + list(project_endpoints())


# Names the configuration reference gives a vendor that differ from its value.
VENDOR_ALIASES: dict[str, str] = {"google": VendorType.GEMINI.value}


def canonical_vendor(name: Any) -> Any:
    """The vendor's one name; anything that is not an alias comes back as it was."""
    return VENDOR_ALIASES.get(name, name) if isinstance(name, str) else name


class ResponseFormat(str, Enum):
    """Response format types."""

    JSON = "json"
    TEXT = "text"
    JSON_SCHEMA = "json_schema"


class BaseVendorConfig(BaseModel):
    """Base configuration for all LLM vendors."""

    vendor_type: VendorType = Field(..., description="Type of LLM vendor")
    api_key_env_name: str | None = Field(
        ..., description="Environment variable the API key is read from; None when it takes none"
    )
    model_name: str = Field(..., description="Model name to use")
    default_timeout: int = Field(
        default=60, ge=1, description="Default request timeout in seconds"
    )
    json_mode: bool = Field(default=True, description="Enable JSON mode by default")
    max_tokens: int | None = Field(default=None, ge=1, description="Maximum tokens in response")
    temperature: float | None = Field(
        default=None, ge=0.0, le=2.0, description="Sampling temperature"
    )
    top_p: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Top-p sampling parameter"
    )
    model_config = {"extra": "forbid"}


class OpenAIConfig(BaseVendorConfig):
    """Configuration specific to OpenAI."""

    vendor_type: Literal[VendorType.OPENAI] = VendorType.OPENAI
    api_key_env_name: str = "OPENAI_API_KEY"
    frequency_penalty: float | None = Field(default=None, ge=-2.0, le=2.0)
    presence_penalty: float | None = Field(default=None, ge=-2.0, le=2.0)
    top_k: int | None = Field(default=None, ge=1)
    response_format: ResponseFormat = Field(default=ResponseFormat.JSON_SCHEMA)


class AnthropicConfig(BaseVendorConfig):
    """Configuration specific to Anthropic Claude."""

    vendor_type: Literal[VendorType.ANTHROPIC] = VendorType.ANTHROPIC
    api_key_env_name: str = "ANTHROPIC_API_KEY"
    enable_prompt_caching: bool = Field(default=False, description="Enable prompt caching")
    tools_mode: bool = Field(default=True, description="Use tools for JSON responses")


class GeminiConfig(BaseVendorConfig):
    """Configuration specific to Google Gemini."""

    vendor_type: Literal[VendorType.GEMINI] = VendorType.GEMINI
    api_key_env_name: str = "GEMINI_API_KEY"
    safety_settings: dict[str, Any] | None = Field(default=None)
    generation_config: dict[str, Any] | None = Field(default=None)


GoogleConfig = GeminiConfig


class GroqConfig(BaseVendorConfig):
    """Configuration specific to Groq."""

    vendor_type: Literal[VendorType.GROQ] = VendorType.GROQ
    api_key_env_name: str = "GROQ_API_KEY"


class CohereConfig(BaseVendorConfig):
    """Configuration specific to Cohere."""

    vendor_type: Literal[VendorType.COHERE] = VendorType.COHERE
    api_key_env_name: str = "COHERE_API_KEY"
    k: int | None = Field(default=None, ge=1, description="Top-k sampling")
    p: float | None = Field(default=None, ge=0.0, le=1.0, description="Top-p sampling")


class OllamaLocalConfig(BaseVendorConfig):
    """Configuration specific to Ollama local daemon.

    No API key required — the local daemon does not use Bearer auth.
    """

    vendor_type: Literal[VendorType.OLLAMA_LOCAL] = VendorType.OLLAMA_LOCAL
    api_key_env_name: None = None
    base_url: str = Field(default=OllamaDefaults.BASE_URL, description="Ollama local server URL")


class OllamaCloudConfig(BaseVendorConfig):
    """Configuration specific to Ollama Cloud (ollama.com).

    Requires OLLAMA_API_KEY for Bearer authentication.
    """

    vendor_type: Literal[VendorType.OLLAMA_CLOUD] = VendorType.OLLAMA_CLOUD
    api_key_env_name: str = "OLLAMA_API_KEY"
    base_url: str = Field(
        default=OllamaCloudDefaults.BASE_URL, description="Ollama Cloud server URL"
    )


class ToolVendorConfig(BaseVendorConfig):
    """Configuration for tool-based vendors (non-LLM); a tool runs local Python and takes no
    key."""

    vendor_type: Literal[VendorType.TOOL] = VendorType.TOOL
    api_key_env_name: None = None
    model_name: str = "tool"
    json_mode: bool = False


class HitlVendorConfig(BaseVendorConfig):
    """Configuration for HITL workflow vendor (non-LLM); it calls no external API and takes no
    key."""

    vendor_type: Literal[VendorType.HITL] = VendorType.HITL
    api_key_env_name: None = None
    model_name: str = "hitl"
    json_mode: bool = True


class AgacProviderConfig(BaseVendorConfig):
    """Configuration for Agac mock provider (testing/development)."""

    vendor_type: Literal[VendorType.AGAC_PROVIDER] = VendorType.AGAC_PROVIDER
    api_key_env_name: None = None
    json_mode: bool = True


VendorConfig = (
    OpenAIConfig
    | AnthropicConfig
    | GoogleConfig
    | GroqConfig
    | CohereConfig
    | OllamaLocalConfig
    | OllamaCloudConfig
    | ToolVendorConfig
    | HitlVendorConfig
    | AgacProviderConfig
)

VENDOR_CONFIGS: dict[str, type[BaseVendorConfig]] = {
    VendorType.OPENAI.value: OpenAIConfig,
    VendorType.ANTHROPIC.value: AnthropicConfig,
    VendorType.GEMINI.value: GeminiConfig,
    VendorType.GROQ.value: GroqConfig,
    VendorType.COHERE.value: CohereConfig,
    VendorType.OLLAMA_LOCAL.value: OllamaLocalConfig,
    VendorType.OLLAMA_CLOUD.value: OllamaCloudConfig,
    VendorType.TOOL.value: ToolVendorConfig,
    VendorType.HITL.value: HitlVendorConfig,
    VendorType.AGAC_PROVIDER.value: AgacProviderConfig,
}


def api_key_env_var(vendor: str) -> str | None:
    """The variable a vendor's key is read from by default; None if it takes none or is unknown."""
    config = VENDOR_CONFIGS.get(canonical_vendor(vendor.lower()))
    return config.model_fields["api_key_env_name"].default if config else None


def vendor_needs_api_key(vendor: str) -> bool:
    """Whether an action on *vendor* must name an api_key; an unknown vendor is assumed to."""
    from agent_actions.llm.config.endpoints import project_endpoint

    name = canonical_vendor(vendor.lower())
    profile = RUNTIME_PROFILES.get(name)
    if profile is not None:
        return profile.api_key_required
    if project_endpoint(name) is not None:
        return False
    return name not in VENDOR_CONFIGS or api_key_env_var(name) is not None


__all__ = [
    "VendorType",
    "ResponseFormat",
    "BaseVendorConfig",
    "OpenAIConfig",
    "AnthropicConfig",
    "GeminiConfig",
    "GoogleConfig",
    "GroqConfig",
    "CohereConfig",
    "OllamaLocalConfig",
    "OllamaCloudConfig",
    "ToolVendorConfig",
    "HitlVendorConfig",
    "AgacProviderConfig",
    "VendorConfig",
    "VENDOR_CONFIGS",
    "api_key_env_var",
    "vendor_needs_api_key",
]
