"""Workflow YAML parser for documentation generation."""

import logging
from pathlib import Path
from typing import Any

import click
import yaml

from agent_actions.config.includes import (
    action_defaults,
    expand_includes,
    has_include,
    has_written_origin,
)
from agent_actions.config.mcp_actions import MCP_KIND, is_mcp_action
from agent_actions.config.path_config import resolve_project_root
from agent_actions.config.paths import PathType
from agent_actions.config.routes import has_route_or_join
from agent_actions.config.schema import (
    ActionKind,
    validate_version_block,
    version_values,
    version_variant_names,
)
from agent_actions.config.schema_field import field_is_required, top_level_required_ids
from agent_actions.errors import ConfigurationError
from agent_actions.errors.base import AgentActionsError
from agent_actions.input.context.normalizer import (
    DIRECTIVE_REGISTRY,
    OPTIONAL_DIRECTIVE,
    normalize_context_scope,
)
from agent_actions.output.response.expander_merge import inherited_context_scope
from agent_actions.output.response.expander_validation import inherited_routing_kind
from agent_actions.output.response.loader import SchemaLoader
from agent_actions.prompt.render_workflow import (
    _apply_version_template,
    render_pipeline_with_templates,
)
from agent_actions.utils.constants import DEFAULT_ACTION_KIND
from agent_actions.utils.schema_utils import is_compiled_schema

logger = logging.getLogger(__name__)


