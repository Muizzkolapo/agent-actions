"""
Workflow format converter for expanding action-based configurations.

This module converts action-based workflow configurations into agent configurations,
handling loop expansion, template variables, and dependency mapping.

Implementation details are split across focused submodules:
- expander_validation: field and name validation
- expander_schema: schema processing and compilation
- expander_action_types: guard, tool, and HITL processing
- expander_merge: config merging and initialization
"""

import copy
import logging
from collections.abc import Mapping
from typing import Any

from agent_actions.config.schema import DefaultsConfig, dump_defaults, validate_version_block
from agent_actions.errors import ConfigValidationError
from agent_actions.llm.config.vendor import canonical_vendor
from agent_actions.llm.config.vendor_settings import (
    NO_SETTINGS,
    VendorSettings,
    apply_vendor_settings,
)
from agent_actions.llm.providers.tools.builtin import BUILTIN_KEY
from agent_actions.record.elsewhere import GATHERS_KEY, SENDS_ELSEWHERE_KEY
from agent_actions.utils.udf_management.checks import CHECK_TOOLS

from .config_fields import get_default, inherit_simple_fields
from .expander_action_types import (
    process_guard_config,
    process_hitl_action,
    process_tool_action,
)
from .expander_merge import (
    INHERITED_SUITE,
    action_vendor_params,
    adapt_inherited_expect,
    collect_judge_context_refs,
    inherited_context_scope,
    inherits_suite_without_model,
    initialize_optional_fields,
    layered_defaults,
    merge_compare,
    merge_expect,
    merge_failure_limit,
    observe_judge_context_refs,
    process_chunk_config,
)
from .expander_schema import (
    compile_output_schema,
    process_schema_config,
)
from .expander_validation import (
    fill_usual_api_key,
    inherited_routing_kind,
    resolved_granularity,
    spreads_output_flat,
    validate_action_name,
    validate_endpoint_action,
    validate_granularity_for_kind,
    validate_record_concurrency,
    validate_required_fields,
    validate_vendor_exists,
    validate_version_merge_output_namespaces,
)

logger = logging.getLogger(__name__)


