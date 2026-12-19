"""Config loading, schema validation, and UDF discovery for workflow initialization."""

import logging
from pathlib import Path
from typing import Any

from rich.console import Console

from agent_actions.config import sandbox
from agent_actions.config.manager import ConfigManager
from agent_actions.config.model_override import apply_model_overrides
from agent_actions.errors import UDFLoadError, enrich_exception_context
from agent_actions.input.loaders.udf import discover_udfs
from agent_actions.llm.providers.batch_base import batch_request_cap_from_environment
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events import (
    UDFDiscoveryCompleteEvent,
    UDFDiscoveryStartEvent,
    WorkflowInitializationStartEvent,
)
from agent_actions.tune import override as tune_override
from agent_actions.utils.limits import FILE_LIMIT_KEY, RECORD_LIMIT_KEY, check_environment
from agent_actions.utils.udf_management.registry import record_skipped_tool_files
from agent_actions.workflow.models import WorkflowMetadata, WorkflowRuntimeConfig

logger = logging.getLogger(__name__)


def _run_config_stage(fn: Any, stage: str, workflow_name: str, *args: Any) -> Any:
    """Call *fn* and enrich any exception with the workflow and the failing stage name.

    Uses ``pipeline_stage`` instead of ``operation`` so inner handlers
    (e.g. ``_load_single_config`` setting ``operation: template_rendering``)
    are not overwritten.
    """
    try:
        return fn(*args)
    except Exception as e:
        logger.debug("Config stage '%s' failed for agent '%s': %s", stage, workflow_name, e)
        enrich_exception_context(e, agent=workflow_name, pipeline_stage=stage)
        raise


def load_workflow_configs(
    config: WorkflowRuntimeConfig,
    console: Console,
    fire_events: bool = True,
) -> WorkflowMetadata:
    """Run the config pipeline. ``fire_events=False`` for read-only callers
    (inspect CLI): no file ever sees these events (LoggerFactory only attaches
    a run-log file handler when a workflow run supplies ``output_dir``) — this
    only silences the initialization/UDF-discovery banner on `-v` consoles."""
    # The config file is named for its workflow, so the name is known before the file
    # renders; a file whose own name differs is refused before its actions load.
    workflow_name = Path(config.paths.constructor_path).stem
    if fire_events:
        fire_event(WorkflowInitializationStartEvent(workflow_name=workflow_name))

    if config.manager is None:
        config.manager = ConfigManager(
            config.paths.constructor_path,
            config.paths.default_path,
            project_root=config.project_root,
            rendered_workflow=config.rendered_workflow,
        )

    manager = config.manager
    _run_config_stage(manager.load_configs, "load_configs", workflow_name)
    _run_config_stage(manager.validate_agent_name, "validate_agent_name", workflow_name)
    # Discover UDFs BEFORE expanding actions (which needs UDF metadata)
    discover_workflow_udfs(config, console, fire_events=fire_events)

    user_agents = _run_config_stage(manager.get_user_agents, "get_user_agents", workflow_name)
    user_agents = tune_override.keep_only(user_agents)
    _run_config_stage(
        manager.merge_agent_configs, "merge_agent_configs", workflow_name, user_agents
    )

    _run_config_stage(
        manager.determine_execution_order,
        "determine_execution_order",
        workflow_name,
    )

    check_environment()
    # Only judge batches read it, and they go out after the main batch is paid for.
    batch_request_cap_from_environment()

    execution_order = manager.execution_order
    action_configs = manager.get_all_agent_configs_as_dicts()
    if config.model_overrides:
        apply_model_overrides(action_configs, config.model_overrides, workflow_name)
    tune_override.apply(action_configs)
    if sandbox.is_active():
        mocked = sandbox.point_at_mock(action_configs)
        sandbox.load_scenario(
            config.project_root, mocked, sandbox.tool_actions(action_configs), workflow_name
        )
    action_indices = {action: i for i, action in enumerate(execution_order)}

    # Add idx and workflow_config_path fields to each action config
    for action_name, action_config in action_configs.items():
        # Skip None configs (defensive check for malformed dictionaries)
        if action_config is None:
            continue
        if action_name in action_indices:
            action_config["idx"] = action_indices[action_name]
        # Add workflow config path for static data loading
        action_config["workflow_config_path"] = config.paths.constructor_path
        # Named suites resolve through the schema route at execution time,
        # which needs the project root.
        if config.project_root:
            action_config["_project_root"] = str(config.project_root)
        # A limit asked for on this run applies to every action, including those
        # that configure none of their own.
        if config.record_limit is not None:
            action_config[RECORD_LIMIT_KEY] = config.record_limit
        if config.file_limit is not None:
            action_config[FILE_LIMIT_KEY] = config.file_limit

    return WorkflowMetadata(
        agent_name=manager.agent_name,
        execution_order=execution_order,
        action_indices=action_indices,
        action_configs=action_configs,
    )


