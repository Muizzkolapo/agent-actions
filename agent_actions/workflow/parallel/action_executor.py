"""
Action-level execution orchestration module.
"""

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent_actions.config import sandbox
from agent_actions.errors import ProviderQuotaStop, WorkflowError, get_error_detail
from agent_actions.llm.config.vendor import effective_run_mode, runs_in_batch
from agent_actions.logging.core.manager import fire_event, get_manager
from agent_actions.logging.diagnostics import DIAGNOSTIC
from agent_actions.logging.events import ActionCompleteEvent, ActionFailedEvent, ActionStartEvent
from agent_actions.utils.constants import DEFAULT_ACTION_KIND
from agent_actions.workflow.execution_events import fire_step_complete, fire_step_start
from agent_actions.workflow.executor import ExecutionMetrics
from agent_actions.workflow.managers.state import COMPLETED_STATUSES

logger = logging.getLogger(__name__)


@dataclass
class ParallelExecutionParams:
    """Parameters for executing parallel actions."""

    pending_actions: list[str]
    action_indices: dict
    action_executor: Any
    concurrency_limit: int
    level_idx: int
    batch_preparation_concurrency: int | None = None
    # The batch actions of the level that prepare, not collect: only they are limited.
    batch_preparing: frozenset[str] = field(default_factory=frozenset)


@dataclass
class LevelExecutionParams:
    """Parameters for executing a level."""

    level_idx: int
    level_actions: list[str]
    action_indices: dict[str, int]
    state_manager: Any
    action_executor: Any
    total_steps: int
    concurrency_limit: int = 5
    batch_preparation_concurrency: int | None = None


