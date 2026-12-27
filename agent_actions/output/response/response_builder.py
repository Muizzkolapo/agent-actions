"""Unified response handling for LLM provider output.

Centralises output-field wrapping and usage extraction that was previously
duplicated across every provider client.  Each provider declares its usage
extraction shape via a ``ProviderResponseConfig``; the ``ResponseBuilder``
dispatches accordingly.

Mirrors the ``MessageBuilder`` pattern from ``agent_actions.prompt.message_builder``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any

from agent_actions.llm.config.runtime_profiles import wire_vendor
from agent_actions.llm.providers.usage_tracker import record_usage
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events import LLMResponseEvent
from agent_actions.output.response.config_fields import get_default

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class UsageShape(Enum):
    """How a provider exposes token usage on its response object."""

    OPENAI_COMPAT = "openai_compat"
    """``response.usage.prompt_tokens`` / ``.completion_tokens`` / ``.total_tokens``
    (OpenAI, Groq)."""

    ANTHROPIC = "anthropic"
    """``response.usage.input_tokens`` / ``.output_tokens`` (total computed)."""

    GEMINI = "gemini"
    """``response.usage_metadata.prompt_token_count`` / ``.candidates_token_count``
    plus ``.thoughts_token_count`` / ``.total_token_count``."""

    COHERE = "cohere"
    """``response.usage.tokens.input_tokens`` / ``.output_tokens`` (total computed)."""

    OLLAMA = "ollama"
    """``getattr(response, "prompt_eval_count")`` / ``getattr(response, "eval_count")``
    (total computed)."""

    NONE = "none"
    """No usage tracking (mock providers)."""


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class UsageResult:
    """Canonical token usage extracted from a provider response."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    # Of ``prompt_tokens``, what the vendor read from and wrote to its prompt cache;
    # 0 for a vendor that reports neither.
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0

    def counted(self) -> dict[str, int]:
        """The usage as the usage tracker sums it: the prompt split into its three parts."""
        cached = self.cache_read_tokens + self.cache_creation_tokens
        return {
            "input_tokens": max(self.prompt_tokens - cached, 0),
            "output_tokens": self.completion_tokens,
            "cache_read_input_tokens": self.cache_read_tokens,
            "cache_creation_input_tokens": self.cache_creation_tokens,
        }


# ---------------------------------------------------------------------------
# Provider configuration registry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderResponseConfig:
    """Declares how a provider's response should be handled."""

    usage_shape: UsageShape


PROVIDER_RESPONSE_CONFIGS: dict[str, ProviderResponseConfig] = {
    "anthropic": ProviderResponseConfig(usage_shape=UsageShape.ANTHROPIC),
    "openai": ProviderResponseConfig(usage_shape=UsageShape.OPENAI_COMPAT),
    "gemini": ProviderResponseConfig(usage_shape=UsageShape.GEMINI),
    "groq": ProviderResponseConfig(usage_shape=UsageShape.OPENAI_COMPAT),
    "cohere": ProviderResponseConfig(usage_shape=UsageShape.COHERE),
    "ollama_local": ProviderResponseConfig(usage_shape=UsageShape.OLLAMA),
    "ollama_cloud": ProviderResponseConfig(usage_shape=UsageShape.OLLAMA),
    "agac-fake-provider": ProviderResponseConfig(usage_shape=UsageShape.NONE),
}


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------


