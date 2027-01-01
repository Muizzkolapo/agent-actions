"""Module for Configuration Validation Functions."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import ValidationError

from agent_actions.config.path_config import (
    load_project_config,
    resolve_project_root,
)
from agent_actions.config.paths import PathManager, ProjectRootNotFoundError
from agent_actions.config.schema import (
    ChunkConfig,
    WorkflowConfig,
    dump_defaults,
    refuse_blank_output_field,
    refuse_context_scope_siblings,
)
from agent_actions.errors import ConfigurationError, ConfigValidationError, TemplateRenderingError
from agent_actions.llm.config.endpoints import clear_project_endpoints, load_project_endpoints
from agent_actions.llm.config.vendor import canonical_vendor
from agent_actions.llm.config.vendor_settings import (
    NO_SETTINGS,
    VendorSettings,
    apply_vendor_settings,
    clear_project_vendor_settings,
    load_project_vendor_settings,
    overruled_settings,
)
from agent_actions.llm.providers.generation_params import GENERATION_PARAMS, VENDOR_PARAMS_KEY
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events import ConfigLoadEvent, ConfigLoadStartEvent
from agent_actions.output.response.config_fields import get_default, inherit_simple_fields
from agent_actions.output.response.expander_merge import (
    action_vendor_params,
    layered_defaults,
    merge_vendor_params,
)

if TYPE_CHECKING:
    from agent_actions.output.response.config_schema import AgentConfig

logger = logging.getLogger(__name__)


def _flatten_project_chunk_block(project_defaults: dict[str, Any]) -> dict[str, Any]:
    """Return *project_defaults* with its chunk block spread into loose keys.

    The project file's settings are the outermost layer, but the expander sees
    them folded into the workflow's defaults and cannot tell the two apart. As a
    block they would outrank the workflow's own loose keys; as loose keys the
    shallow merge below puts the workflow above them, which is the real order.
    """
    block = project_defaults.get("chunk_config")
    if block is None:
        return project_defaults
    _refuse_project_split_field(project_defaults)
    try:
        validated = ChunkConfig.model_validate(block).model_dump(exclude_unset=True)
    except ValidationError as e:
        detail = "; ".join(err["msg"] for err in e.errors()) or str(e)
        raise ConfigurationError(
            f"default_agent_config chunk_config: {detail}",
            context={"operation": "load_project_defaults"},
            cause=e,
        ) from e
    return {**{k: v for k, v in project_defaults.items() if k != "chunk_config"}, **validated}


def _refuse_project_split_field(project_defaults: dict[str, Any]) -> None:
    """Refuse a field split in the project file: the field belongs to one workflow's records."""
    block = project_defaults.get("chunk_config")
    if isinstance(block, dict) and block.get("field") is not None:
        raise ConfigurationError(
            "default_agent_config chunk_config: 'field' names a field of one workflow's "
            "staged records. Set it in the chunk_config of the first action, or of the "
            "workflow's defaults",
            context={"operation": "load_project_defaults", "field": block["field"]},
        )


def _validate_project_expect_block(project_defaults: dict[str, Any]) -> dict[str, Any]:
    """Validate an `expect:` block written in `default_agent_config:`.

    `DefaultAgentConfig` is extra="allow", so the block reached ExpectationService
    unchecked while the identical block is refused on an action. Measured: a
    `max_iterations: 99` ran 99 generations per record against a declared bound of 1-10,
    `repair: none` silently dropped the iteration keys it cannot use, and a scalar
    `expect: "auto"` was coerced to None.

    Validated the way chunk_config already is above, and dumped with exclude_unset so the
    merge below still sees only what the author wrote.
    """
    from agent_actions.config.schema import ExpectConfig

    block = project_defaults.get("expect")
    if block is None:
        return project_defaults
    try:
        validated = ExpectConfig.model_validate(block).model_dump(exclude_unset=True)
    except ValidationError as e:
        detail = "; ".join(err["msg"] for err in e.errors()) or str(e)
        raise ConfigurationError(
            f"default_agent_config.expect: {detail}",
            context={"operation": "load_project_defaults"},
        ) from e
    return {**project_defaults, "expect": validated}


