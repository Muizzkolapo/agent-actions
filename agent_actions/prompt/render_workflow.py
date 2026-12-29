"""Render and compile workflow templates into self-contained YAML."""

import functools
import logging
import os
import textwrap
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import jinja2
import yaml

from agent_actions.config.includes import (
    alias_prompts,
    check_include_reads,
    expand_includes,
    rename_schema_judge_contexts,
    workflow_label,
)
from agent_actions.config.loops import expand_loops, finish_loops
from agent_actions.config.mcp_actions import expand_mcp_actions
from agent_actions.config.path_config import resolve_project_root
from agent_actions.config.retrieve import (
    alias_retrieve_prompts,
    expand_retrieves,
    finish_retrieve_routes,
)
from agent_actions.config.routes import expand_routes, finish_routes
from agent_actions.config.schema import refuse_agents_format, validate_version_block
from agent_actions.errors import ConfigurationError, TemplateRenderingError
from agent_actions.errors.base import enrich_exception_context
from agent_actions.output.response.dispatch_injection import schema_dispatch_function
from agent_actions.output.response.loader import SchemaLoader
from agent_actions.prompt.context.scope_builder import VersionNamespaceBuilder
from agent_actions.prompt.deferred_values import LoadedPrompt, LoadRender
from agent_actions.prompt.handler import PromptLoader
from agent_actions.utils.repeated_keys import load_yaml
from agent_actions.utils.safe_format import safe_format_error
from agent_actions.utils.schema_utils import (
    bare_array_fields,
    bare_array_warning,
    is_compiled_schema,
)

logger = logging.getLogger(__name__)


class _FolderNames(dict[str, Any]):
    """The globals while templates/ loads: looking up a name runs the files yet to run that set
    it."""

    demand: Callable[[str], None] | None = None

    def __contains__(self, name: object) -> bool:
        if self.demand is not None and isinstance(name, str):
            self.demand(name)
        return super().__contains__(name)


def _load_template_globals(load: LoadRender, templates_folder):
    """Register the macros and variables of every templates/ file as globals.

    Each file's top level runs once, in name order but after the files whose names it
    reads, and every file reads the same globals. Where two files set a name, the one that
    ran later is the global.
    """
    templates_path = Path(templates_folder)
    # A project with no templates/ is as valid as one with an empty templates/;
    # exists() rather than is_dir() so a non-directory at that path still raises.
    if not templates_path.exists():
        logger.debug(
            "No templates directory at %s, so there are no globals to load.", templates_path
        )
        return
    template_files = sorted(
        p.name for p in templates_path.iterdir() if p.suffix in (".j2", ".jinja2")
    )
    env = load.env
    own_globals = dict(env.globals)
    names = env.globals = _FolderNames(own_globals)
    setters: dict[str, list[str]] = {}
    for template_file in template_files:
        for name in _names_set_by(load, templates_path / template_file):
            setters.setdefault(name, []).append(template_file)
    started: set[str] = set()
    exported: dict[str, dict[str, Any]] = {}
    errors: list[tuple[str, Exception]] = []

    def run(template_file: str) -> None:
        if template_file in started:
            return
        started.add(template_file)
        try:
            module = env.get_template(template_file).module
        except Exception as e:
            errors.append((template_file, e))
            return
        # vars() on a TemplateModule carries __name__ and _body_stream besides the
        # file's exports, and Jinja exports no underscore name: the public ones are it.
        exported[template_file] = {
            name: value for name, value in vars(module).items() if not name.startswith("_")
        }
        collisions = set(exported[template_file]) & set(names)
        if collisions:
            logger.warning(
                "Template '%s' redefines global name(s) already set by a previous template: %s. "
                "The previous definition(s) will be overwritten.",
                template_file,
                ", ".join(sorted(collisions)),
            )
        names.update(exported[template_file])

    def run_setters(name: str) -> None:
        for template_file in setters.get(name, ()):
            run(template_file)

    names.demand = run_setters
    try:
        for template_file in template_files:
            run(template_file)
    finally:
        names.demand = None

    # In the order they failed: a file that read a failed file's name failed after it.
    for template_file, error in errors:
        try:
            raise error
        except jinja2.TemplateNotFound:
            logger.warning("Template file '%s' not found in %s.", template_file, templates_folder)
        except jinja2.TemplateSyntaxError as e:
            raise TemplateRenderingError(
                "Syntax error in template",
                context={
                    "template_file": template_file,
                    "line": e.lineno,
                    "message": e.message,
                    "templates_folder": templates_folder,
                },
                cause=e,
            ) from e
        except Exception as e:
            raise TemplateRenderingError(
                f"Unexpected error loading template '{template_file}': {safe_format_error(e)}",
                context={"template_file": template_file, "templates_folder": templates_folder},
                cause=e,
            ) from e


