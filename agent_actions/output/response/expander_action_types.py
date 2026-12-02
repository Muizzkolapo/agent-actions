"""Action-type processing functions extracted from ActionExpander."""

import copy
import logging
from typing import Any

from agent_actions.errors import ConfigurationError, ConfigValidationError
from agent_actions.guards import GuardBehavior, GuardParser, parse_guard_config
from agent_actions.output.response.expander_merge import inherited_context_scope
from agent_actions.utils.constants import (
    HITL_OUTPUT_JSON_SCHEMA,
    HITL_OUTPUT_SCHEMA,
)
from agent_actions.utils.udf_management.checks import CHECK_OUTPUT_FIELDS, CHECK_TOOLS

logger = logging.getLogger(__name__)


def process_guard_config(
    agent: dict[str, Any], action: dict[str, Any], defaults: dict[str, Any] | None = None
) -> None:
    """Process guard configuration for an agent."""
    if not action.get("guard"):
        return
    guard_timeout = defaults.get("guard_timeout") if defaults else None

    guard_data = action["guard"]
    if isinstance(guard_data, str):
        guard_expr = GuardParser.parse(guard_data)
        if guard_expr.type.value == "udf":
            agent["conditional_clause"] = guard_expr.expression
            agent["conditional_clause_passthrough_on_error"] = True
        else:
            agent["guard"] = {"clause": guard_expr.expression}
            if guard_timeout is not None:
                agent["guard"]["timeout"] = guard_timeout
    else:
        guard_config = parse_guard_config(guard_data)
        if guard_config.is_udf_condition():
            if guard_config.on_false == GuardBehavior.FILTER:
                action_name = action.get("name", "unknown")
                raise ConfigurationError(
                    "UDF conditions cannot use 'filter' behavior. "
                    "UDF conditions only support 'skip' behavior",
                    context={
                        "action_name": action_name,
                        "guard_behavior": "filter",
                        "operation": "expand_actions_to_agents",
                    },
                )
            agent["conditional_clause"] = guard_config.get_condition_expression()
            agent["conditional_clause_passthrough_on_error"] = guard_config.passthrough_on_error
        else:
            agent["guard"] = {
                "clause": guard_config.get_condition_expression(),
                "behavior": guard_config.on_false.value,
                "passthrough_on_error": guard_config.passthrough_on_error,
            }
            timeout = guard_config.timeout if guard_config.timeout is not None else guard_timeout
            if timeout is not None:
                agent["guard"]["timeout"] = timeout


def process_tool_action(agent: dict[str, Any], action: dict[str, Any]) -> None:
    """Process tool-specific action configuration; ``kind`` is already set from either spelling."""
    if agent.get("kind") != "tool":
        for key in ("args", "terminal"):
            if action.get(key) not in (None, False):
                name = action.get("name", "unknown")
                raise ConfigValidationError(
                    key,
                    f"Action '{name}' sets '{key}', which only a tool action takes "
                    f"(kind: tool, impl: <function>). Remove '{key}'.",
                    context={"action": name, "kind": agent.get("kind")},
                )
        return

    if not action.get("impl"):
        raise ConfigValidationError(
            "impl",
            "Tool actions must specify 'impl' field",
            context={
                "action": action.get("name", "unknown"),
                "kind": "tool",
                "hint": "Add 'impl: module.function_name' to your tool action",
            },
        )
    agent["model_vendor"] = "tool"
    agent["model_name"] = action.get("impl", action.get("name"))
    if action.get("args") is not None:
        agent["args"] = copy.deepcopy(action["args"])
    if action.get("terminal"):
        name = action.get("name", "unknown")
        for key in ("schema", "expect"):
            if action.get(key) is not None:
                raise ConfigValidationError(
                    key,
                    f"Action '{name}' is terminal, so it stores no output: remove its '{key}'.",
                    context={"action": name, "kind": "tool"},
                )
        scope = action.get("context_scope")
        if isinstance(scope, dict) and scope.get("passthrough"):
            raise ConfigValidationError(
                "context_scope",
                f"Action '{name}' is terminal, so it passes on no output: remove its passthrough.",
                context={"action": name, "kind": "tool"},
            )
        agent["terminal"] = True
        return

    if str(action.get("impl")).lower() in CHECK_TOOLS:
        name = action.get("name", "unknown")
        for key in ("schema", "expect", "terminal", "version_consumption"):
            if action.get(key) not in (None, False):
                raise ConfigValidationError(
                    key,
                    f"Action '{name}' runs the check tool '{action['impl']}', which writes "
                    f"its own output ({', '.join(f['id'] for f in CHECK_OUTPUT_FIELDS)}): "
                    f"remove its '{key}'.",
                    context={"action": name, "kind": "tool"},
                )
        agent["schema"] = {"name": f"{name}_check", "fields": copy.deepcopy(CHECK_OUTPUT_FIELDS)}
        return

    # Tool actions MUST declare an output schema.
    # Ordering: runs BEFORE compile_output_schema (which populates
    # json_output_schema from schema:). Reads from the raw action dict.
    if not agent.get("json_output_schema") and not action.get("schema"):
        action_name = action.get("name", "unknown")
        raise ConfigValidationError(
            "schema",
            f"Tool action '{action_name}' has no output schema",
            context={
                "action": action_name,
                "kind": "tool",
                "hint": "Add schema: in YAML to declare the tool's output fields.",
            },
        )