class ResponseBuilder:
    """Centralised response handling for all LLM providers.

    Provides output-field wrapping and usage extraction + event firing,
    eliminating duplication across provider clients.
    """

    # -- public API ----------------------------------------------------------

    @staticmethod
    def wrap_non_json(content: str, agent_config: dict[str, Any]) -> list[dict[str, str]]:
        """Wrap plain-text LLM output in the configured output field.

        Replaces the identical ``[{output_field: content}]`` pattern
        duplicated across all provider ``call_non_json()`` methods. A blank text is no
        answer: an empty list, which the action's ``on_empty`` decides.
        """
        if isinstance(content, str) and not content.strip():
            return []
        output_field: str = agent_config.get("output_field", get_default("output_field"))
        return [{output_field: content}]

    @staticmethod
    def unwrap(result: list[Any], agent_config: dict[str, Any]) -> Any:
        """The payload behind a provider's return value, or None if there is none.

        The counterpart to :meth:`wrap_non_json`: a JSON-mode call returns the
        parsed object itself, a plain-text call returns it under the configured
        output field, and callers should not have to know which happened. The
        output field cannot collide with a model's own key, because
        `granularity_output_field_validator` rejects `output_field` alongside
        `json_mode: true`.
        """
        if not isinstance(result, list) or not result:
            return None
        first = result[0]
        if not isinstance(first, dict):
            return first
        output_field: str = agent_config.get("output_field", get_default("output_field"))
        if output_field in first:
            return first[output_field]
        return first

    @staticmethod
    def extract_usage(response: Any, provider: str) -> UsageResult:
        """Extract token usage from a provider response.

        Dispatches to the correct extraction logic based on the provider's
        ``UsageShape`` config.
        """
        config = PROVIDER_RESPONSE_CONFIGS.get(wire_vendor(provider))
        if config is None:
            logger.debug("Unknown provider '%s' for usage extraction, returning zeros", provider)
            return UsageResult()

        shape = config.usage_shape
        if shape == UsageShape.OPENAI_COMPAT:
            return ResponseBuilder._extract_openai_compat(response)
        if shape == UsageShape.ANTHROPIC:
            return ResponseBuilder._extract_anthropic(response)
        if shape == UsageShape.GEMINI:
            return ResponseBuilder._extract_gemini(response)
        if shape == UsageShape.COHERE:
            return ResponseBuilder._extract_cohere(response)
        if shape == UsageShape.OLLAMA:
            return ResponseBuilder._extract_ollama(response)
        # NONE
        return UsageResult()

    @staticmethod
    def record_usage_and_event(
        response: Any,
        provider: str,
        model: str,
        latency_ms: float,
        request_id: str,
    ) -> UsageResult:
        """Extract usage, count the call (``record_usage``), and fire ``LLMResponseEvent``.

        Returns the ``UsageResult`` so callers that need token counts
        (e.g. Anthropic's return tuple) can still access them.
        """
        usage = ResponseBuilder.extract_usage(response, provider)
        record_usage(usage.counted(), model=model)

        fire_event(
            LLMResponseEvent(
                provider=provider,
                model=model,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                total_tokens=usage.total_tokens,
                latency_ms=latency_ms,
                request_id=request_id,
            )
        )

        return usage

    # -- per-shape extractors ------------------------------------------------

    @staticmethod
    def batch_usage(usage: Any) -> UsageResult:
        """A batch line's usage, read as the vendor's online call reads its response's.

        A line holds the vendor's usage as a dict: Anthropic's is keyed ``input_tokens``,
        every other batch client's ``prompt_tokens``.
        """
        if not isinstance(usage, dict):
            return UsageResult()
        if "input_tokens" in usage or "output_tokens" in usage:
            return ResponseBuilder._anthropic_usage(usage)
        return ResponseBuilder._openai_compat_usage(usage)

    @staticmethod
    def _field(usage: Any, name: str) -> Any:
        return usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)

    @staticmethod
    def _count(value: Any) -> int:
        """A token count a vendor may leave out; anything that is not a count is 0."""
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    @staticmethod
    def _openai_compat_usage(usage: Any) -> UsageResult:
        """Counts from an OpenAI-shaped usage, an SDK object or a batch line's dict.

        ``prompt_tokens`` counts the whole prompt; ``prompt_tokens_details.cached_tokens``
        is the part of it read from the cache.
        """
        field = ResponseBuilder._field
        prompt_tokens = field(usage, "prompt_tokens") or 0
        completion_tokens = field(usage, "completion_tokens") or 0
        return UsageResult(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=field(usage, "total_tokens") or prompt_tokens + completion_tokens,
            cache_read_tokens=ResponseBuilder._count(
                field(field(usage, "prompt_tokens_details"), "cached_tokens")
            ),
        )

    @staticmethod
    def _anthropic_usage(usage: Any) -> UsageResult:
        """Counts from Anthropic's usage, an SDK object or a batch line's dict.

        ``input_tokens`` counts only the prompt after the last cache breakpoint; the
        tokens read from and written to the cache are the rest of the prompt.
        """
        field = ResponseBuilder._field
        cache_read = field(usage, "cache_read_input_tokens") or 0
        cache_creation = field(usage, "cache_creation_input_tokens") or 0
        input_tokens = (field(usage, "input_tokens") or 0) + cache_read + cache_creation
        output_tokens = field(usage, "output_tokens") or 0
        return UsageResult(
            prompt_tokens=input_tokens,
            completion_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            cache_read_tokens=cache_read,
            cache_creation_tokens=cache_creation,
        )

    @staticmethod
    def _extract_openai_compat(response: Any) -> UsageResult:
        """OpenAI / Groq: ``response.usage.prompt_tokens`` etc."""
        if response is None or not response.usage:
            return UsageResult()
        return ResponseBuilder._openai_compat_usage(response.usage)

    @staticmethod
    def _extract_anthropic(response: Any) -> UsageResult:
        """Anthropic: ``response.usage.input_tokens`` / ``.output_tokens`` and the cached
        tokens."""
        if response is None or not response.usage:
            return UsageResult()
        return ResponseBuilder._anthropic_usage(response.usage)

    @staticmethod
    def _extract_gemini(response: Any) -> UsageResult:
        """Gemini: ``response.usage_metadata.prompt_token_count`` etc.

        Thinking tokens are output: Gemini's total counts them, its candidates count does not.
        The prompt count includes the tokens read from cached content.
        """
        if not hasattr(response, "usage_metadata") or not response.usage_metadata:
            return UsageResult()
        usage = response.usage_metadata
        thoughts = getattr(usage, "thoughts_token_count", None) or 0
        return UsageResult(
            prompt_tokens=usage.prompt_token_count or 0,
            completion_tokens=(usage.candidates_token_count or 0) + thoughts,
            total_tokens=usage.total_token_count or 0,
            cache_read_tokens=ResponseBuilder._count(
                getattr(usage, "cached_content_token_count", None)
            ),
        )

    @staticmethod
    def _extract_cohere(response: Any) -> UsageResult:
        """Cohere: ``response.usage.tokens.input_tokens`` etc."""
        if not hasattr(response, "usage") or not response.usage:
            return UsageResult()
        if not hasattr(response.usage, "tokens") or not response.usage.tokens:
            return UsageResult()
        tokens = response.usage.tokens
        input_tokens = tokens.input_tokens or 0
        output_tokens = tokens.output_tokens or 0
        return UsageResult(
            prompt_tokens=input_tokens,
            completion_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
        )

    @staticmethod
    def _extract_ollama(response: Any) -> UsageResult:
        """Ollama: ``getattr(response, "prompt_eval_count")`` etc."""
        prompt_tokens = getattr(response, "prompt_eval_count", None) or 0
        completion_tokens = getattr(response, "eval_count", None) or 0
        return UsageResult(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )
