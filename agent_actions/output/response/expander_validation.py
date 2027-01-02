"""Validation functions extracted from ActionExpander."""

from typing import Any

from agent_actions.config.types import RunMode
from agent_actions.errors import ConfigurationError, ConfigValidationError
from agent_actions.llm.config.endpoints import project_endpoint
from agent_actions.llm.config.vendor import api_key_env_var, vendor_names, vendor_needs_api_key
from agent_actions.llm.providers.capabilities import sends_to_base_url
from agent_actions.output.response.config_fields import get_default
from agent_actions.utils.constants import (
    HITL_FILE_GRANULARITY_ERROR,
    LLM_FILE_GRANULARITY_ERROR,
    RESERVED_AGENT_NAMES,
    RUNTIME_BUS_NAMESPACES,
)


def _token(value: Any) -> str:
    return str(getattr(value, "value", value) or "").lower()


def is_file_granularity(granularity: Any) -> bool:
    return _token(granularity) == "file"


def routing_kind(agent: dict[str, Any]) -> str:
    """What the action is: ``"hitl"``, ``"tool"`` or ``"llm"``, from ``kind`` or ``model_vendor``.

    The expander writes the answer to ``kind`` once, so a loaded config is read by its
    ``kind`` alone; only a reader of the raw YAML calls this. ``kind`` is inherited from
    ``defaults:`` like any other field. Both names are matched case-blind.
    """
    named = {_token(agent.get("kind")), _token(agent.get("model_vendor"))}
    if "hitl" in named:
        return "hitl"
    if "tool" in named:
        return "tool"
    return "llm"


def inherited_routing_kind(action: dict[str, Any], defaults: dict[str, Any]) -> str:
    """The ``routing_kind`` of *action* once it inherits ``kind`` and ``model_vendor``."""
    return routing_kind(
        {
            key: action.get(key, defaults.get(key, get_default(key)))
            for key in ("kind", "model_vendor")
        }
    )


def resolved_granularity(
    kind: str, action: dict[str, Any], defaults: dict[str, Any]
) -> tuple[Any, bool]:
    """The granularity an action of *kind* runs at, and whether a FILE default was set aside.

    A HITL review sees the whole file, so it defaults to FILE. An LLM action runs per
    record, so a FILE default, which is written for the workflow's tools, does not apply.
    """
    if kind == "hitl":
        return action.get("granularity", "file"), False
    if kind == "tool":
        return action.get(
            "granularity", defaults.get("granularity", get_default("granularity"))
        ), False
    if action.get("granularity") is not None:
        return action["granularity"], False
    inherited = defaults.get("granularity", get_default("granularity"))
    if is_file_granularity(inherited):
        return get_default("granularity"), True
    return inherited, False


def validate_granularity_for_kind(kind: str, granularity: Any, action_name: str) -> None:
    """Refuse a granularity an action sets that the runtime cannot run it at.

    ``kind`` is the action's ``routing_kind``.
    """
    if kind == "hitl":
        if _token(granularity) == "record":
            raise ConfigurationError(
                HITL_FILE_GRANULARITY_ERROR, context={"agent_name": action_name}
            )
    elif kind == "llm" and is_file_granularity(granularity):
        raise ConfigurationError(LLM_FILE_GRANULARITY_ERROR, context={"agent_name": action_name})


def validate_vendor_exists(vendor: str | None, action_name: str) -> None:
    """
    Validate vendor is a known/supported vendor.

    Args:
        vendor: Vendor name to validate
        action_name: Name of action for error context

    Raises:
        ConfigValidationError: If vendor is unknown
    """
    if not vendor:
        return
    valid_vendors = vendor_names()
    if vendor not in valid_vendors:
        raise ConfigValidationError(
            "model_vendor",
            f"Unknown vendor '{vendor}'",
            context={
                "action": action_name,
                "vendor": vendor,
                "supported_vendors": valid_vendors,
                "hint": f"Valid vendors: {', '.join(valid_vendors)}",
            },
        )


