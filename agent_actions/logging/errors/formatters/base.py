"""Base error formatter interface for Strategy Pattern."""

from abc import ABC, abstractmethod
from typing import Any

from agent_actions.errors.preflight import PreFlightValidationError

from ..user_error import UserError


class ErrorFormatter(ABC):
    """Base error formatter strategy for a specific error category."""

    @abstractmethod
    def can_handle(self, exc: Exception, root: Exception, message: str) -> bool:
        """Return True if this formatter can handle the given error."""

    @abstractmethod
    def format(
        self, exc: Exception, root: Exception, message: str, context: dict[str, Any]
    ) -> UserError:
        """Format the error into a user-friendly UserError."""

    def _extract_provider_name(self, message: str, context: dict[str, Any]) -> str:
        """Extract provider name from error message or context, defaulting to 'API'."""
        message_lower = message.lower()

        if "anthropic" in message_lower:
            return "anthropic"
        if "openai" in message_lower:
            return "openai"
        if "gemini" in message_lower:
            return "gemini"
        if "cohere" in message_lower:
            return "cohere"

        return str(context.get("provider") or context.get("vendor") or "API")

    @staticmethod
    def _is_preflight_refusal(exc: Exception, root: Exception) -> bool:
        """A pre-flight refusal states its own problem and fix; no word match may claim it."""
        return isinstance(exc, PreFlightValidationError) or isinstance(
            root, PreFlightValidationError
        )

    @staticmethod
    def _workflow_and_action(context: dict[str, Any]) -> dict[str, Any]:
        """The workflow (``agent``), the action (``action_name``) and the branch an action
        comes from (``origin``) that the context names."""
        return {
            key: context[key]
            for key in ("agent", "action_name", "origin")
            if context.get(key) is not None and str(context[key]).strip()
        }

    @staticmethod
    def _hint_or(context: dict[str, Any], fallback: str) -> str:
        """The remedy the error itself carries, else the formatter's catch-all *fallback*."""
        hint = context.get("hint")
        return hint if isinstance(hint, str) and hint.strip() else fallback
