"""
Centralized config field definitions for ActionExpander.
"""

import copy
from typing import Any

from agent_actions.config.types import RunMode
from agent_actions.utils.constants import DEFAULT_ACTION_KIND

# Simple config fields that follow standard inheritance pattern
# Format: 'field_name': default_value
#
# None = required field (no default)
# True/False = boolean defaults
# 0 = numeric defaults
# 'string' = string defaults
SIMPLE_CONFIG_FIELDS = {
    # Required model configuration (no defaults - must be provided)
    "model_vendor": None,
    "model_name": None,
    "api_key": None,
    "base_url": None,  # Optional: base URL for vendors like Ollama
    # Action type
    "kind": DEFAULT_ACTION_KIND,  # Default: 'llm' (LLM action). Use 'tool' for UDF actions.
    # Execution settings
    "run_mode": RunMode.ONLINE,  # Default: online mode
    # Default: record-level processing. Use 'file' for batch processing (tool only).
    "granularity": "record",
    "is_operational": True,  # Default: enabled
    "on_empty": "warn",  # Default: an empty answer fails its record; also 'error' or 'skip'
    # LLM configuration
    "json_mode": True,  # Default: True (JSON-based system)
    "prompt_debug": False,  # Default: False (no debug output)
    "output_field": "raw_response",  # Default: 'raw_response' (for non-JSON vendors like Ollama)
    "context_block": "auto",  # Default: observed fields the prompt prints are not sent again
    # Generation parameters (provider-agnostic; mapped to vendor-specific keys in each client)
    "temperature": None,  # Default: None (use provider default)
    "max_tokens": None,  # Default: None (use provider default)
    "top_p": None,  # Default: None (use provider default)
    "top_k": None,  # Default: None (every vendor except OpenAI and Groq)
    "frequency_penalty": None,  # Default: None (OpenAI, Groq, Cohere and Ollama)
    "presence_penalty": None,  # Default: None (OpenAI, Groq, Cohere and Ollama)
    "seed": None,  # Default: None (every vendor except Anthropic)
    "reasoning": None,  # Default: None (the model's own default)
    "stop": None,  # Default: None (no stop sequences)
    # Retry configuration (transport-layer failure handling)
    "retry": None,  # Default: None (retry disabled unless configured)
    "request_timeout": None,  # Default: None (the provider client applies the default timeout)
    "record_concurrency": None,  # Default: None (one online LLM record at a time)
    "context_window": None,  # Default: None (the model table, else 128,000 tokens)
    # Runtime-consumed fields (providers and managers read these from agent dict)
    "enable_prompt_caching": None,
    # Chunking defaults (used by expander_merge, initial_pipeline)
    "chunk_size": 300,
    "chunk_overlap": 10,
    "tokenizer_model": "cl100k_base",
    "split_method": "tiktoken",
    # Limit controls (None = unlimited)
    "record_limit": None,
    "file_limit": None,
    # Batch concurrency (Ollama only; None = use env var or default)
    "batch_max_workers": None,
}


def get_default(field: str) -> Any:
    """Return the canonical default value for a config field.

    This is the single source of truth for all config defaults.
    Use this instead of hardcoding fallback values in .get() calls.

    Args:
        field: Config field name (must exist in SIMPLE_CONFIG_FIELDS).

    Returns:
        The default value for the field.

    Raises:
        KeyError: If the field is not defined in SIMPLE_CONFIG_FIELDS.
    """
    try:
        return SIMPLE_CONFIG_FIELDS[field]
    except KeyError:
        raise KeyError(
            f"Unknown config field: {field!r}. "
            f"Valid fields: {', '.join(sorted(SIMPLE_CONFIG_FIELDS))}"
        ) from None


def inherit_simple_fields(
    agent: dict[str, Any], action: dict[str, Any], defaults: dict[str, Any]
) -> None:
    """
    Automatically inherit simple config fields from action/defaults.

    Inheritance priority:
        1. Action-level value (highest priority)
        2. Defaults-level value
        3. Hardcoded default from SIMPLE_CONFIG_FIELDS (lowest priority)

    Args:
        agent: Agent config dict to populate (modified in-place)
        action: Action config from YAML
        defaults: Default config from YAML

    Example:
        action = {'model_vendor': 'anthropic', 'json_mode': True}
        defaults = {'model_vendor': 'openai', 'model_name': 'gpt-6-luna'}
        agent = {}

        inherit_simple_fields(agent, action, defaults)

        Result:
            agent = {
                'model_vendor': 'anthropic',  # From action (overrides defaults)
                'model_name': 'gpt-6-luna',   # From defaults (not in action)
                'api_key': None,              # From hardcoded default
                'run_mode': 'online',         # From hardcoded default
                'is_operational': True,       # From hardcoded default
                'json_mode': True,            # From action (overrides default)
                'prompt_debug': False,        # From hardcoded default
            }
    """
    for field, default_value in SIMPLE_CONFIG_FIELDS.items():
        # Standard inheritance: action > defaults > hardcoded default
        value = action.get(field, defaults.get(field, default_value))
        # Coerce raw YAML strings to RunMode (fires _missing_() for case-insensitive match)
        if field == "run_mode" and isinstance(value, str) and not isinstance(value, RunMode):
            value = RunMode(value)
        # Deep-copy mutable values to prevent cross-agent state leakage
        if isinstance(value, list | dict):
            value = copy.deepcopy(value)
        agent[field] = value


__all__ = ["SIMPLE_CONFIG_FIELDS", "get_default", "inherit_simple_fields"]