def validate_action_name(action_name: str | None) -> None:
    """Validate action name is not reserved."""
    if not action_name or not isinstance(action_name, str):
        raise ConfigValidationError(
            "name",
            "Action name must be a non-empty string",
            context={"action_name": action_name, "operation": "expand_actions_to_agents"},
        )

    normalized = action_name.strip().lower()
    if normalized in RESERVED_AGENT_NAMES:
        raise ConfigValidationError(
            "name",
            f"Reserved action name '{action_name}' cannot be used",
            context={
                "action_name": action_name,
                "reserved_names": sorted(RESERVED_AGENT_NAMES),
                "operation": "expand_actions_to_agents",
                "hint": "Rename the action to avoid reserved namespaces.",
            },
        )


def fill_usual_api_key(agent: dict[str, Any], action_name: str) -> None:
    """Name the usual variable of the vendor's key on an LLM action with no ``api_key``.

    Refused when the action sends to a ``base_url``: the vendor's key would go to that server.
    """
    vendor = str(agent.get("model_vendor") or "")
    if agent.get("api_key") or not vendor or not vendor_needs_api_key(vendor):
        return
    if agent.get("base_url") and sends_to_base_url(vendor):
        raise ConfigValidationError(
            "api_key",
            # The URL is not named: it can hold a password.
            f"Action '{action_name}': vendor '{vendor}' sends its requests to the server at "
            "base_url, and no api_key is written for that server",
            context={
                "action": action_name,
                "vendor": vendor,
                "hint": (
                    f"Write api_key on action '{action_name}': the name of the environment "
                    "variable that holds the key of that server."
                ),
            },
        )
    agent["api_key"] = api_key_env_var(vendor)


def validate_required_fields(agent: dict[str, Any], action_name: str) -> None:
    """
    Validate that required configuration fields are present after hierarchy resolution.

    This validation ensures that essential fields (vendor, model, api_key) are defined
    at least once across the 3-level hierarchy (project -> workflow -> action).

    Args:
        agent: Agent configuration dict after hierarchy resolution
        action_name: Name of the action being validated (for error messages)

    Raises:
        ConfigValidationError: If any required field is missing
    """
    vendor = str(agent.get("model_vendor") or "")
    required_fields = {
        "model_vendor": vendor,
        "model_name": agent.get("model_name"),
        "api_key": agent.get("api_key"),
    }
    if not vendor or not vendor_needs_api_key(vendor):
        del required_fields["api_key"]
    missing_fields = [field for field, value in required_fields.items() if not value]
    if missing_fields:
        field_display_names = {
            "model_vendor": "model_vendor",
            "model_name": "model_name",
            "api_key": "api_key",
        }
        missing_display = [field_display_names.get(f, f) for f in missing_fields]
        raise ConfigValidationError(
            config_key=", ".join(missing_fields),
            reason="Required configuration fields are missing after hierarchy resolution",
            context={
                "action_name": action_name,
                "model_vendor": vendor or None,
                "missing_fields": missing_fields,
                "missing_display": missing_display,
                "operation": "expand_actions_to_agents",
                "hint": (
                    "Add missing fields to agent_actions.yml (project-level), "
                    "workflow defaults, or action config"
                ),
            },
        )


def validate_endpoint_action(
    action: dict[str, Any], agent: dict[str, Any], action_name: str
) -> None:
    """Refuse api_key or base_url written on an action that names a declared endpoint.

    The action as written is checked, not the merged agent: a value inherited from the
    workflow or project defaults is ignored for an endpoint, not refused.
    """
    vendor = str(agent.get("model_vendor") or "")
    if project_endpoint(vendor) is None:
        return
    sources = {
        "api_key": ("credential", f"endpoints.{vendor}.auth"),
        "base_url": ("URL", f"endpoints.{vendor}.url"),
    }
    for key, (what, source) in sources.items():
        if key in action:
            raise ConfigValidationError(
                key,
                f"Action '{action_name}': endpoint '{vendor}' takes its {what} from {source}; "
                f"remove {key} from the action",
                context={"action": action_name, "vendor": vendor},
            )