def _refuse_blank_project_output_field(project_defaults: dict[str, Any]) -> None:
    """`DefaultAgentConfig` is extra="allow", so a blank `output_field:` here reached expansion."""
    try:
        refuse_blank_output_field(project_defaults, "default_agent_config")
    except ValueError as e:
        raise ConfigurationError(str(e), context={"operation": "load_project_defaults"}) from e


def project_action_defaults(project_config: dict[str, Any]) -> dict[str, Any]:
    """The project's ``default_agent_config`` as the defaults each workflow's sit over."""
    project_defaults = project_config.get("default_agent_config", {})
    _refuse_or_raise(project_defaults, "default_agent_config", "load_project_defaults")
    _refuse_undeclared_or_raise(project_defaults, "load_project_defaults")
    project_defaults = _flatten_project_chunk_block(project_defaults)
    project_defaults = _validate_project_expect_block(project_defaults)
    _refuse_blank_project_output_field(project_defaults)
    return project_defaults


def merge_workflow_defaults(
    project_defaults: dict[str, Any], workflow_defaults: dict[str, Any]
) -> dict[str, Any]:
    """The workflow's defaults over the project's, key by key; ``vendor_params`` merged."""
    merged = {**project_defaults, **workflow_defaults}
    vendor_params = merge_vendor_params(
        project_defaults.get("vendor_params"), workflow_defaults.get("vendor_params")
    )
    if vendor_params is not None:
        merged["vendor_params"] = vendor_params
    return merged


def project_agent_config(project_config: dict[str, Any]) -> dict[str, Any]:
    """The project's ``default_agent_config``, validated, as it fills each agent's unset keys."""
    from agent_actions.output.response.config_schema import DefaultAgentConfig

    defaults = project_config.get("default_agent_config", {})
    _refuse_or_raise(defaults, "default_agent_config", "merge_agent_configs")
    _refuse_undeclared_or_raise(defaults, "merge_agent_configs")
    _refuse_project_split_field(defaults)
    return DefaultAgentConfig.model_validate(defaults).model_dump()


def merge_over_agent_defaults(base: dict[str, Any], agent: dict[str, Any]) -> dict[str, Any]:
    """*agent*'s keys over *base*; ``vendor_params`` and ``chunk_config`` merged key by key."""
    merged = {**base}
    for key, value in agent.items():
        if key == "vendor_params" and isinstance(value, dict):
            merged[key] = merge_vendor_params(merged.get(key), value)
        elif key == "chunk_config" and isinstance(value, dict):
            default_chunk = merged.get(key)
            if not isinstance(default_chunk, dict):
                default_chunk = {}
            merged[key] = {**default_chunk, **value}
        else:
            merged[key] = value
    return merged


def _warn_of_overruled_defaults(
    config: dict[str, Any], workflow_defaults: dict[str, Any], vendors: dict[str, VendorSettings]
) -> None:
    """Warn once for each ``defaults:`` block that writes a value ``vendors:`` overrules.

    *config* is the workflow as the expander gets it. The settings are named without their
    values: a header in ``vendor_params`` can hold a credential.
    """
    from agent_actions.output.response.expander import ActionExpander

    defaults = config["defaults"]
    blocks = {f"workflow '{config['name']}'": (workflow_defaults, defaults)}
    for action in config["actions"]:
        origin = action.get("_include") or {}
        if origin.get("defaults"):
            blocks[f"include '{origin['instance']}'"] = (
                origin["defaults"],
                ActionExpander.defaults_for(action, defaults),
            )
    for owner, (block, inherited) in blocks.items():
        vendor = canonical_vendor(inherited.get("model_vendor"))
        overruled = overruled_settings(block, inherited, vendors.get(vendor, NO_SETTINGS))
        if overruled:
            logger.warning(
                "The defaults of %s write %s for vendor '%s', but other values under "
                "vendors.%s in agent_actions.yml win. Write a value on the action that needs "
                "it, or remove it from the defaults.",
                owner,
                ", ".join(overruled),
                vendor,
                vendor,
            )


_REQUEST_SETTINGS = ("model_vendor", "model_name", "api_key", "base_url", *GENERATION_PARAMS)


@dataclasses.dataclass(frozen=True)
class _Written:
    """A value and the block that writes it; it is equal, and true, as the value alone is."""

    value: Any
    source: str = dataclasses.field(compare=False)

    def __bool__(self) -> bool:
        return bool(self.value)


