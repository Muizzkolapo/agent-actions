"""
Base client for agent-actions LLM invocation.

Provides common functionality for all LLM clients including API key management,
data redaction, and invocation dispatch to JSON or non-JSON modes.
"""

import logging
import os
import re
import threading
from abc import ABC, abstractmethod
from collections import OrderedDict
from typing import Any, ClassVar

from pydantic import SecretStr

from agent_actions.llm.providers.generation_params import VendorParamSpec
from agent_actions.utils.constants import API_KEY_KEY, JSON_MODE_KEY

logger = logging.getLogger(__name__)

# Cache SDK client instances by (class, api_key, constructor kwargs) to reuse
# connection pools. Two actions with the same key but different kwargs, such
# as base_url, must not share a client.
_client_cache: dict[tuple[type, str, tuple[tuple[str, Any], ...]], Any] = {}


def _hashable(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple(sorted((str(k), _hashable(v)) for k, v in value.items()))
    if isinstance(value, list | tuple):
        return tuple(_hashable(v) for v in value)
    return value


def get_or_create_client(cls: type, api_key: str | None, **kwargs: Any) -> Any:
    """Return a cached SDK client instance, creating one if needed.

    Keyed by class, key and every constructor kwarg, so two clients with different
    headers or URLs never share an instance.
    """
    cache_key = (cls, api_key or "", tuple(sorted((k, _hashable(v)) for k, v in kwargs.items())))
    client = _client_cache.get(cache_key)
    if client is None:
        client = cls(api_key=api_key, **kwargs)
        _client_cache[cache_key] = client
    return client


# The actions each run already warned of; past this many runs, the oldest is forgotten.
_MAX_RUNS = 16
_schema_warned: OrderedDict[str, set[str]] = OrderedDict()
_schema_warned_lock = threading.Lock()


def warn_schema_without_json_mode(agent_config: dict[str, Any]) -> None:
    """Warn, once per action in a run, that a compiled schema is not sent (json_mode is off).

    Every LLM call of the action reaches here; preflight already warns once per action.
    """
    from agent_actions.logging.core.manager import get_manager

    action_name = agent_config.get("agent_type", agent_config.get("name", "unknown"))
    # Each run sets a new correlation id when it starts, so each run warns again.
    run = str(get_manager().get_context("correlation_id") or "")
    with _schema_warned_lock:
        warned = _schema_warned.setdefault(run, set())
        _schema_warned.move_to_end(run)
        while len(_schema_warned) > _MAX_RUNS:
            _schema_warned.popitem(last=False)
        if action_name in warned:
            return
        warned.add(action_name)
    logger.warning(
        "json_mode=false but schema was compiled for action '%s'. "
        "The schema will not be sent to the LLM. "
        "Set json_mode=true to enable schema enforcement.",
        action_name,
    )


def api_key_env_name(api_key: SecretStr | str) -> str:
    """Return the env var name an ``api_key`` config value refers to.

    The value is always a name, never the key itself: ``NAME`` or ``${NAME}``.
    """
    name = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
    if name.startswith("${") and name.endswith("}"):
        return name[2:-1]
    return name


PASTED_KEY_PROBLEM = (
    "api_key does not hold the name of an environment variable. Its value can be a key, so it "
    "is not shown"
)
PASTED_KEY_FIX = (
    "Write the name of a variable in api_key, for example OPENAI_API_KEY, and set that variable "
    "to the key. If the key is in a file that you share, replace the key at the vendor."
)


def can_be_a_pasted_key(name: str) -> bool:
    """Whether *name*, read from ``api_key``, may be a key, which no message may print."""
    return name not in os.environ and not re.fullmatch(r"[A-Z_][A-Z0-9_]*|[a-z_]+", name)


class BaseClient(ABC):
    """Common functionality shared by LLM clients."""

    CAPABILITIES: ClassVar[dict[str, Any]] = {}  # Subclasses must override
    # The vendor's request keys a workflow's ``vendor_params`` may set; None takes none.
    VENDOR_PARAMS: ClassVar[VendorParamSpec | None] = None

    @staticmethod
    def redact_sensitive_data(
        data: Any,
        redact_keys: tuple = ("api_key", "key", "token", "password", "secret", "authorization"),
    ) -> Any:
        """
        Redact sensitive data from request/response for logging.

        Args:
            data: Data to redact (dict, list, or primitive)
            redact_keys: Tuple of key names to redact

        Returns:
            Redacted copy of data
        """
        if isinstance(data, dict):
            return {
                k: (
                    "[REDACTED]"
                    if any(key in k.lower() for key in redact_keys)
                    else BaseClient.redact_sensitive_data(v, redact_keys)
                )
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [BaseClient.redact_sensitive_data(item, redact_keys) for item in data]
        if isinstance(data, str):
            # Redact API key patterns (sk-*, anthropic-*, etc.)
            patterns = [
                (r"sk-[a-zA-Z0-9]{20,}", "sk-[REDACTED]"),
                (r"anthropic-[a-zA-Z0-9-]{20,}", "anthropic-[REDACTED]"),
                (r"AIza[a-zA-Z0-9_-]{35}", "AIza[REDACTED]"),  # Google API keys
            ]
            result = data
            for pattern, replacement in patterns:
                result = re.sub(pattern, replacement, result)
            return result
        return data

    @staticmethod
    def get_api_key(agent_config: dict[str, Any]) -> str | None:
        """
        Return the API key using the name specified in ``agent_config``.

        Treats ``agent_config["api_key"]`` as an **env var name** and resolves
        it via ``os.getenv``.  Used by online clients.  The batch-side
        counterpart is ``_resolve_api_key()`` in ``batch_client_factory.py``,
        which treats the value as a literal secret instead.

        Supports two formats:
        1. Environment variable interpolation: ${VAR_NAME}
        2. Direct environment variable name: VAR_NAME (legacy)

        Args:
            agent_config: Agent configuration dict containing api_key field

        Returns:
            The API key value from environment

        Raises:
            ConfigurationError: If api_key is not configured or environment variable doesn't exist
        """
        from agent_actions.errors import ConfigurationError

        key_name = agent_config.get(API_KEY_KEY)
        if isinstance(key_name, SecretStr):
            key_name = key_name.get_secret_value()
        if not key_name:
            raise ConfigurationError(
                "API key configuration is missing",
                context={
                    "action_name": agent_config["agent_type"],
                    "field": API_KEY_KEY,
                    "operation": "get_api_key",
                    "hint": "Add api_key to agent_actions.yml, workflow defaults, or "
                    "action config",
                },
            )
        env_var_name = api_key_env_name(key_name)
        if can_be_a_pasted_key(env_var_name):
            raise ConfigurationError(
                PASTED_KEY_PROBLEM,
                context={
                    "action_name": agent_config["agent_type"],
                    "field": API_KEY_KEY,
                    "operation": "get_api_key",
                    "hint": PASTED_KEY_FIX,
                },
            )
        if env_var_name not in os.environ:
            raise ConfigurationError(
                f"Environment variable '{env_var_name}' is not set",
                context={
                    "action_name": agent_config["agent_type"],
                    "env_var": env_var_name,
                    "config_value": key_name,
                    "operation": "get_api_key",
                    "hint": "Set the environment variable:\\n  export "
                    f"{env_var_name}=your-api-key",
                },
            )
        api_key = os.getenv(env_var_name)
        if not api_key:
            raise ConfigurationError(
                f"Environment variable '{env_var_name}' is set but empty",
                context={
                    "action_name": agent_config["agent_type"],
                    "env_var": env_var_name,
                    "config_value": key_name,
                    "operation": "get_api_key",
                    "hint": f"Provide a value: export {env_var_name}=your-api-key",
                },
            )
        return api_key

    @staticmethod
    @abstractmethod
    def call_json(
        api_key: str | None,
        agent_config: dict[str, Any],
        prompt_config: str,
        context_data: dict[str, Any],
        schema: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """
        Call vendor API in JSON mode with schema.

        Args:
            api_key: API key for vendor authentication
            agent_config: Agent configuration dict
            prompt_config: Formatted prompt string
            context_data: Context data for the prompt
            schema: Optional JSON schema for structured output

        Returns:
            List of response dicts
        """

    @staticmethod
    @abstractmethod
    def call_non_json(
        api_key: str | None,
        agent_config: dict[str, Any],
        prompt_config: str,
        context_data: dict[str, Any],
    ) -> list[dict[str, str]]:
        """
        Call vendor API in non-JSON mode.

        Args:
            api_key: API key for vendor authentication
            agent_config: Agent configuration dict
            prompt_config: Formatted prompt string
            context_data: Context data for the prompt

        Returns:
            List of response dicts
        """

    @classmethod
    def invoke(
        cls,
        agent_config: dict[str, Any],
        prompt_config: str,
        context_data: dict[str, Any],
        schema: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """Dispatch to JSON or non-JSON methods after loading the API key."""
        api_key: str | None = cls.get_api_key(agent_config)
        json_mode: bool = agent_config.get(JSON_MODE_KEY, True)
        if json_mode:
            return cls.call_json(api_key, agent_config, prompt_config, context_data, schema)
        if schema is not None:
            warn_schema_without_json_mode(agent_config)
        return cls.call_non_json(api_key, agent_config, prompt_config, context_data)