class ActionLevelOrchestrator:
    """Orchestrates action execution by dependency levels."""

    def __init__(
        self,
        execution_order: list[str],
        action_configs: dict[str, dict[str, Any]],
    ):
        """Initialize level orchestrator."""
        self.execution_order = execution_order
        self.action_configs = action_configs
        # The actions of the level last started, for naming what a run died in.
        self.in_flight: list[str] = []

    def _build_version_base_name_map(self) -> dict[str, list[str]]:
        """Build a mapping from version base names to their expanded action names."""
        version_base_map: dict[str, list[str]] = {}
        for action_name in self.execution_order:
            config = self.action_configs[action_name]
            if config.get("is_versioned_agent"):
                base_name = config.get("version_base_name")
                if base_name:
                    if base_name not in version_base_map:
                        version_base_map[base_name] = []
                    version_base_map[base_name].append(action_name)
        return version_base_map

    def _expand_version_dependencies(
        self, dependencies: list[str], version_base_map: dict[str, list[str]]
    ) -> list[str]:
        """Expand dependencies that reference version base names to their expanded variants."""
        expanded = []
        for dep in dependencies:
            if dep in version_base_map:
                # Dependency references a version base name - expand to all variants
                expanded.extend(version_base_map[dep])
            else:
                # Regular dependency - keep as-is
                expanded.append(dep)
        return expanded

    def _direct_dependencies(self) -> dict[str, list[str]]:
        """Each action's ``dependencies`` in this run, a version base meaning every version."""
        version_base_map = self._build_version_base_name_map()
        execution_set = set(self.execution_order)

        deps_map = {}
        for action in self.execution_order:
            raw_deps = [
                d
                for d in self.action_configs[action].get("dependencies", [])
                if isinstance(d, str)
            ]
            expanded_deps = self._expand_version_dependencies(raw_deps, version_base_map)
            # Filter out dependencies not in execution_order (e.g. version base names)
            deps_map[action] = [d for d in expanded_deps if d in execution_set]
        return deps_map

    def upstream_actions(self, levels: list[list[str]]) -> dict[str, list[str]]:
        """Each action's ancestors through ``dependencies``, in the order *levels* runs them.

        Not every action of an earlier level: one beside an action, or under another
        start node, never reaches its records.
        """
        deps_map = self._direct_dependencies()
        reached: dict[str, set[str]] = {}
        upstream: dict[str, list[str]] = {}
        earlier: list[str] = []
        for level in levels:
            for action in level:
                reached[action] = set(deps_map[action]).union(
                    *(reached[dep] for dep in deps_map[action])
                )
                upstream[action] = [a for a in earlier if a in reached[action]]
            earlier.extend(level)
        return upstream

    def compute_execution_levels(self) -> list[list[str]]:
        """Compute execution levels from dependency graph.

        Raises:
            WorkflowError: If circular dependencies are detected.
        """
        deps_map = self._direct_dependencies()

        levels = []
        assigned: set[str] = set()

        while len(assigned) < len(self.execution_order):
            # Find actions whose dependencies are all satisfied
            current_level = [
                action
                for action in self.execution_order
                if action not in assigned and all(dep in assigned for dep in deps_map[action])
            ]

            if not current_level:
                remaining_actions = set(self.execution_order) - assigned
                unsatisfied_deps = {
                    action: [dep for dep in deps_map[action] if dep not in assigned]
                    for action in remaining_actions
                }

                error_details = "\n".join(
                    [
                        f"  - {action} waiting for: {', '.join(deps)}"
                        for action, deps in unsatisfied_deps.items()
                    ]
                )

                raise WorkflowError(
                    f"Circular dependency detected - cannot compute execution levels.\n\n"
                    f"Actions blocked:\n{error_details}",
                    {
                        "error_type": "circular_dependency",
                        "assigned": list(assigned),
                        "remaining": list(remaining_actions),
                        "unsatisfied_dependencies": unsatisfied_deps,
                    },
                )

            levels.append(current_level)
            assigned.update(current_level)

        return levels

    def should_use_parallel_execution(self) -> bool:
        """Return True if any execution level has more than 1 action."""
        levels = self.compute_execution_levels()
        return any(len(level) > 1 for level in levels)

    async def _execute_single_action(
        self, action_name: str, action_indices: dict, action_executor
    ):
        """Execute a single action asynchronously."""
        original_idx = action_indices[action_name]
        action_config = self.action_configs[action_name]
        is_last = original_idx == len(self.execution_order) - 1
        total_actions = len(self.execution_order)

        with get_manager().context(action_name=action_name, action_index=original_idx):
            self._fire_start_event(action_name, original_idx, total_actions)
            result = await action_executor.execute_action_async(
                action_name,
                action_idx=original_idx,
                action_config=action_config,
                is_last_action=is_last,
            )

            run_mode = effective_run_mode(action_config)
            self._fire_action_result_event(
                action_name, original_idx, total_actions, result, run_mode
            )

        if not result.success:
            logger.warning("Action '%s' failed: %s", action_name, result.error, extra=DIAGNOSTIC)

    async def _execute_parallel_actions(self, params: ParallelExecutionParams):
        """Execute multiple actions in parallel."""
        semaphore = asyncio.Semaphore(params.concurrency_limit)
        batch_slots = (
            asyncio.Semaphore(params.batch_preparation_concurrency)
            if params.batch_preparation_concurrency
            else None
        )

        total_actions = len(self.execution_order)

        async def run_with_limit(action):
            """Run action with semaphore limit, firing events on completion."""
            original_idx = params.action_indices[action]
            action_config = self.action_configs[action]
            is_last = original_idx == len(self.execution_order) - 1

            # gather runs each coroutine as a task with its own copy of the context,
            # so this label reaches only the events this action fires, its worker
            # threads included.
            # Taken before the step's own slot, so a batch action waiting for its turn
            # to prepare holds no slot an online action could run in.
            batch_slot: contextlib.AbstractAsyncContextManager[Any] = (
                batch_slots
                if batch_slots is not None and action in params.batch_preparing
                else contextlib.nullcontext()
            )
            with get_manager().context(action_name=action, action_index=original_idx):
                async with batch_slot, semaphore:
                    self._fire_start_event(action, original_idx, total_actions)
                    try:
                        result = await params.action_executor.execute_action_async(
                            action,
                            action_idx=original_idx,
                            action_config=action_config,
                            is_last_action=is_last,
                        )
                    except Exception as exc:
                        fire_event(
                            ActionFailedEvent(
                                action_name=action,
                                action_index=original_idx,
                                total_actions=total_actions,
                                error_message=str(exc),
                                error_detail=get_error_detail(exc),
                                error_type=type(exc).__name__,
                                mode=effective_run_mode(action_config),
                            )
                        )
                        raise

                    run_mode = effective_run_mode(action_config)
                    self._fire_action_result_event(
                        action, original_idx, total_actions, result, run_mode
                    )
                    return result

        tasks = [run_with_limit(action) for action in params.pending_actions]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        errors = []
        raised: list[tuple[str, BaseException]] = []
        for action, result in zip(params.pending_actions, results, strict=True):
            if isinstance(result, ProviderQuotaStop):
                # Not a failure of the action: it ends the run, which reports it once.
                raised.append((action, result))
            elif isinstance(result, BaseException):
                errors.append((action, result))
                raised.append((action, result))
            elif not result.success:
                errors.append((action, result.error))

        if errors:
            error_details = "\n".join([f"  - {action}: {exc!s}" for action, exc in errors])
            logger.warning(
                "Level %d: %d action(s) failed:\n%s",
                params.level_idx,
                len(errors),
                error_details,
            )

        if raised:
            self._end_level_on(raised)

    def _end_level_on(self, raised: list[tuple[str, BaseException]]) -> None:
        """Raise what escaped an action's run, so it ends the run as in sequential mode.

        An exception here never reached the handler that fails an action and skips
        its readers. One raised as the action's work began has marked it failed with
        that error; the run's error handler sweeps any other left ``running`` to failed.
        An interrupt goes first: it is not an error of the action beside it.
        """
        self.in_flight = [action for action, _ in raised]
        interrupts = [exc for _, exc in raised if not isinstance(exc, Exception)]
        raise (interrupts or [exc for _, exc in raised])[0]

    def _fire_start_event(self, action_name: str, idx: int, total: int) -> None:
        fire_event(
            ActionStartEvent(
                action_name=action_name,
                action_index=idx,
                total_actions=total,
                mode=effective_run_mode(self.action_configs[action_name]),
            )
        )

    def _fire_action_result_event(
        self, action_name: str, idx: int, total: int, result, run_mode: str = ""
    ):
        """Fire action complete or failed event for an execution result."""
        # Consolidate the metrics-None guard once at the top so downstream
        # references read uniformly.  Older paths used three different
        # idioms for the same check on consecutive lines.
        metrics = result.metrics if result.metrics is not None else ExecutionMetrics()
        if result.success and result.status in COMPLETED_STATUSES:
            tokens = metrics.tokens if metrics.tokens else {}
            config = self.action_configs.get(action_name, {})
            fire_event(
                ActionCompleteEvent(
                    action_name=action_name,
                    action_index=idx,
                    total_actions=total,
                    execution_time=metrics.duration,
                    output_path=result.output_folder or "",
                    record_count=metrics.record_count,
                    guard_skipped=metrics.guard_skipped,
                    checks_failed=metrics.checks_failed,
                    cases=metrics.cases or {},
                    tokens=tokens,
                    mode=run_mode,
                    model_vendor=config.get("model_vendor") or "",
                    model_name=config.get("model_name") or "",
                    kind=config.get("kind") or DEFAULT_ACTION_KIND,
                    stubbed=sandbox.stubs(action_name),
                )
            )
        elif not result.success:
            fire_event(
                ActionFailedEvent(
                    action_name=action_name,
                    action_index=idx,
                    total_actions=total,
                    error_message=str(result.error) if result.error else "",
                    error_detail=get_error_detail(result.error) if result.error else "",
                    error_type=type(result.error).__name__ if result.error else "",
                    execution_time=metrics.duration,
                    mode=run_mode,
                )
            )
        # batch_submitted is neither completed nor a failure, so no action-level
        # event fires here. submission.py raises the BatchSubmittedEvent.

    def _check_batch_status(
        self, level_idx: int, level_actions: list[str], state_manager, batch_pending: list[str]
    ) -> bool:
        """Return False when batch jobs are still pending for this level."""
        if batch_pending:
            # Log partial failures but don't raise — circuit breaker handles cascade
            failed_actions = state_manager.get_failed_actions(level_actions)
            if failed_actions:
                logger.warning(
                    "Level %d: %s failed while batch jobs pending for %s",
                    level_idx,
                    ", ".join(failed_actions),
                    ", ".join(batch_pending),
                )

            return False  # Level not complete

        return True  # No batch pending

    async def execute_level_async(self, params: LevelExecutionParams) -> bool:
        """Execute all actions in a level asynchronously.

        Returns:
            True if level completed, False if batch jobs pending.

        Failed actions are logged but do not raise — the circuit breaker
        in ActionExecutor handles downstream skipping. An exception that escaped
        an action's run is raised once the level's other actions finish.
        """
        start_time = datetime.now()

        # Verify that every "completed" action in this level still has its output
        # in the storage backend.  If the DB was cleared or the backend was swapped
        # since the last run, _verify_completion_status resets the action to
        # "pending" so it re-runs before its downstream dependents need the data.
        # Without this, the completed-action early-return in execute_action_async
        # is unreachable (get_pending_actions filters them out first), making the
        # verification logic dead code and causing downstream "not found" failures.
        for action_name in params.level_actions:
            if params.state_manager.is_completed(action_name):
                params.action_executor.verify_completion_status(action_name)

        # Filter to pending actions only (verification above may have reset some)
        pending_actions = params.state_manager.get_pending_actions(params.level_actions)
        kept = [a for a in params.level_actions if params.state_manager.is_completed(a)]
        if kept:
            params.action_executor.track_kept(*kept)
        self.in_flight = list(pending_actions)

        fire_step_start(
            params.level_idx, params.total_steps, params.level_actions, pending_actions
        )

        # A step that opened must close, or every consumer pairing the two is
        # left unbalanced by an action that raised or a Ctrl-C.
        batch_pending: list[str] = []
        try:
            if not pending_actions:
                return True

            if len(pending_actions) == 1:
                await self._execute_single_action(
                    pending_actions[0], params.action_indices, params.action_executor
                )
            else:
                await self._execute_parallel_actions(
                    ParallelExecutionParams(
                        pending_actions=pending_actions,
                        action_indices=params.action_indices,
                        action_executor=params.action_executor,
                        concurrency_limit=params.concurrency_limit,
                        level_idx=params.level_idx,
                        batch_preparation_concurrency=params.batch_preparation_concurrency,
                        batch_preparing=frozenset(
                            action
                            for action in pending_actions
                            if runs_in_batch(self.action_configs[action])
                            and not params.state_manager.is_batch_submitted(action)
                        ),
                    )
                )

            batch_pending = params.state_manager.get_batch_submitted_actions(params.level_actions)
            return self._check_batch_status(
                params.level_idx, params.level_actions, params.state_manager, batch_pending
            )
        finally:
            fire_step_complete(
                params.level_idx,
                params.total_steps,
                (datetime.now() - start_time).total_seconds(),
                params.level_actions,
                params.state_manager,
                batch_pending=batch_pending,
            )