def _written_in(block: Mapping[str, Any], source: str) -> dict[str, Any]:
    """The request settings of *block*, each with *source*; ``vendor_params`` key by key."""
    written: dict[str, Any] = {}
    for key, value in block.items():
        if key == VENDOR_PARAMS_KEY:
            if isinstance(value, dict):  # The project's block is checked after this.
                written[key] = {name: _Written(param, source) for name, param in value.items()}
        elif key in _REQUEST_SETTINGS:
            written[key] = _Written(value, source)
    return written


def _sources_for(
    agent: dict[str, Any], own: dict[str, Any], defaults: dict[str, Any], block: VendorSettings
) -> dict[str, str]:
    """The source of each request setting of *agent*; a setting that no block writes has none.

    The steps of the expander run again, on values that carry their source: no order of
    precedence is written twice.
    """
    traced: dict[str, Any] = {}
    inherit_simple_fields(traced, own, defaults)
    apply_vendor_settings(traced, own, block)
    if agent.get("api_key") and not traced["api_key"]:
        traced["api_key"] = _Written(None, f"usual variable of '{agent['model_vendor']}'")
    params = action_vendor_params(own, defaults, block.vendor_params) or {}
    traced.update({f"{VENDOR_PARAMS_KEY}.{key}": param for key, param in params.items()})
    return {key: value.source for key, value in traced.items() if isinstance(value, _Written)}


def _setting_sources(
    config: dict[str, Any],
    agents: list[dict[str, Any]],
    project_defaults: dict[str, Any],
    workflow_defaults: dict[str, Any],
    vendor_blocks: dict[str, str],
) -> dict[str, dict[str, str]]:
    """The block each request setting comes from, by the name of the LLM action.

    *config* is what the expander made *agents* from. *vendor_blocks* maps a vendor to the
    name it has under ``vendors:``.
    """
    from agent_actions.output.response.expander import ActionExpander

    defaults = merge_workflow_defaults(
        _written_in(project_defaults, "default_agent_config"),
        _written_in(workflow_defaults, f"defaults of workflow '{config['name']}'"),
    )
    actions = {action["name"]: action for action in config["actions"]}
    sources: dict[str, dict[str, str]] = {}
    for agent in agents:
        action = actions.get(agent["agent_type"])
        if action is None or agent.get("kind") in {"tool", "hitl"}:
            continue
        vendor = str(agent.get("model_vendor"))
        inherited, include = defaults, ActionExpander.include_defaults(action)
        if include:
            source = f"defaults of include '{action['_include']['instance']}'"
            inherited = layered_defaults(defaults, _written_in(include, source))
        settings = config["vendors"].get(vendor, NO_SETTINGS)
        given = {key: value for key, value in settings if value is not None}
        block = settings.model_copy(
            update=_written_in(given, f"vendors.{vendor_blocks.get(vendor)}")
        )
        sources[agent["agent_type"]] = _sources_for(
            agent, _written_in(action, "action"), inherited, block
        )
    return sources


def _refuse_or_raise(block: Any, surface: str, operation: str) -> None:
    """Raise the framework's own error for a misplaced context_scope directive."""
    try:
        refuse_context_scope_siblings(block, surface)
    except ValueError as e:
        raise ConfigurationError(str(e), context={"operation": operation}) from e


def _refuse_undeclared_or_raise(project_defaults: Any, operation: str) -> None:
    """Raise the framework's own error for a `default_agent_config:` key nothing takes."""
    from agent_actions.output.response.config_schema import (
        refuse_undeclared_default_agent_keys,
    )

    try:
        refuse_undeclared_default_agent_keys(project_defaults)
    except ValueError as e:
        raise ConfigurationError(str(e), context={"operation": operation}) from e