_ONE_RECORD_AT_A_TIME = {
    "tool": "a tool action runs its records one at a time",
    "hitl": "a hitl action reviews its records together",
}

# Vendors with no batch API: their batch is a loop in this process, with its own worker setting.
_BATCHES_IN_THIS_PROCESS = frozenset({"ollama_local", "ollama_cloud"})


def validate_record_concurrency(
    action: dict[str, Any], agent: dict[str, Any], kind: str, action_name: str
) -> None:
    """Refuse record_concurrency written on an action that cannot run records concurrently.

    The action as written is checked: a value inherited from defaults is ignored by a tool,
    hitl or batch action, not refused. ``kind`` is the action's ``routing_kind``.
    """
    if "record_concurrency" not in action:
        return
    reason = _ONE_RECORD_AT_A_TIME.get(kind)
    remedy = f"Remove record_concurrency from '{action_name}'"
    if reason is None and agent.get("run_mode") == RunMode.BATCH:
        reason = "a batch action's records run at the provider"
        if str(agent.get("model_vendor") or "").lower() in _BATCHES_IN_THIS_PROCESS:
            reason = (
                "an Ollama batch action sends its records from this process, "
                "batch_max_workers at a time"
            )
            remedy += ", and set batch_max_workers on it to send more than one record at a time"
    if reason is None:
        return
    raise ConfigValidationError(
        "record_concurrency",
        f"Action '{action_name}' sets record_concurrency, but {reason}.\n{remedy}.",
        context={"action": action_name, "kind": kind},
    )


def _declared_output_fields(agent: dict[str, Any]) -> set[str]:
    """Field names an action's output schema declares, across the shapes one arrives in.

    Rendering inlines a schema named by file before expansion, so a declared schema is
    readable here whichever way the author wrote it. Nothing is declared when the action
    has no schema at all, and the framework validates no output in that case either.
    """
    names: set[str] = set()
    for source in (agent.get("schema"), agent.get("json_output_schema")):
        if not isinstance(source, dict):
            continue
        fields = source.get("fields")
        if isinstance(fields, list):
            names |= {
                str(name)
                for entry in fields
                if isinstance(entry, dict) and (name := entry.get("id") or entry.get("name"))
            }
            continue
        properties = source.get("properties")
        if isinstance(properties, dict):
            names |= {str(key) for key in properties}
            continue
        # Shorthand: {field_name: type}. Every value is a type string.
        if all(isinstance(value, str) for value in source.values()):
            names |= {str(key) for key in source}
    return names


def spreads_output_flat(agent: dict[str, Any]) -> bool:
    """Whether *agent*'s output is spread over record content, with no namespace of its own."""
    granularity = str(agent.get("granularity") or get_default("granularity")).lower()
    return bool(
        granularity == "file"
        and agent.get("kind") == "tool"
        and agent.get("version_consumption_config")
    )


def validate_version_merge_output_namespaces(agent: dict[str, Any], action_name: str) -> None:
    """Refuse a FILE-granularity version-merge tool declaring a framework namespace's name.

    Only that action spreads its output flat over record content, making its fields
    content's own top-level keys, so a field named for a framework namespace replaces it —
    and for ``source`` the record keeps nothing a later action can resolve the document
    from. A record-granularity action nests, so the same field collides with nothing.
    """
    if not spreads_output_flat(agent):
        return
    taken = sorted(_declared_output_fields(agent) & RUNTIME_BUS_NAMESPACES)
    if not taken:
        return
    raise ConfigValidationError(
        "schema",
        f"Version-merge tool '{action_name}' declares output field(s) "
        f"{', '.join(repr(name) for name in taken)} naming a framework namespace",
        context={
            "action": action_name,
            "fields": taken,
            "framework_namespaces": sorted(RUNTIME_BUS_NAMESPACES),
            "operation": "expand_actions_to_agents",
            "hint": (
                "A version-merge tool's output is spread flat over record content, so "
                "these fields would replace the namespaces of the same name. Rename "
                f"{'them' if len(taken) > 1 else 'it'} in the action's schema."
            ),
        },
    )