def extract_fields_for_docs(raw_schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized field list from raw schema for documentation.

    Handles unified format, array schema, and object schema formats.
    """
    fields = []

    # Format 1: Custom 'fields' array
    if "fields" in raw_schema and isinstance(raw_schema["fields"], list):
        required_by_default = raw_schema.get("required_by_default", False)
        top_level_required = top_level_required_ids(raw_schema)
        for field_def in raw_schema["fields"]:
            # Handle nested array with items.properties
            if (
                field_def.get("type") == "array"
                and "items" in field_def
                and "properties" in field_def["items"]
            ):
                items = field_def["items"]
                required_fields = items.get("required", [])
                for prop_name, prop_def in items["properties"].items():
                    fields.append(
                        {
                            "name": prop_name,
                            "type": prop_def.get("type", "unknown"),
                            "description": prop_def.get("description", ""),
                            "required": prop_name in required_fields,
                        }
                    )
            # Simple field: {id, type, description}
            elif "id" in field_def:
                fields.append(
                    {
                        "name": field_def["id"],
                        "type": field_def.get("type", "unknown"),
                        "description": field_def.get("description", ""),
                        "required": field_is_required(
                            field_def, required_by_default, top_level_required
                        ),
                    }
                )

    # Format 2: Array schema with items.properties
    elif raw_schema.get("type") == "array" and "items" in raw_schema:
        properties = raw_schema.get("items", {}).get("properties", {})
        required_fields = raw_schema.get("items", {}).get("required", [])
        for field_name, field_info in properties.items():
            fields.append(
                {
                    "name": field_name,
                    "type": field_info.get("type", "unknown"),
                    "description": field_info.get("description", ""),
                    "required": field_name in required_fields,
                }
            )

    # Format 3: Object schema with properties
    elif raw_schema.get("type") == "object" and "properties" in raw_schema:
        properties = raw_schema.get("properties", {})
        required_fields = raw_schema.get("required", [])
        for field_name, field_info in properties.items():
            fields.append(
                {
                    "name": field_name,
                    "type": field_info.get("type", "unknown"),
                    "description": field_info.get("description", ""),
                    "required": field_name in required_fields,
                }
            )

    return fields


def _normalise_known_directives(
    scope: dict[str, Any], version_base_map: dict[str, list[str]]
) -> dict[str, Any]:
    """Normalise the directives the runtime knows, and pass the rest through untouched.

    A retired spelling is the loader's error to raise on a run, so the catalog reports what it
    can rather than refusing to build. Per directive, not per block: normalising nothing when
    one key is unknown suppressed version expansion for every reference in the same workflow.
    """
    readable = {*DIRECTIVE_REGISTRY, OPTIONAL_DIRECTIVE}
    known = {k: v for k, v in scope.items() if k in readable}
    unknown = {k: v for k, v in scope.items() if k not in readable}
    try:
        normalised = normalize_context_scope(known, version_base_map)
    except ConfigurationError as e:
        logger.debug(
            "Context scope normalisation failed, using the raw directives: %s. "
            "Version references in this scope will not be expanded in the catalog.",
            e,
        )
        normalised = known
    return {**normalised, **unknown}


def _written_name(value: Any) -> str | None:
    """*value* when it is a name as written: a string with no Jinja tag the load renders."""
    if isinstance(value, str) and value.strip() and "{{" not in value and "{%" not in value:
        return value
    return None


def store_prompt_reference(value: Any) -> str | None:
    """*value* when it is a ``$file.Prompt`` reference and nothing else.

    The render adds any text after the reference to the prompt, so such a prompt is not
    the store prompt alone.
    """
    written = _written_name(value)
    if written and written.strip().startswith("$") and len(written.split()) == 1:
        return written.strip()
    return None


def _source_references(
    source: Any, source_path: str, project_root: Path | None
) -> dict[str, dict[str, str]]:
    """The store prompt and schema name each action of a source workflow writes, by name.

    The render replaces a ``$file.Prompt`` reference with the prompt's text and a schema
    name with the compiled schema, so a rendered action no longer says which it uses. The
    includes and loops are expanded as the render expands them, so a name is the rendered
    action's, or its version base name.
    """
    if not isinstance(source, dict):
        return {}
    if has_include(source):
        try:
            source, _ = expand_includes(source, source_path, project_root=project_root)
        except AgentActionsError as e:
            logger.debug("Includes of %s not expanded to read references: %s", source_path, e)
    references: dict[str, dict[str, str]] = {}
    for entry in source.get("actions") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        named: dict[str, str] = {}
        prompt = store_prompt_reference(entry.get("prompt"))
        if prompt:
            named["prompt"] = prompt
        # The render reads schema_name over schema, even when it is a Jinja value.
        schema_name = entry.get("schema_name")
        chosen = (
            schema_name if isinstance(schema_name, str) and schema_name else entry.get("schema")
        )
        schema = _written_name(chosen)
        if schema:
            named["schema"] = schema
        if named:
            references[entry["name"]] = named
    return references


def _read_source(source_path: str) -> Any:
    try:
        with open(source_path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except (OSError, yaml.YAMLError) as e:
        logger.debug("Source workflow %s not read for references: %s", source_path, e)
        return None


def _prompts_rendered_now(source_path: str, project_root: Path | None) -> dict[str, Any]:
    """Each action's prompt as its source workflow renders today; empty if it does not."""
    root = resolve_project_root(project_root)
    try:
        data = yaml.safe_load(
            render_pipeline_with_templates(
                source_path, root / PathType.TEMPLATES.value, project_root=root
            )
        )
    except Exception as e:
        # Only a check: with no render, no reference is confirmed.
        logger.debug("Source workflow %s not rendered to check references: %s", source_path, e)
        return {}
    actions = data.get("actions") if isinstance(data, dict) else None
    return {
        entry["name"]: entry.get("prompt")
        for entry in (actions if isinstance(actions, list) else [])
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
    }


def _schema_file_fields(name: str, project_root: Path | None) -> list[dict[str, Any]] | None:
    try:
        schema = SchemaLoader.load_schema(name, project_root=project_root)
    except (AgentActionsError, OSError, ValueError, yaml.YAMLError) as e:
        logger.debug("Schema %s not read to name a compiled schema: %s", name, e)
        return None
    return extract_fields_for_docs(schema) if isinstance(schema, dict) else None


def _schema_file_name(
    compiled: Any, written: str | None, version_context: Any, project_root: Path | None
) -> str | None:
    """The name of the schema file *compiled*, a rendered action's schema, was read from.

    A name counts only when that file has the compiled schema's fields. The name the
    source writes comes first, with a version's ``${param}`` filled in as the render
    fills it, then the name the schema gives itself.
    """
    if not isinstance(compiled, dict) or not is_compiled_schema(compiled):
        return None
    if written and isinstance(version_context, dict):
        param = version_context.get("param_name")
        written = written.replace(f"${{{param}}}", str(version_context.get("i")))
    fields = extract_fields_for_docs(compiled)
    for name in dict.fromkeys([written, compiled.get("name")]):
        if isinstance(name, str) and name and _schema_file_fields(name, project_root) == fields:
            return name
    return None


class WorkflowParser:
    """Parse and extract information from agent workflow YAML files."""

    @staticmethod
    def parse_workflow(  # noqa: C901
        yaml_path: str,
        project_root: Path | None = None,
        *,
        rendered: bool = False,
        source_path: str | None = None,
    ) -> dict[str, Any] | None:
        """Parse a workflow YAML file and extract all relevant information.

        A source file (*rendered* false) with an include, loop, route or join entry, or an
        ``_include`` key, is loaded through the render step a run uses, with every check it
        makes; a file that step refuses is reported and left out. An action of rendered
        data keeps its rendered prompt, with the store prompt reference its source writes
        as ``prompt_ref``, and names its compiled schema by the schema file that has its
        fields. A rendered file is the last run's, so a reference read from its source,
        *source_path*, counts only where that source renders the prompt the file holds.
        """
        try:
            with open(yaml_path, encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except yaml.YAMLError as e:
            # Dual-channel: logger for log aggregation, click.echo for CLI visibility
            logger.warning("YAML parsing error in %s: %s", yaml_path, e)
            click.echo(f"  Warning: YAML parsing error in {yaml_path} - {e}")
            return None
        except Exception as e:
            logger.warning("Error reading workflow file %s: %s", yaml_path, e)
            click.echo(f"  Warning: Error reading file {yaml_path} - {e}")
            return None

        if data is None:
            logger.warning("Workflow file %s is empty or contains only comments", yaml_path)
            click.echo(f"  Warning: Workflow file {yaml_path} is empty or contains only comments")
            return None

        if not isinstance(data, dict):
            logger.warning(
                "Workflow file %s top-level value is a %s, expected a mapping",
                yaml_path,
                type(data).__name__,
            )
            click.echo(
                f"  Warning: Workflow file {yaml_path} top-level value is a "
                f"{type(data).__name__}, expected a mapping"
            )
            return None

        references: dict[str, dict[str, str]] = {}
        # The prompts the source renders today, which a rendered file's references are
        # checked against; None when the data is that render.
        prompts_now: dict[str, Any] | None = None
        if rendered and source_path:
            references = _source_references(_read_source(source_path), source_path, project_root)
            if any("prompt" in named for named in references.values()):
                prompts_now = _prompts_rendered_now(source_path, project_root)
        elif not rendered and (
            has_include(data) or has_written_origin(data) or has_route_or_join(data)
        ):
            references = _source_references(data, yaml_path, project_root)
            root = resolve_project_root(project_root)
            try:
                data = yaml.safe_load(
                    render_pipeline_with_templates(
                        yaml_path, root / PathType.TEMPLATES.value, project_root=root
                    )
                )
            except AgentActionsError as e:
                logger.warning("Workflow %s is left out: the load refuses it: %s", yaml_path, e)
                click.echo(
                    f"  Warning: Workflow file {yaml_path} is left out: the load refuses it - {e}"
                )
                return None

        # Extract workflow defaults
        defaults = data.get("defaults", {})

        workflow = {
            "name": data.get("name", ""),
            "description": data.get("description", ""),
            "path": yaml_path,
            "version": data.get("version", "1.0.0"),
            "actions": {},
            "defaults": {
                "model_vendor": defaults.get("model_vendor"),
                "model_name": defaults.get("model_name"),
                "json_mode": defaults.get("json_mode"),
                "granularity": defaults.get("granularity"),
                "run_mode": defaults.get("run_mode"),
            },
        }

        # Parse actions (flat structure from rendered workflows)
        actions = data.get("actions", [])
        action_names = [a.get("name") for a in actions if a.get("name")]

        # Two shapes reach here. A source workflow still carries `versions:`. A rendered one
        # does not -- render_workflow expands it and strips the key, leaving the base name in
        # `_version_context` -- and a rendered file is what `scan_workflows` prefers whenever
        # the project has run, so a map built only from `versions:` is empty for every real
        # project. The runtime builds its own map from the same base name.
        version_base_map: dict[str, list[str]] = {}
        for action_data in actions:
            name = action_data.get("name")
            if not name:
                continue
            versions = action_data.get("versions")
            if versions:
                try:
                    version_base_map[name] = version_variant_names(name, versions)
                except ConfigurationError as e:
                    # The malformed block is the loader's to reject on a run, but `agac docs`
                    # never calls it, so without this line the catalog silently omits every
                    # version reference for the action and nothing says why.
                    logger.warning(
                        "Action '%s' has a malformed versions block, so the catalog cannot "
                        "expand its version references: %s",
                        name,
                        e,
                    )
                    continue
                continue
            version_context = action_data.get("_version_context")
            if isinstance(version_context, dict):
                base = version_context.get("base_name")
                if base:
                    version_base_map.setdefault(base, []).append(name)

        # The names inference is checked against must be the expanded ones, because the
        # scope handed to it has already been normalised to `voter_1`, `voter_2`. Built from
        # the raw list, a source workflow's `voter` is the only name present, inference
        # raises on every variant, and the fallback below quietly drops real edges --
        # measured, 2 fallbacks became 13 and four actions lost upstreams the catalog is
        # supposed to show. The runtime has no such gap: it passes expanded names.
        for variants in version_base_map.values():
            action_names.extend(name for name in variants if name not in action_names)

        for action_data in actions:
            action_name = action_data.get("name", "unnamed")

            # The runtime normalises before inferring, and says why at config/manager.py:399:
            # "so that infer_dependencies sees concrete versioned refs, not base names".
            # Inferring from the raw block reported a scope the dependency graph did not agree
            # with -- an inherited observe named an upstream the graph then omitted.
            inherited = action_defaults(action_data, defaults)
            try:
                inherited_scope = inherited_context_scope(action_data, inherited) or {}
            except ConfigurationError as e:
                # An entry the loader refuses on a run; the catalog shows the action's own.
                logger.debug(
                    "Context scope of %s not merged with its defaults: %s", action_name, e
                )
                inherited_scope = action_data.get("context_scope") or {}
            merged_scope = _normalise_known_directives(inherited_scope, version_base_map)
            inference_input = (
                {**action_data, "context_scope": merged_scope} if merged_scope else action_data
            )

            # Use auto-inferred dependencies for complete graph
            from agent_actions.prompt.context.scope_inference import infer_dependencies

            try:
                input_sources, context_sources = infer_dependencies(
                    inference_input, action_names, action_name
                )
                all_dependencies = list(dict.fromkeys(input_sources + context_sources))
            except Exception as e:
                logger.debug(
                    "Dependency inference failed for action %s, using explicit deps: %s",
                    action_name,
                    e,
                )
                # Fallback to explicit dependencies
                all_dependencies = action_data.get("dependencies", [])

            action = {
                "name": action_name,
                "intent": action_data.get("intent", ""),
                "dependencies": all_dependencies,
            }

            # The type the runtime gives the action: a `kind: mcp` action runs as a built-in
            # tool, and a `kind: hitl` action waits for a person, not for a model. The kind
            # is read as the runtime reads it: case-blind, inherited from `defaults:` (an
            # include's over the workflow's), or named by `model_vendor`.
            kind = (
                MCP_KIND
                if is_mcp_action(action_data)
                else inherited_routing_kind(action_data, inherited)
            )
            if kind in (ActionKind.TOOL.value, MCP_KIND):
                action["type"] = ActionKind.TOOL.value
                action["provider"] = ActionKind.TOOL.value
                default_impl = "agac.mcp" if kind == MCP_KIND else "unknown"
                action["implementation"] = action_data.get("impl", default_impl)
                if action_data.get("terminal"):
                    action["terminal"] = True
            elif kind == ActionKind.HITL.value:
                action["type"] = ActionKind.HITL.value
                action["provider"] = "human"
            else:
                # Default to LLM action
                action["type"] = DEFAULT_ACTION_KIND
                action["provider"] = action_data.get("model_vendor") or inherited.get(
                    "model_vendor"
                )
                action["model"] = action_data.get("model_name") or inherited.get("model_name")

            version_context = action_data.get("_version_context")
            source_name = (
                version_context.get("base_name") if isinstance(version_context, dict) else None
            )
            written = references.get(source_name or action_name, {})

            # Extract schema (for field-level lineage)
            if "schema" in action_data:
                compiled = action_data["schema"]
                action["schema"] = (
                    _schema_file_name(
                        compiled, written.get("schema"), version_context, project_root
                    )
                    or compiled
                )

            # The runtime is handed defaults merged in and version bases expanded, so a
            # panel built from the raw block reports no drop for an action the runtime
            # drops a field on, and names a namespace no action answers to.
            if merged_scope:
                action["context_scope"] = merged_scope

            # Extract additional action configuration fields
            action["granularity"] = action_data.get("granularity")  # RECORD or FILE
            action["guard"] = action_data.get("guard")  # Conditional execution
            action["prompt"] = action_data.get("prompt")
            prompt_ref = written.get("prompt")
            if prompt_ref and (
                prompts_now is None or prompts_now.get(action_name) == action["prompt"]
            ):
                action["prompt_ref"] = prompt_ref

            # Versions configuration (parallel execution)
            if "versions" in action_data:
                action["versions"] = action_data["versions"]  # {param, range}
            if "version_consumption" in action_data:
                action["version_consumption"] = action_data[
                    "version_consumption"
                ]  # {source, pattern}

            # Execution mode configuration
            if "run_mode" in action_data:
                action["run_mode"] = action_data["run_mode"]  # batch or online
            if "json_mode" in action_data:
                action["json_mode"] = action_data["json_mode"]
            if "prompt_debug" in action_data:
                action["prompt_debug"] = action_data["prompt_debug"]

            workflow["actions"][action_name] = action

        # Expand versioned actions into concrete instances (e.g., action with
        # versions.range=[1,2,3] becomes action_1, action_2, action_3)
        version_map: dict[str, list[str]] = {}
        expanded_actions: dict[str, Any] = {}
        for name, action in workflow["actions"].items():
            versions = action.get("versions")
            expanded_names = version_base_map.get(name) if versions else None
            if expanded_names:
                # Same rule the runtime expands by: a two-element range is a start and an
                # end, inclusive. Reading `range` literally listed [2, 5] as two actions
                # where the run has four.
                version_map[name] = expanded_names
                param = validate_version_block(versions, name).param
                values = version_values(name, versions)
                for idx, (variant, value) in enumerate(zip(expanded_names, values, strict=True)):
                    # Each version fills in `${param}` in every field, as the render of a run
                    # does: `schema: score_${rater}` names score_1's file, not itself.
                    versioned = _apply_version_template(
                        {key: val for key, val in action.items() if key != "versions"},
                        param,
                        value,
                        idx,
                        values,
                    )
                    versioned["name"] = variant
                    expanded_actions[variant] = versioned
            else:
                expanded_actions[name] = action

        if version_map:
            for action in expanded_actions.values():
                resolved_deps = []
                for dep in action.get("dependencies", []):
                    if dep in version_map:
                        resolved_deps.extend(version_map[dep])
                    else:
                        resolved_deps.append(dep)
                # Deduped after expansion, which is where the collision is: inference names
                # the base in input_sources and the variants in context_sources, so
                # expanding the base produces names the list already carries. A catalog
                # printing `draft_id_note_1` twice is wrong about the graph.
                action["dependencies"] = list(dict.fromkeys(resolved_deps))
            workflow["actions"] = expanded_actions

        return workflow

    @staticmethod
    def extract_input_fields(context_scope: dict[str, Any]) -> list[str]:
        """Extract input field names from context_scope."""
        inputs = []

        # Extract from 'observe' - fields that are read as inputs
        if "observe" in context_scope and isinstance(context_scope["observe"], list):
            inputs.extend(context_scope["observe"])

        # Extract from 'passthrough' - fields that flow through (both input and output)
        if "passthrough" in context_scope and isinstance(context_scope["passthrough"], list):
            inputs.extend(context_scope["passthrough"])

        # Remove duplicates while preserving order
        seen = set()
        unique_inputs = []
        for field in inputs:
            if field not in seen:
                seen.add(field)
                unique_inputs.append(field)

        return unique_inputs