class ConfigManager:
    def __init__(
        self,
        constructor_path: str,
        default_path: str,
        project_root: Path | None = None,
        rendered_workflow: str | None = None,
    ):
        """``rendered_workflow`` is the workflow file already rendered; given it, no render
        runs."""
        self.constructor_path = constructor_path
        self.default_path = default_path
        self.project_root = project_root
        self.rendered_workflow = rendered_workflow
        self.user_config: dict[str, Any] | None = None
        self.default_config: dict[str, Any] | None = None
        self.agent_name: str | None = None
        self.agent_configs: dict[str, AgentConfig] = {}
        self.execution_order: list[str] = []
        # The block that each request setting comes from, by the name of the LLM action.
        self.setting_sources: dict[str, dict[str, str]] = {}
        self.tool_path: list[str] | None = None
        self.template_dir = str(resolve_project_root(project_root) / "templates")

    def _load_single_config(
        self, config_path: str, config_type: str, rendered: str | None = None
    ) -> tuple[dict[str, Any], str]:
        """Parse *rendered*, or render *config_path* first; return the config and the text.

        *config_type* names the file in events and errors ("workflow", "default").
        Every failure is raised as a ``ConfigurationError``.
        """
        from agent_actions.prompt.render_workflow import render_pipeline_with_templates

        fire_event(ConfigLoadStartEvent(config_file=str(config_path)))
        try:
            if rendered is None:
                rendered = render_pipeline_with_templates(
                    config_path,
                    self.template_dir,
                    project_root=self.project_root,
                    workflow=config_type == "workflow",
                )
            loaded = yaml.safe_load(rendered)
            if not isinstance(loaded, dict):
                config_name = Path(config_path).name
                raise ConfigurationError(
                    f"{config_type.capitalize()} config '{config_name}' must be a YAML mapping, "
                    f"got {type(loaded).__name__}",
                    context={
                        "config_path": str(config_path),
                        "operation": f"load_{config_type}_config",
                        "parsed_type": type(loaded).__name__,
                    },
                )
            fire_event(ConfigLoadEvent(config_file=str(config_path), config_type=config_type))
            return loaded, rendered
        except TemplateRenderingError as e:
            config_name = Path(config_path).name
            raise ConfigurationError(
                f"Jinja2 template error in {config_type} config '{config_name}': {e}",
                context={
                    "config_path": str(config_path),
                    "operation": "template_rendering",
                },
                cause=e,
            ) from e
        except ConfigurationError:
            raise
        except yaml.YAMLError as e:
            config_name = Path(config_path).name
            raise ConfigurationError(
                f"Invalid YAML in {config_type} config '{config_name}': {e}",
                context={"config_path": str(config_path), "operation": "parse_yaml"},
                cause=e,
            ) from e
        except Exception as e:
            config_name = Path(config_path).name
            raise ConfigurationError(
                f"Failed to load {config_type} config '{config_name}': {type(e).__name__}: {e}",
                context={
                    "config_path": str(config_path),
                    "operation": f"load_{config_type}_config",
                },
                cause=e,
            ) from e

    def load_configs(self):
        self.user_config, self.rendered_workflow = self._load_single_config(
            self.constructor_path, "workflow", self.rendered_workflow
        )
        if self.default_path:
            self.default_config, _ = self._load_single_config(self.default_path, "default")
        # Resolve tool_path with priority: workflow > default > project config
        user_tool_path = None
        if isinstance(self.user_config, dict):
            user_tool_path = self.user_config.get("tool_path")
        default_tool_path = None
        if isinstance(self.default_config, dict):
            default_tool_path = self.default_config.get("tool_path")

        # Also check project config (agent_actions.yml) as fallback
        project_tool_path = None
        try:
            path_manager = PathManager(project_root=self.project_root)
            project_root = path_manager.get_project_root()
            project_config = load_project_config(project_root)
            project_tool_path = project_config.get("tool_path")
        except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError) as e:
            logger.debug("Could not resolve tool_path from project config: %s", e)

        # Priority: workflow config > default config > project config
        # Normalize to list[str] so downstream iteration is always safe.
        raw = user_tool_path or default_tool_path or project_tool_path
        if raw is not None:
            self.tool_path = [raw] if isinstance(raw, str) else list(raw)
        else:
            self.tool_path = ["tools"]
            logger.info("No tool_path configured; defaulting to 'tools/'")

    def find_agent_name(self, config: dict[str, Any]) -> str:
        """Find the name of the agent from the configuration."""
        if not isinstance(config, dict) or not config:
            raise ConfigurationError(
                "Cannot find agent name: configuration is empty or not a mapping",
                context={"config_type": type(config).__name__},
            )
        if "name" not in config:
            raise ConfigurationError(
                "Workflow configuration has no 'name' key",
                context={"config_path": str(self.constructor_path)},
            )
        return str(config["name"])

    def validate_agent_name(self) -> None:
        if self.user_config is None:
            raise RuntimeError(
                "user_config is None: load_configs() must be called before validate_agent_name()"
            )
        self.agent_name = self.find_agent_name(self.user_config)
        config_filename = Path(self.constructor_path).stem
        if self.agent_name != config_filename:
            raise ConfigurationError(
                "Workflow 'name' does not match the filename",
                context={
                    "agent_name": self.agent_name,
                    "config_filename": config_filename,
                    "operation": "validate_agent_name",
                },
            )

    def get_user_agents(self) -> list[dict[str, Any]]:
        from agent_actions.output.response.expander import ActionExpander
        from agent_actions.output.response.expander_merge import (
            drop_inherited_suite_judges,
            observe_suite_judge_context_refs,
        )

        if self.user_config is None:
            raise RuntimeError(
                "user_config is None: load_configs() must be called before get_user_agents()"
            )
        # A raise below must not leave the endpoints and vendor settings of an earlier project.
        clear_project_endpoints()
        clear_project_vendor_settings()
        project_root: Path | None = None
        try:
            path_manager = PathManager(project_root=self.project_root)
            project_root = path_manager.get_project_root()
            project_config = load_project_config(project_root)
            project_defaults = project_action_defaults(project_config)
        except (FileNotFoundError, ProjectRootNotFoundError):
            project_config = {}
            project_defaults = {}
        except (yaml.YAMLError, OSError, ConfigValidationError) as e:
            raise ConfigurationError(
                "Failed to load project defaults",
                context={
                    "config_path": str(self.constructor_path),
                    "operation": "load_project_defaults",
                },
                cause=e,
            ) from e
        # Beside its reader, like default_agent_config above: the plain loader
        # stays a dict read, and a refusal names the endpoint and the key itself.
        load_project_endpoints(project_config)
        vendors = load_project_vendor_settings(project_config)
        # Validate entire workflow config (actions, defaults, duplicates,
        # dangling deps, circular deps) in one pass via Pydantic.
        try:
            workflow = WorkflowConfig.model_validate(self.user_config)
        except ValidationError as e:
            raise self._invalid_workflow(e, self.user_config.get("name", "unknown")) from e

        validated_actions = [
            action.model_dump(mode="python", exclude_unset=True, by_alias=True)
            for action in workflow.actions
        ]
        workflow_defaults = dump_defaults(workflow.defaults)
        merged_defaults = merge_workflow_defaults(project_defaults, workflow_defaults)
        workflow_name = workflow.name
        config_for_expander = {
            "name": workflow_name,
            "actions": validated_actions,
            "defaults": merged_defaults,
            "vendors": vendors,
        }

        if vendors:
            _warn_of_overruled_defaults(config_for_expander, workflow_defaults, vendors)

        agent_config_map = ActionExpander.expand_actions_to_agents(config_for_expander)
        expanded = agent_config_map.get(workflow_name, [])
        # Here, not at the _project_root stamp: dependency inference runs before it.
        drop_inherited_suite_judges(expanded, project_root)
        observe_suite_judge_context_refs(expanded, project_root)
        vendor_blocks = {
            canonical_vendor(name): name for name in project_config.get("vendors") or {}
        }
        self.setting_sources = _setting_sources(
            config_for_expander, expanded, project_defaults, workflow_defaults, vendor_blocks
        )
        return expanded

    def _invalid_workflow(self, error: ValidationError, workflow_name: str) -> ConfigurationError:
        field_errors = [
            {
                "field": ".".join(str(x) for x in err["loc"]),
                "message": err["msg"],
                "type": err["type"],
            }
            for err in error.errors()
        ][:10]
        return ConfigurationError(
            "Workflow configuration is invalid",
            context={
                "config_path": str(self.constructor_path),
                "workflow_name": workflow_name,
                "validation_errors": field_errors,
            },
            cause=error,
        )

    def merge_agent_configs(self, user_agents: list[dict[str, Any]]) -> None:
        from agent_actions.output.response.config_schema import AgentConfig

        default_agent_config = project_agent_config(self.default_config or {})
        for agent in user_agents:
            try:
                agent_model = AgentConfig.model_validate(agent)
            except ValidationError as e:
                raise ConfigurationError(
                    "Invalid agent configuration",
                    context={
                        "agent_type": agent.get("agent_type") or "NOT_SET",
                        "operation": "merge_agent_configs",
                    },
                    cause=e,
                ) from e
            agent_type = agent_model.agent_type
            base = {**default_agent_config}
            # Add root-level tool_path to agent config for dispatch_task() support
            if self.tool_path:
                base["tool_path"] = self.tool_path
            merged_dict = merge_over_agent_defaults(
                base, agent_model.model_dump(exclude_unset=True)
            )
            merged_agent_config = AgentConfig.model_validate(merged_dict)
            self.agent_configs[agent_type] = merged_agent_config

    def determine_execution_order(self) -> None:
        """Determine execution order of agents based on their dependencies.

        Uses auto-inferred dependencies from context_scope to build the execution graph.
        Only considers is_operational agents.
        """
        from agent_actions.input.context.normalizer import normalize_all_agent_configs
        from agent_actions.output.response.config_schema import AgentConfig
        from agent_actions.prompt.context.scope_inference import infer_dependencies
        from agent_actions.utils.graph_utils import topological_sort

        # Normalize context_scope BEFORE dependency inference so that
        # infer_dependencies sees concrete versioned refs, not base names.
        agent_configs_dict = {
            agent_type: config.model_dump() for agent_type, config in self.agent_configs.items()
        }
        normalize_all_agent_configs(agent_configs_dict)

        for agent_type, config_dict in agent_configs_dict.items():
            self.agent_configs[agent_type] = AgentConfig.model_validate(config_dict)

        workflow_actions = list(self.agent_configs.keys())

        dependency_graph = {}
        for agent_type, config in self.agent_configs.items():
            if config.is_operational:
                try:
                    input_sources, context_sources = infer_dependencies(
                        config.model_dump(), workflow_actions, agent_type
                    )
                    all_deps: list[Any] = input_sources + context_sources
                except Exception as e:
                    logger.warning(
                        "Dependency inference failed for %s, using explicit deps: %s",
                        agent_type,
                        e,
                        exc_info=True,
                    )
                    all_deps = list(config.dependencies)

                dependencies = [
                    dep
                    for dep in all_deps
                    if isinstance(dep, str)
                    and dep in self.agent_configs
                    and self.agent_configs[dep].is_operational
                ]
                dependency_graph[agent_type] = dependencies
        self.execution_order = topological_sort(dependency_graph)

    def get_all_agent_configs_as_dicts(self) -> dict[str, dict[str, Any]]:
        """Get all agent configurations as dictionaries for backward compatibility."""
        result = {}
        for agent_type, config in self.agent_configs.items():
            config_dict = config.model_dump()

            # Required for LLM actions — fail fast instead of masking with "".
            # tool/hitl kinds get model_vendor overridden below, so skip them.
            kind = config_dict.get("kind")
            if kind not in ("tool", "hitl"):
                if not config_dict.get("model_vendor"):
                    raise ConfigurationError(
                        f"Action '{agent_type}' is missing required field 'model_vendor'",
                        context={"action_name": agent_type, "missing_fields": ["model_vendor"]},
                    )

            # Optional fields — default None → "" to satisfy downstream
            # string expectations (e.g., template rendering, empty conditionals).
            optional_string_defaults = {
                "conditional_clause": "",
                "granularity": get_default("granularity"),
                "run_mode": get_default("run_mode"),
                "prompt": "",
                "schema_name": "",
                "code_path": "",
            }
            for field, default_value in optional_string_defaults.items():
                if field in config_dict and config_dict[field] is None:
                    if default_value != "":
                        logger.debug(
                            "Config coercion: '%s' defaulting to '%s'",
                            field,
                            default_value,
                        )
                    config_dict[field] = default_value

            # Normalize kind to model_vendor for tool and hitl actions.
            # This intentionally overrides inherited/default vendors (e.g., openai)
            # so kind-specific actions always route to the correct client.
            if config_dict.get("kind") == "tool":
                config_dict["model_vendor"] = "tool"
            if config_dict.get("kind") == "hitl":
                config_dict["model_vendor"] = "hitl"

            result[agent_type] = config_dict
        return result