def _refuse_unobserved_render_fields(
    action: dict[str, Any], hitl_config: dict[str, Any], defaults: dict[str, Any]
) -> None:
    """Refuse a ``render_fields`` name that matches no field the review shows.

    A name is an observe reference (``write.question``), its field name (``question``), or a
    field of an action the review observes whole (``write.x`` under ``write.*``). A versioned
    action is named by its base name, as in ``observe``. The scope
    is the one the action gets, ``defaults:`` included; with no ``observe`` the review shows
    every field, so any name may match.
    """
    render_fields = hitl_config.get("render_fields")
    if not isinstance(render_fields, dict) or not render_fields:
        return
    scope = inherited_context_scope(action, defaults)
    observe = scope.get("observe") if isinstance(scope, dict) else None
    refs = [ref for ref in observe or [] if isinstance(ref, str)]
    if not refs:
        return
    whole = {ref[: -len(".*")] for ref in refs if ref.endswith(".*")}
    names = {ref.split(".", 1)[-1] for ref in refs if not ref.endswith(".*")}
    for name in render_fields:
        root, dot, _ = name.partition(".")
        if dot and (name in refs or root in whole):
            continue
        if not dot and (name in names or whole):
            continue  # A field of an action observed whole; its names are known at run time.
        raise ConfigurationError(
            f"HITL action '{action.get('name', '?')}': render_fields names '{name}', which it "
            f"does not observe. It observes: {', '.join(refs) or 'nothing'}.",
            context={"action": action.get("name"), "render_field": name},
        )


def process_hitl_action(
    agent: dict[str, Any], action: dict[str, Any], defaults: dict[str, Any]
) -> None:
    """Process HITL-specific action configuration.

    Validates the hitl config block, applies workflow-level timeout defaults,
    and injects the canonical HITL output schema.
    """
    hitl_config = action.get("hitl")
    if not hitl_config or not isinstance(hitl_config, dict):
        raise ConfigurationError(
            f"HITL action '{action.get('name', '?')}' requires a 'hitl' configuration block",
            context={"action": action.get("name")},
        )
    if not hitl_config.get("instructions"):
        raise ConfigurationError(
            f"HITL action '{action.get('name', '?')}' requires 'instructions' in hitl config",
            context={"action": action.get("name")},
        )
    _refuse_unobserved_render_fields(action, hitl_config, defaults)
    agent["hitl"] = dict(hitl_config)
    # Apply workflow-level default timeout if action doesn't specify one
    hitl_timeout_default = defaults.get("hitl_timeout")
    if "timeout" not in hitl_config and hitl_timeout_default is not None:
        if (
            not isinstance(hitl_timeout_default, int)
            or isinstance(hitl_timeout_default, bool)
            or not (5 <= hitl_timeout_default <= 3600)
        ):
            raise ConfigurationError(
                f"defaults.hitl_timeout must be an integer between 5 and 3600, "
                f"got {hitl_timeout_default!r}",
                context={"hitl_timeout": hitl_timeout_default},
            )
        agent["hitl"]["timeout"] = hitl_timeout_default
    agent["output_schema"] = HITL_OUTPUT_SCHEMA
    agent["json_output_schema"] = HITL_OUTPUT_JSON_SCHEMA