def discover_workflow_udfs(
    config: WorkflowRuntimeConfig,
    console: Console,
    fire_events: bool = True,
) -> None:
    """Discover user-defined functions from configured paths."""
    total_udfs = 0
    if config.paths.user_code_path:
        total_udfs = _discover_udfs_from_path(
            config.paths.user_code_path, config.project_root, console, fire_events=fire_events
        )
    elif config.manager and config.manager.tool_path:
        for path in config.manager.tool_path:
            count = _discover_udfs_from_path(
                path, config.project_root, console, fire_events=fire_events
            )
            total_udfs += count

    if total_udfs > 0:
        label = "Tool" if total_udfs == 1 else "Tools"
        console.print(f"[green]\u2705 Discovered {total_udfs} {label}[/green]")
        if fire_events:
            fire_event(UDFDiscoveryCompleteEvent(total_udfs=total_udfs))


def _discover_udfs_from_path(
    path: str,
    project_root: Path | None,
    console: Console,
    fire_events: bool = True,
) -> int:
    """Discover UDFs from a specific path."""
    p = Path(path)
    if p.is_absolute():
        abs_path = p
    elif project_root:
        abs_path = (project_root / p).resolve()
    else:
        abs_path = p.absolute()

    if not (abs_path.exists() and abs_path.is_dir()):
        # WARN (not raise) so optional tool_paths still skip cleanly, but a
        # typo'd path is visible at default log level instead of silently
        # loading zero UDFs and failing later with "function not found".
        logger.warning(
            "Skipping UDF discovery: configured tool path does not exist or is not a "
            "directory: %s",
            abs_path,
        )
        return 0

    if fire_events:
        fire_event(UDFDiscoveryStartEvent(search_path=str(abs_path)))
    # Project-relative when possible — absolute paths in the banner wrap
    # onto multiple lines on narrow terminals.
    display_path = str(abs_path)
    if project_root is not None:
        try:
            display_path = f"./{abs_path.relative_to(project_root)}"
        except ValueError:
            pass
    console.print(
        f"[cyan]\U0001f50d Discovering tools in {display_path}...[/cyan]", soft_wrap=True
    )
    skipped: list[UDFLoadError] = []
    try:
        registry = discover_udfs(abs_path, skipped=skipped)
    except UDFLoadError as e:
        # Add the configured search path so the formatter can surface it
        # alongside the per-file path UDFLoadError already carries.
        logger.warning("UDF discovery failed in %s: %s", abs_path, e.context.get("error", e))
        enrich_exception_context(
            e,
            pipeline_stage="discover_udfs",
            search_path=str(abs_path),
            requested_path=path,
        )
        raise
    # One broken file must not stop a workflow that uses none of its tools; one that
    # does is refused when its tool is looked up, and that error names the file.
    for failure in skipped:
        logger.warning(
            "Skipped tool file %s: it failed to import (%s). A workflow using a tool from it "
            "fails until it imports.",
            failure.context.get("file"),
            failure.context.get("error"),
        )
    record_skipped_tool_files(
        {str(f.context.get("file")): str(f.context.get("error")) for f in skipped}
    )
    return len(registry)