class ActionExpander:
    """
    Converts action-based workflow configurations to agent configurations.

    Supports loop expansion for iterative action processing.
    """

    @staticmethod
    def _create_template_replacer(param_name: str, current_val, idx: int, values):
        """
        Create a template replacer function with captured loop variables.

        Args:
            param_name: Name of the loop parameter
            current_val: Current iteration value
            idx: Current index in the iteration
            values: List of all iteration values

        Returns:
            Template replacer function
        """

        def replacer(value):
            """Replace template variables in value."""
            if isinstance(value, str):
                result = value.replace(f"${{{param_name}}}", str(current_val))
                if idx > 0:
                    prev_value = values[idx - 1]
                    result = result.replace(f"${{{param_name}-1}}", str(prev_value))
                else:
                    result = result.replace(f"${{{param_name}-1}}", "")
                return result
            if isinstance(value, dict):
                return {
                    replacer(k) if isinstance(k, str) else k: replacer(v) for k, v in value.items()
                }
            if isinstance(value, list):
                return [replacer(item) for item in value]
            return value

        return replacer

    @staticmethod
    def _expand_versioned_action(
        action: dict[str, Any],
        version_config: dict[str, Any],
        defaults: dict[str, Any],
        vendors: Mapping[str, VendorSettings] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Expand a versioned action into multiple agent configurations.

        Args:
            action: Action configuration with versions
            version_config: Version configuration
            defaults: Default settings
            vendors: The project's `vendors:` settings, by vendor

        Returns:
            List of expanded agent configurations
        """
        agents: list[dict[str, Any]] = []
        # Validated here too: this is a second expansion, reached by callers that hand
        # over an unstripped block, and without it one block has two behaviours.
        validated = validate_version_block(version_config, action.get("name", "unknown"))
        param_name = validated.param
        version_range = validated.range

        range_values_list: list[int | str]
        if len(version_range) == 2:
            # A pair is a start and an end; the block's validator has already refused
            # a pair that is not integers.
            start, end = int(version_range[0]), int(version_range[1])
            range_values_list = list(range(start, end + 1))
        else:
            range_values_list = list(version_range)
        total_versions = len(range_values_list)

        for idx, i in enumerate(range_values_list):
            agent: dict[str, Any] = {}

            # Create template replacer with captured version variables
            template_replacer = ActionExpander._create_template_replacer(
                param_name, i, idx, range_values_list
            )

            agent["agent_type"] = f"{action.get('name', 'unknown')}_{i}"
            agent["name"] = f"{action.get('name')}_{i}"
            agent["is_versioned_agent"] = True
            agent["version_base_name"] = action.get("name", "unknown")

            # Compile version context for Jinja2 template rendering
            # This enables {{ i }}, {{ idx }}, {{ version.length }}, etc. in prompts
            version_context: dict[str, Any] = {
                "i": i,
                "idx": idx,
                "length": total_versions,
                "first": idx == 0,
                "last": idx == total_versions - 1,
            }
            # Add custom param name if different from default
            if param_name != "i":
                version_context[param_name] = i
            agent["_version_context"] = version_context

            # Create agent
            created_agent = ActionExpander._create_agent_from_action(
                action, defaults, agent, template_replacer, vendors
            )

            agents.append(created_agent)

        return agents

    @staticmethod
    def _create_agent_from_action(
        action: dict[str, Any],
        defaults: dict[str, Any],
        agent: dict[str, Any],
        template_replacer,
        vendors: Mapping[str, VendorSettings] | None = None,
    ) -> dict[str, Any]:
        """
        Create an agent configuration from an action.

        Args:
            action: Action configuration from new format
            defaults: Default settings
            agent: Pre-initialized agent dict with agent_type and name already set
            template_replacer: Function to replace template variables
            vendors: The project's `vendors:` settings, by vendor

        Returns:
            Completed agent configuration
        """
        # Inherit simple fields (includes is_operational from config)
        inherit_simple_fields(agent, action, defaults)
        for internal in ("_include", SENDS_ELSEWHERE_KEY, GATHERS_KEY, BUILTIN_KEY):
            if internal in action:
                agent[internal] = action[internal]

        # Decided once here; every later reader, here and at run time, reads kind alone.
        # A tool or HITL action routes to its own client whatever vendor it inherits.
        action_kind = inherited_routing_kind(action, defaults)
        agent["kind"] = action_kind
        if action_kind in {"tool", "hitl"}:
            agent["model_vendor"] = action_kind

        # Tool and HITL actions must always run online — they cannot be batched.
        # Only inherit run_mode from defaults for LLM actions; for tool/hitl, fall
        # back to the hardcoded default (online) unless the action explicitly overrides.
        if action_kind in {"tool", "hitl"} and action.get("run_mode") is None:
            agent["run_mode"] = get_default("run_mode")

        # Validate configuration
        agent["model_vendor"] = canonical_vendor(agent["model_vendor"])
        validate_vendor_exists(agent["model_vendor"], action.get("name", "unknown"))
        validate_endpoint_action(action, agent, action.get("name", "unknown"))
        validate_record_concurrency(action, agent, action_kind, action.get("name", "unknown"))
        settings = (vendors or {}).get(agent["model_vendor"], NO_SETTINGS)
        if action_kind not in {"tool", "hitl"}:
            apply_vendor_settings(agent, action, settings)
            fill_usual_api_key(agent, action.get("name", "unknown"))
            validate_required_fields(agent, action.get("name", "unknown"))

        # Process schema configuration
        process_schema_config(agent, action, template_replacer)

        # Process guard configuration
        process_guard_config(agent, action, defaults)

        # Process prompt
        prompt = action.get("prompt")
        agent["prompt"] = template_replacer(prompt) if prompt else None

        # Process tool actions
        process_tool_action(agent, action)
        if action_kind == "hitl":
            process_hitl_action(agent, action, defaults)

        # Compile YAML schema: to json_output_schema (all action types).
        # NOTE: Must run AFTER HITL schema injection above — compile_output_schema
        # skips when json_output_schema is already set, preserving the canonical HITL schema.
        compile_output_schema(agent, action)

        action_name = action.get("name", "?")
        granularity, file_default_set_aside = resolved_granularity(action_kind, action, defaults)
        if action_kind != "tool":
            validate_granularity_for_kind(action_kind, granularity, action_name)
        if file_default_set_aside:
            logger.warning(
                "Action '%s' is an LLM action, which runs per record: the "
                "'granularity: file' it inherits from defaults is not applied.",
                action_name,
            )
        if granularity:
            agent["granularity"] = (
                granularity.capitalize() if isinstance(granularity, str) else granularity
            )

        # Deep merge: action directives merge with defaults (not replace)
        context_scope = inherited_context_scope(action, defaults)
        if context_scope is not None:
            agent["context_scope"] = context_scope

        # Initialize dependencies from action if present, else empty list.
        # Run them through the version template_replacer so per-iteration
        # references like "refine_${i-1}" resolve at expansion time. Strings
        # whose substitution yields an empty stub (e.g. ${i-1} on iteration 1)
        # produce a value that compute_execution_levels filters out because
        # it is not in the workflow's execution_set.
        agent["dependencies"] = template_replacer(action.get("dependencies", []))

        # Process chunk configuration
        process_chunk_config(agent, action, defaults)

        # Initialize optional fields
        initialize_optional_fields(agent)

        # Per-action only: the workflow's own ``defaults`` block is not a field default.
        if action.get("defaults"):
            agent["defaults"] = copy.deepcopy(action["defaults"])

        # Process version consumption
        version_consumption = action.get("version_consumption")
        if version_consumption:
            agent["version_consumption_config"] = {
                "source": version_consumption.get("source"),
                "pattern": version_consumption.get("pattern", "merge"),
            }
        else:
            agent["version_consumption_config"] = None

        validate_version_merge_output_namespaces(agent, action.get("name", "unknown"))

        # The workflow's block under the action's, key by key: the repair policy
        # is set once for the workflow and the rules belong to each action.
        # ExpectConfig validated both shapes already, and AgentConfig
        # (extra="allow") preserves the result as-is.
        agent["expect"] = adapt_inherited_expect(
            merge_expect(defaults.get("expect"), action.get("expect")),
            action.get("expect"),
            agent,
        )
        if agent.get("kind") == "hitl" and action.get("expect") is not None:
            name = action.get("name", "unknown")
            raise ConfigValidationError(
                "expect",
                f"Action '{name}' stores what a person decides, and no rule judges that: remove "
                "its 'expect', or put it on the action before the review.",
                context={"action": name, "kind": "hitl"},
            )
        if spreads_output_flat(agent) and action.get("expect") is not None:
            name = action.get("name", "unknown")
            raise ConfigValidationError(
                "expect",
                f"Action '{name}' merges versions at 'granularity: file', so its output has no "
                "place of its own on the record for a verdict, and no rule can judge it: remove "
                "its 'expect', or put it on the next action.",
                context={"action": name, "granularity": "file"},
            )
        if (
            agent.get("terminal")
            or agent.get("kind") == "hitl"
            or spreads_output_flat(agent)
            or str(action.get("impl")).lower() in CHECK_TOOLS
        ):
            # A sink stores no output, a review stores the decision of a person, a check tool
            # writes fields of its own, and a file tool that merges versions has no place for
            # a verdict: there is nothing for a workflow-wide rule to judge.
            agent["expect"] = None
        elif inherits_suite_without_model(agent["expect"], action.get("expect"), agent):
            agent[INHERITED_SUITE] = True

        # Read only by agac traces --stats: not part of any edit hash, so it runs nothing again.
        compare = merge_compare(defaults.get("compare"), action.get("compare"))
        if compare is not None:
            agent["compare"] = compare

        # Read when the action ends: not part of any edit hash, so it runs nothing again.
        failure_limit = merge_failure_limit(
            defaults.get("failure_limit"), action.get("failure_limit")
        )
        if failure_limit is not None:
            agent["failure_limit"] = failure_limit

        # Left out when unset, so a project's default_agent_config value still applies.
        vendor_params = action_vendor_params(action, defaults, settings.vendor_params)
        if vendor_params is not None:
            agent["vendor_params"] = vendor_params

        # The action's inline list, or its resolved schema's rules. A named suite
        # loads from the project root, so ConfigManager observes its refs instead.
        observe_judge_context_refs(
            agent, collect_judge_context_refs(agent["expect"], agent.get("schema"))
        )

        return agent

    @staticmethod
    def defaults_for(action: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
        """*defaults* with the instance defaults of an included action over them."""
        instance = ActionExpander.include_defaults(action)
        return layered_defaults(defaults, instance) if instance else defaults

    @staticmethod
    def include_defaults(action: dict[str, Any]) -> dict[str, Any]:
        """The ``defaults:`` of the include that *action* comes from; empty when it has none."""
        origin = action.get("_include")
        instance = origin.get("defaults") if isinstance(origin, dict) else None
        return dump_defaults(DefaultsConfig.model_validate(instance)) if instance else {}

    @staticmethod
    def expand_actions_to_agents(action_config: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        """
        Convert action-based configuration to agent-based configuration with loop expansion.

        If actions were already expanded by the render/compile step (indicated by
        _version_context being present), this function skips re-expansion.

        Args:
            action_config: Configuration with actions that may contain loops

        Returns:
            Expanded agent configuration ready for execution (ActionConfigMap)
        """
        workflow_name = action_config.get("name", "workflow")
        actions = action_config.get("actions", [])
        defaults = action_config.get("defaults", {})
        vendors = action_config.get("vendors")

        # We no longer process 'plan' for dependencies.
        # Dependencies must be explicitly defined in the action config.

        agents: list[dict[str, Any]] = []
        for action in actions:
            validate_action_name(action.get("name"))
            action_defaults = ActionExpander.defaults_for(action, defaults)

            # Check if this action was already expanded by render step
            # Pre-expanded actions have _version_context set
            is_pre_expanded = "_version_context" in action

            version_config = action.get("versions")
            if version_config and not is_pre_expanded:
                # Expand versioned action into multiple agents (legacy path)
                version_agents = ActionExpander._expand_versioned_action(
                    action, version_config, action_defaults, vendors
                )
                agents.extend(version_agents)
            else:
                # Either non-versioned action OR pre-expanded versioned action
                agent: dict[str, Any] = {}
                agent["agent_type"] = action.get("name", "unknown")
                agent["name"] = action.get("name")

                # Preserve version context from render step if present
                if is_pre_expanded:
                    version_ctx = action["_version_context"]
                    agent["is_versioned_agent"] = True
                    agent["version_base_name"] = version_ctx.get("base_name", action.get("name"))
                    agent["_version_context"] = version_ctx

                created_agent = ActionExpander._create_agent_from_action(
                    action, action_defaults, agent, lambda x: x, vendors
                )
                agents.append(created_agent)

        return {workflow_name: agents}


__all__ = ["ActionExpander"]
