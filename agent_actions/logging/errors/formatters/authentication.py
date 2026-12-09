"""Authentication error formatter."""

import re
from typing import Any

from agent_actions.errors import AgentActionsError, ExternalServiceError, RunInProgressError

from ..docs_links import PROVIDER_CONFIGURATION
from ..user_error import UserError
from .base import ErrorFormatter

# 401 or 403 as an HTTP status: after a word that names one ("HTTP 401", "status code
# 403", "Error code: 401"), or before its reason phrase ("401 Unauthorized"). A count, a
# line number, a pid or the digits inside an id or a decimal are not a status.
_STATUS_CODE = re.compile(
    r"""(?<![a-z])(?:http(?:/[\d.]+)?|status(?:[ _]code)?|code|error)[\s:=#'"(\[]*
        (?:401|403)(?![\w.-])
      | (?<![\w.-])(?:401|403)\s+(?:unauthorized|forbidden)""",
    re.IGNORECASE | re.VERBOSE,
)


class AuthenticationErrorFormatter(ErrorFormatter):
    """Handles authentication errors."""

    def can_handle(self, exc: Exception, root: Exception, message: str) -> bool:
        if isinstance(exc, PermissionError) or isinstance(root, PermissionError):
            return False

        exc_names = [type(exc).__name__, type(root).__name__]

        if any("Auth" in name for name in exc_names):
            return True
        if self._is_preflight_refusal(exc, root):
            return False

        # A held run lock names the holder's pid, and a pid can hold "401" or "403".
        if isinstance(exc, RunInProgressError) or isinstance(root, RunInProgressError):
            return False

        message_lower = message.lower()
        auth_patterns = [
            "api key",
            "authentication",
            "unauthorized",
            "invalid key",
            "permission denied",
        ]
        if any(pattern in message_lower for pattern in auth_patterns):
            return True
        # An error of the framework's own that no provider call caused holds no HTTP
        # status, whatever numbers its message names.
        if isinstance(root, AgentActionsError) and not isinstance(root, ExternalServiceError):
            return False
        return _STATUS_CODE.search(message) is not None

    def format(
        self, exc: Exception, root: Exception, message: str, context: dict[str, Any]
    ) -> UserError:
        provider = self._extract_provider_name(message, context)

        if provider == "anthropic":
            env_var = "ANTHROPIC_API_KEY"
            console_url = "https://console.anthropic.com"
        elif provider == "openai":
            env_var = "OPENAI_API_KEY"
            console_url = "https://platform.openai.com"
        else:
            env_var = "API_KEY"
            console_url = "your provider's console"

        fix_msg = f"1. Get your API key from {console_url}\n"
        fix_msg += f"     2. Set environment variable: export {env_var}=your-key\n"
        fix_msg += f"     3. Or add to .env file: {env_var}=your-key"

        return UserError(
            category="Authentication Error",
            title=f"Invalid {provider.title()} API key",
            details="Your API key is invalid, expired, or not set",
            fix=fix_msg,
            context=context,
            docs_url=PROVIDER_CONFIGURATION,
        )