def _names_set_by(load: LoadRender, path: Path) -> frozenset[str]:
    try:
        return load.exports(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, jinja2.TemplateSyntaxError):
        # Running the file reports it.
        return frozenset()


def _save_failed_render(rendered_yaml_content, workflow_name, project_root: Path | None = None):
    """
    Save failed render output to cache for debugging.

    Args:
        rendered_yaml_content: The rendered YAML that failed to parse
        workflow_name: Name of the workflow for the cache filename
        project_root: Optional project root directory

    Returns:
        Error message string with path to saved file

    Raises:
        OSError: If the file cannot be written (disk full, permissions, etc.)
    """
    cache_dir = (
        resolve_project_root(project_root) / ".agent-actions" / "cache" / "rendered_workflows"
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    failed_render_path = cache_dir / f"{workflow_name}_failed.yml"
    with open(failed_render_path, "w", encoding="utf-8") as f:
        f.write(rendered_yaml_content)
    return f"\nRendered output saved to: {failed_render_path}"


def _with_file(workflow_file: str, step: Any, *args: Any) -> Any:
    """Run a load step whose refusal must name the workflow file, as the CLI shows it."""
    try:
        return step(*args)
    except ConfigurationError as e:
        enrich_exception_context(e, file_path=workflow_file)
        raise


def _resolve_prompt_fields(
    item,
    project_root: Path | None = None,
    fill: Callable[[str, str], str] | None = None,
):
    """
    Recursively resolve prompt fields starting with '$'.

    Searches for keys named 'prompt' whose values begin with '$'
    and resolves them using PromptLoader.load_prompt_expanded.

    Args:
        item: Dictionary, list, or other value to process
        project_root: Optional project root for prompt file search
        fill: Renders what a resolved prompt reads of the load, given it and its name
    """
    if isinstance(item, dict):
        for key, value in item.items():
            if key == "prompt" and isinstance(value, str):
                if value.strip().startswith("$"):
                    parts = value.strip().split(maxsplit=1)
                    prompt_key = parts[0][1:]
                    extra = parts[1] if len(parts) > 1 else ""
                    try:
                        resolved = PromptLoader.load_prompt_expanded(
                            prompt_key, project_root=project_root
                        )
                        resolved += " " + extra if extra else ""
                        item[key] = fill(resolved, prompt_key) if fill else resolved
                    except ValueError as e:
                        raise ConfigurationError(
                            f"Failed to resolve prompt reference '{value}'",
                            context={
                                "prompt_reference": value,
                                "prompt_key": prompt_key,
                                "operation": "resolve_prompt_field",
                            },
                            cause=e,
                        ) from e
            elif isinstance(value, dict | list):
                _resolve_prompt_fields(value, project_root=project_root, fill=fill)
    elif isinstance(item, list):
        for sub_item in item:
            _resolve_prompt_fields(sub_item, project_root=project_root, fill=fill)


# =============================================================================
# Schema Compilation Functions
# =============================================================================


def _is_inline_schema_dict(schema_value: Any) -> bool:
    """
    Check if a schema value is an inline schema dict (shorthand format).

    Inline schema dicts have string keys and string values representing types.
    Example: {"field_name": "string", "count": "number"}

    Already unified format if it has 'fields' key with a list value.
    """
    if not isinstance(schema_value, dict):
        return False

    # Already unified format - has 'fields' key with list of field definitions
    if "fields" in schema_value and isinstance(schema_value.get("fields"), list):
        return False

    # Empty dict is not an inline schema
    if not schema_value:
        return False

    # Check if all values are type strings (inline schema format)
    valid_types = {"string", "number", "integer", "boolean", "array", "object"}
    for value in schema_value.values():
        if not isinstance(value, str):
            return False
        # Strip required marker for type check
        check_type = value.rstrip("!")
        # Handle array[type] format
        if check_type.startswith("array[") and check_type.endswith("]"):
            check_type = "array"
        if check_type not in valid_types:
            return False

    return True


def _compile_action_schemas(
    action: dict[str, Any],
    schema_dir: Path | None = None,
    strict: bool = False,
    errors: list[str] | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """
    Compile schemas for a single action, inlining named schemas and expanding inline ones.

    This is the core compilation step that ensures actions have self-contained schemas.
    Handles three input formats:
    1. schema_name: "foo" -> loads schema/foo.yml
    2. schema: "foo" (string) -> loads schema/foo.yml
    3. schema: {field: type} (inline dict) -> expands to unified format

    Args:
        action: Action configuration dict
        schema_dir: Optional schema directory
        strict: If True, collect errors instead of logging warnings
        errors: List to collect error messages (used with strict mode)
        project_root: Optional project root for deriving schema_dir

    Returns:
        Action with compiled schema (modified in place and returned)
    """
    action_name = action.get("name", "unknown")

    # Handle schema_name: "foo" -> load and inline
    schema_name = action.get("schema_name")
    if schema_name and isinstance(schema_name, str):
        try:
            loaded_schema = SchemaLoader.load_schema(schema_name, project_root=project_root)
            action["schema"] = loaded_schema
            del action["schema_name"]
            logger.debug("Inlined named schema '%s' for action '%s'", schema_name, action_name)
        except FileNotFoundError as e:
            error_msg = f"Action '{action_name}': Could not load schema '{schema_name}' - {e}"
            if strict and errors is not None:
                errors.append(error_msg)
            else:
                logger.warning("Could not load schema '%s' for inlining", schema_name)

    # Handle schema: "foo" (string reference) -> load and inline. A dispatch_task call
    # chooses the schema per record at run time and names no file.
    schema_value = action.get("schema")
    if (
        schema_value
        and isinstance(schema_value, str)
        and not schema_dispatch_function(schema_value)
    ):
        try:
            loaded_schema = SchemaLoader.load_schema(schema_value, project_root=project_root)
            action["schema"] = loaded_schema
            logger.debug(
                "Inlined schema reference '%s' for action '%s'", schema_value, action_name
            )
        except FileNotFoundError as e:
            error_msg = f"Action '{action_name}': Could not load schema '{schema_value}' - {e}"
            if strict and errors is not None:
                errors.append(error_msg)
            else:
                logger.warning("Could not load schema '%s' for inlining", schema_value)

    # Handle schema: {field: type} (inline dict) -> expand to unified format
    schema_value = action.get("schema")
    if schema_value and _is_inline_schema_dict(schema_value):
        for field_name in bare_array_fields(schema_value):
            logger.warning(bare_array_warning(f"Action '{action_name}'", field_name))
        action["schema"] = SchemaLoader.construct_schema_from_dict(schema_value)
        logger.debug("Expanded inline schema for action '%s'", action_name)
    elif schema_value and isinstance(schema_value, dict) and not is_compiled_schema(schema_value):
        logger.warning(
            "Action '%s' has an inline schema that is not in shorthand or compiled "
            "format — it may contain nested dict values. Consider using a schema file.",
            action_name,
        )

    return action


def _compile_workflow_schemas(
    data: dict[str, Any],
    schema_dir: Path | None = None,
    strict: bool = False,
    project_root: Path | None = None,
) -> None:
    """
    Compile all schemas in a workflow configuration.

    Args:
        data: Workflow configuration dict (modified in place)
        schema_dir: Optional schema directory
        strict: If True, raise ConfigurationError on any schema load failure
        project_root: Optional project root for deriving schema_dir

    Raises:
        ConfigurationError: If strict=True and any schema fails to load
    """
    errors: list[str] = []

    # Compile schemas in actions list
    actions = data.get("actions", [])
    for action in actions:
        _compile_action_schemas(
            action, schema_dir, strict=strict, errors=errors, project_root=project_root
        )

    # Raise aggregated errors in strict mode (after all schemas processed)
    if strict and errors:
        raise ConfigurationError(
            f"Schema compilation failed with {len(errors)} error(s)",
            context={
                "errors": errors,
                "operation": "compile_workflow_schemas",
                "hint": "Ensure all referenced schema files exist in the schema/ directory",
            },
        )


# =============================================================================
# Version Expansion Functions
# =============================================================================


def _apply_version_template(
    value: Any, param_name: str, current_val: int | str, idx: int, values: list[int | str]
) -> Any:
    """
    Apply version template substitution to a value.

    Replaces ${param} with current value and ${param-1} with previous value.

    Args:
        value: Value to process (string, dict, list, or other)
        param_name: Name of the version parameter (e.g., "i")
        current_val: Current iteration value
        idx: Current index in the iteration
        values: List of all iteration values

    Returns:
        Value with templates replaced
    """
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
            _apply_version_template(k, param_name, current_val, idx, values)
            if isinstance(k, str)
            else k: _apply_version_template(v, param_name, current_val, idx, values)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [
            _apply_version_template(item, param_name, current_val, idx, values) for item in value
        ]
    return value


# Renders the values of an expanded version that the load left for it.
VersionRenderer = Callable[
    [dict[str, Any], Mapping[str, Any], Callable[[str], str], str], dict[str, Any]
]


def _expand_versioned_action(
    action: dict[str, Any], render_version: VersionRenderer | None = None
) -> list[dict[str, Any]]:
    """
    Expand a versioned action into multiple actions.

    Takes an action with versions config and expands it into N actions,
    one for each version in the range.

    Args:
        action: Action with versions configuration

    Returns:
        List of expanded action dictionaries

    Example:
        Input action with versions: {param: i, range: [1, 3]}
        Output: 3 actions with names action_1, action_2, action_3
    """
    validated = validate_version_block(action.get("versions", {}), action.get("name", "unknown"))
    param_name = validated.param
    version_range = validated.range

    # Calculate range values
    range_values: list[int | str]
    if len(version_range) == 2:
        # A pair is a start and an end; the block's validator has already refused a
        # pair that is not integers, so counting between them cannot fail here.
        start, end = int(version_range[0]), int(version_range[1])
        range_values = list(range(start, end + 1))
    else:
        range_values = list(version_range)

    total_versions = len(range_values)
    expanded_actions = []

    base_name = action.get("name", "unknown")

    for idx, i in enumerate(range_values):
        # Create a copy of the action without the versions key
        expanded = {k: v for k, v in action.items() if k != "versions"}

        # Apply template substitution to all fields
        expanded = _apply_version_template(expanded, param_name, i, idx, range_values)

        # Set versioned name
        expanded["name"] = f"{base_name}_{i}"

        # Add version metadata for runtime
        expanded["_version_context"] = {
            "i": i,
            "idx": idx,
            "length": total_versions,
            "first": idx == 0,
            "last": idx == total_versions - 1,
            "base_name": base_name,
            "param_name": param_name,
        }
        # Add custom param name if different from default
        if param_name != "i":
            expanded["_version_context"][param_name] = i

        if render_version is not None:
            version = expanded["_version_context"]
            names = {"version": version}
            names.update({k: version[k] for k in VersionNamespaceBuilder.promoted_names(version)})
            expanded = render_version(
                expanded,
                names,
                functools.partial(
                    _apply_version_template,
                    param_name=param_name,
                    current_val=i,
                    idx=idx,
                    values=range_values,
                ),
                f"actions[{expanded['name']}]",
            )

        expanded_actions.append(expanded)

    return expanded_actions


def _expand_workflow_versions(
    data: dict[str, Any], render_version: VersionRenderer | None = None
) -> None:
    """
    Expand all versioned actions in a workflow.

    Finds actions with 'versions' config and expands them in place.

    Args:
        data: Workflow configuration dict (modified in place)
    """
    actions = data.get("actions", [])
    if not actions:
        return

    expanded_actions = []
    for action in actions:
        if "versions" in action and not action.get("versions"):
            # Declared and empty: it fans out nothing, and until `range` carried a
            # default the missing field was the only thing refusing it.
            name = action.get("name", "unknown")
            raise ConfigurationError(
                f"action '{name}': versions: the block is empty, so it declares no "
                f"versions and fans out nothing; remove it, or give it a range",
                context={"action_name": name, "operation": "expand_versioned_action"},
            )
        if action.get("versions"):
            # Expand versioned action into multiple
            expanded = _expand_versioned_action(action, render_version)
            expanded_actions.extend(expanded)
            logger.debug(
                "Expanded versioned action '%s' into %d actions",
                action.get("name"),
                len(expanded),
            )
        else:
            expanded_actions.append(action)

    data["actions"] = expanded_actions


def _load_prompt(prompt_name: str, project_root: Path | None = None) -> LoadedPrompt:
    return LoadedPrompt(PromptLoader.load_prompt_expanded(prompt_name, project_root=project_root))


_UNSET = object()


def _env(name: str, default: Any = _UNSET, *, yaml_path: str | Path) -> Any:
    """The variable *name* of the process environment, which holds the project's .env."""
    value = os.environ.get(name)
    if value is not None:
        return value
    if default is not _UNSET:
        return default
    raise TemplateRenderingError(
        f"Error rendering YAML template from '{yaml_path}': env('{name}') reads '{name}', "
        f"which the environment does not hold, and gives no default. Set {name} in the "
        f"environment or in the project's .env, or give a default: env('{name}', '...')",
        context={"yaml_path": str(yaml_path), "variable": name},
    )


def _load_yaml_content(yaml_path, project_root: Path | None = None):
    """
    Load YAML content from file, resolving prompt references if needed.

    Args:
        yaml_path: Path to YAML file
        project_root: Optional project root for prompt file search

    Returns:
        YAML content as string

    Raises:
        ConfigurationError: If file cannot be read or prompt loading fails
    """
    try:
        with open(yaml_path, encoding="utf-8") as yaml_file:
            content = yaml_file.read()
    except (OSError, FileNotFoundError) as e:
        raise ConfigurationError(
            "Error reading YAML configuration file",
            context={"yaml_path": yaml_path, "operation": "file_io"},
            cause=e,
        ) from e

    if content.strip().startswith("$"):
        try:
            content = PromptLoader.load_prompt(content.strip()[1:], project_root=project_root)
        except ValueError as e:
            raise ConfigurationError(
                "Failed to load prompt",
                context={"yaml_path": yaml_path, "operation": "load_prompt"},
                cause=e,
            ) from e

    return content


def new_load_render(
    yaml_content: str,
    templates_folder: Path,
    project_root: Path | None,
    load_class: type[LoadRender] = LoadRender,
    yaml_path: str | Path = "workflow",
) -> tuple[LoadRender, frozenset[str]]:
    """A load of *yaml_content* with the prompt loader, `env()`, the filters and the
    templates/ globals, and the names templates/ set."""
    load = load_class(templates_folder, yaml_content)
    env = load.env
    env.globals["load_prompt"] = functools.partial(_load_prompt, project_root=project_root)
    env.globals["env"] = functools.partial(_env, yaml_path=yaml_path)
    env.filters["dedent"] = textwrap.dedent
    own_names = set(env.globals)
    _load_template_globals(load, str(templates_folder))
    return load, frozenset(set(env.globals) - own_names)


def render_pipeline_with_templates(
    yaml_path: str | Path,
    templates_folder: str | Path,
    schema_dir: Path | None = None,
    compile_schemas: bool = True,
    strict: bool = False,
    project_root: Path | None = None,
    workflow: bool = True,
) -> str:
    """
    Render and compile a YAML pipeline configuration.

    This is the single compilation step for workflows.
    After this function, the YAML is fully self-contained with:
    - All Jinja2 templates resolved, except an action's prompt that reads what only a
      record supplies, which is left whole for the per-record render
    - All prompt references ($prompt_name) resolved
    - All named schemas (schema_name: foo) inlined from schema/ directory
    - All inline schemas expanded to unified format

    Args:
        yaml_path: Path to YAML configuration file
        templates_folder: Path to folder containing Jinja2 templates
        schema_dir: Optional schema directory. Defaults to project_root/schema.
        compile_schemas: Whether to compile/inline schemas (default: True)
        strict: If True, raise errors on schema load failures instead of warnings.
                Use strict=True in CI/CD or production to catch missing schemas early.
        project_root: Optional project root for resolving relative paths.

    Returns:
        Fully compiled YAML content as string, ready for execution

    Raises:
        TemplateRenderingError: If template rendering fails
        ConfigurationError: If YAML parsing or configuration fails, or if strict=True
                           and any schema fails to load
    """
    yaml_content = _load_yaml_content(yaml_path, project_root=project_root)

    load, folder_names = new_load_render(
        yaml_content, Path(templates_folder), project_root, yaml_path=yaml_path
    )

    # Step 1: Jinja2 template rendering. A prompt that reads what only a record supplies,
    # and a value that reads a version variable, are left for the stage that has them.
    try:
        rendered_yaml_content = load.render(yaml_content, Path(yaml_path).name)
    except jinja2.TemplateError as e:
        hint = load.explain(e)
        # The CLI reports the root cause, so a hint must not sit under Jinja's own message.
        raise TemplateRenderingError(
            f"Error rendering YAML template from '{yaml_path}': {safe_format_error(e)}{hint}",
            context={"yaml_path": str(yaml_path), "templates_folder": str(templates_folder)},
            cause=None if hint else e,
        ) from (None if hint else e)

    rendered_yaml_content = textwrap.dedent(rendered_yaml_content)

    # Step 2: Parse YAML
    try:
        data = load_yaml(rendered_yaml_content, Path(yaml_path).name)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        rendered_yaml_content = load.readable(rendered_yaml_content)
        try:
            saved_file_msg = _save_failed_render(
                rendered_yaml_content, Path(yaml_path).stem, project_root=project_root
            )
        except OSError as save_err:
            logger.warning("Could not save failed render output for debugging: %s", save_err)
            saved_file_msg = ""
        raise ConfigurationError(
            f"Error parsing YAML after template rendering{saved_file_msg}",
            context={
                "yaml_path": str(yaml_path),
                "line": mark.line + 1 if mark else None,
                "column": mark.column + 1 if mark else None,
                "problem": getattr(e, "problem", ""),
                "operation": "parse_yaml",
                "rendered_content": rendered_yaml_content,
            },
            cause=e,
        ) from e

    workflow_file = workflow_label(yaml_path, project_root)
    if workflow:
        refuse_agents_format(data, workflow_file)

    # Step 2a: Put the actions of each included branch file in place of its include entry
    data, inclusions = expand_includes(data, yaml_path, project_root=project_root)
    data = expand_loops(data)
    data = _with_file(workflow_file, expand_mcp_actions, data, workflow_file, project_root)
    data = _with_file(workflow_file, expand_retrieves, data, workflow_file, project_root)
    data = _with_file(workflow_file, expand_routes, data, workflow_file, inclusions)
    finish_retrieve_routes(data)

    # Step 3: Resolve prompt references
    data = load.fill_loaded(data)
    data = load.fill_prompts(data)
    # A store prompt reads templates/ as a prompt written here does: the record has none.
    _resolve_prompt_fields(
        data,
        project_root=project_root,
        fill=lambda text, name: load.fill_store_prompt(text, f"store prompt {name}", folder_names),
    )
    # Step 3a: A prompt of an `as:` include reads a short name through an alias header
    alias_prompts(data)
    # A prompt reads an entry of its action's context_scope.retrieve as retrieve.<entry>
    _with_file(workflow_file, alias_retrieve_prompts, data, workflow_file)

    # Step 4: Expand versioned actions
    if data:
        _expand_workflow_versions(data, load.render_version)
    data = load.fill_values(data)
    try:
        load.check(data)
    except jinja2.UndefinedError as e:
        raise TemplateRenderingError(
            f"Error rendering YAML template from '{yaml_path}': {safe_format_error(e)}",
            context={"yaml_path": str(yaml_path), "templates_folder": str(templates_folder)},
            cause=e,
        ) from e

    # Step 5: Compile schemas (inline named schemas, expand inline dicts)
    if compile_schemas and data:
        _compile_workflow_schemas(data, schema_dir, strict=strict, project_root=project_root)
    rename_schema_judge_contexts(data)
    # Loops first: a loop's name is a pick, and the join step gives a pick with no schema
    # the union of its sources, none of them required, in place of the result's schema.
    _with_file(workflow_file, finish_loops, data, workflow_file, project_root)
    _with_file(workflow_file, finish_routes, data, workflow_file)

    # Step 6: Every name an action reads is final here, so the branch boundary is checked now
    check_include_reads(data, inclusions, project_root=project_root)

    return yaml.dump(data, sort_keys=False)
