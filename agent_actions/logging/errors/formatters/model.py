"""Model validation error formatter."""

import re
from typing import Any

from ..docs_links import VENDOR_SUPPORT
from ..user_error import UserError
from .base import ErrorFormatter


class ModelErrorFormatter(ErrorFormatter):
    """Handles model validation errors."""

    def can_handle(self, exc: Exception, root: Exception, message: str) -> bool:
        if self._is_preflight_refusal(exc, root):
            return False
        message_lower = message.lower()
        model_patterns = [
            "unsupported model",
            "invalid model",
            "model not found",
            "model_not_found",
            "model_not_found_error",
            "not available in your region",
            "unknown model",
            "model unavailable",
            "model decommissioned",
        ]
        return any(pattern in message_lower for pattern in model_patterns)

    def format(
        self, exc: Exception, root: Exception, message: str, context: dict[str, Any]
    ) -> UserError:
        model = self._extract_model_name(message, context)
        provider = str(
            context.get("provider")
            or context.get("vendor")
            or self._guess_provider_from_model(model)
        )

        suggestions = self._get_model_suggestions(provider)

        fix_msg = "Update the 'model' field in your agent config"
        if suggestions:
            fix_msg += f" to one of: {', '.join(suggestions)}"

        return UserError(
            category="Model Error",
            title="Invalid model specified",
            details=f"Model '{model}' is not available for provider '{provider}'",
            fix=fix_msg,
            context={**context, "model": model, "provider": provider},
            docs_url=VENDOR_SUPPORT,
        )

    def _extract_model_name(self, message: str, context: dict) -> str:
        """Extract model name from error message or context."""
        match = re.search(r"['\"]([^'\"]+)['\"].*not supported", message)
        if match:
            return match.group(1)

        return str(context.get("model", "unknown"))

    def _guess_provider_from_model(self, model: str) -> str:
        """Guess provider from model name."""
        if "claude" in model.lower():
            return "anthropic"
        if "gpt" in model.lower():
            return "openai"
        if "gemini" in model.lower():
            return "gemini"
        return "unknown"

    def _get_model_suggestions(self, provider: str) -> list:
        """Get model suggestions for a provider."""
        suggestions = {
            "anthropic": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
            "openai": ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-luna"],
            "gemini": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        }
        return suggestions.get(provider, [])
