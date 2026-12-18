"""Workflow event firing and logging."""

import logging
from collections.abc import Callable
from datetime import datetime

from agent_actions.config import sandbox
from agent_actions.errors import ProviderQuotaStop, get_error_detail
from agent_actions.llm.config.vendor import effective_run_mode
from agent_actions.logging.core.manager import fire_event, get_manager
from agent_actions.logging.events import (
    ActionCompleteEvent,
    ActionFailedEvent,
    ActionSkipEvent,
    ActionStartEvent,
    StepCompleteEvent,
    StepStartEvent,
    WorkflowCompleteEvent,
    WorkflowFailedEvent,
    WorkflowStartEvent,
)
from agent_actions.record.reasons import EXPECTATIONS_FAILED
from agent_actions.storage.backend import DISPOSITION_SUCCESS
from agent_actions.utils.constants import DEFAULT_ACTION_KIND
from agent_actions.utils.memory import peak_rss_mb
from agent_actions.workflow.managers.state import COMPLETED_STATUSES, ActionStatus
from agent_actions.workflow.models import ActionLogParams, WorkflowRuntimeConfig, WorkflowServices

logger = logging.getLogger(__name__)


def fire_step_start(
    step_index: int, total_steps: int, actions: list[str], pending: list[str]
) -> None:
    """Announce a dependency level. Fires even when nothing in it is pending."""
    fire_event(
        StepStartEvent(
            step_index=step_index,
            total_steps=total_steps,
            actions=list(actions),
            pending=list(pending),
        )
    )


def fire_step_complete(
    step_index: int,
    total_steps: int,
    elapsed_time: float,
    actions: list[str],
    state_manager,
    batch_pending: list[str] | None = None,
) -> None:
    """Close a dependency level, tallying its outcomes from the state manager."""
    partial = sum(1 for a in actions if state_manager.is_completed_with_failures(a))
    failed = len(state_manager.get_failed_actions(actions))
    skipped = sum(1 for a in actions if state_manager.is_skipped(a))
    completed = sum(
        1
        for a in actions
        if state_manager.is_completed(a) and not state_manager.is_completed_with_failures(a)
    )

    fire_event(
        StepCompleteEvent(
            step_index=step_index,
            total_steps=total_steps,
            elapsed_time=elapsed_time,
            completed=completed,
            partial=partial,
            skipped=skipped,
            failed=failed,
            # Batch-submitted, interrupted and still-running actions belong to
            # none of the buckets above; without this the tallies silently
            # fail to account for the level.
            unfinished=len(actions) - completed - partial - skipped - failed,
            batch_pending=list(batch_pending or []),
            peak_rss_mb=peak_rss_mb(),
        )
    )


def _holds_a_record(backend, action_name: str) -> bool:
    """Whether a stored file of *action_name* holds a record that is not a tombstone."""
    for relative_path in backend.list_target_files(action_name):
        try:
            rows = backend.read_target(action_name, relative_path)
        except FileNotFoundError:
            continue
        if any(isinstance(row, dict) and not row.get("_tombstone") for row in rows):
            return True
    return False


class WorkflowEventLogger:
    """Encapsulates all event-firing and structured logging for a workflow run."""

    def __init__(
        self,
        agent_name: str,
        execution_order: list,
        config: "WorkflowRuntimeConfig",
        services: "WorkflowServices",
    ):
        self.agent_name = agent_name
        self.execution_order = execution_order
        self.config = config
        self.services = services

    def log_workflow_start(self, workflow_start: datetime, is_async: bool = False):
        """Log workflow start with session separator."""
        correlation_id = get_manager().get_context("correlation_id")
        time_str = workflow_start.strftime("%H:%M:%S.%f")[:-3]
        corr_id = correlation_id[:8] if correlation_id else "unknown"
        separator = f"====== {time_str} | {corr_id} ======"
        logger.debug(separator)

        mode = "async" if is_async else "sequential"

        fire_event(
            WorkflowStartEvent(
                workflow_name=self.agent_name,
                action_count=len(self.execution_order),
                execution_mode=mode,
            )
        )

        logger.debug(
            "Workflow started (%s)",
            mode,
            extra={
                "operation": f"workflow_start_{mode}",
                "workflow_name": self.agent_name,
                "action_count": len(self.execution_order),
            },
        )

    def fire_action_start(
        self, idx: int, action_name: str, total_actions: int, action_config: dict
    ):
        """Fire an ActionStartEvent."""
        fire_event(
            ActionStartEvent(
                action_name=action_name,
                action_index=idx,
                total_actions=total_actions,
                action_type=action_config.get("kind", ""),
                mode=effective_run_mode(action_config),
            )
        )

    def log_action_skip(self, idx: int, action_name: str, total_actions: int, run_mode: str = ""):
        """Log skipped action."""
        fire_event(
            ActionSkipEvent(
                action_name=action_name,
                action_index=idx,
                total_actions=total_actions,
                skip_reason="already completed",
                mode=run_mode,
            )
        )

    def log_action_result(self, params: ActionLogParams):
        """Log action execution result via event system."""
        if params.result.success and params.result.status in COMPLETED_STATUSES:
            tokens = {}
            if hasattr(params.result, "tokens") and params.result.tokens:
                tokens = params.result.tokens
            metrics = getattr(params.result, "metrics", None)
            record_count = metrics.record_count if metrics is not None else 0
            guard_skipped = metrics.guard_skipped if metrics is not None else 0
            checks_failed = metrics.checks_failed if metrics is not None else 0
            cases = (metrics.cases if metrics is not None else None) or {}
            config = params.action_config or {}
            fire_event(
                ActionCompleteEvent(
                    action_name=params.action_name,
                    action_index=params.idx,
                    total_actions=params.total_actions,
                    execution_time=params.duration,
                    output_path=params.result.output_folder or "",
                    record_count=record_count,
                    guard_skipped=guard_skipped,
                    checks_failed=checks_failed,
                    cases=cases,
                    tokens=tokens,
                    mode=params.run_mode,
                    model_vendor=config.get("model_vendor") or "",
                    model_name=config.get("model_name") or "",
                    kind=config.get("kind") or DEFAULT_ACTION_KIND,
                    stubbed=sandbox.stubs(params.action_name),
                )
            )
        elif not params.result.success:
            fire_event(
                ActionFailedEvent(
                    action_name=params.action_name,
                    action_index=params.idx,
                    total_actions=params.total_actions,
                    error_message=str(params.result.error) if params.result.error else "",
                    error_detail=get_error_detail(params.result.error)
                    if params.result.error
                    else "",
                    error_type=type(params.result.error).__name__ if params.result.error else "",
                    execution_time=params.duration,
                    mode=params.run_mode,
                )
            )
        # batch_submitted is neither completed nor a failure, so no action-level
        # event fires here. submission.py raises the BatchSubmittedEvent.

    def finalize_workflow(self, elapsed_time: float = 0.0):
        """Finalize workflow execution."""
        summary = self.services.core.state_manager.get_summary()
        empty = self._final_actions_left_empty()
        if empty:
            logger.warning(
                "No records reached the final output of %s: %s. Every record was filtered, "
                "skipped or failed before it; agac dispositions -w %s --action %s says why",
                self.agent_name,
                ", ".join(empty),
                self.agent_name,
                empty[0],
            )

        fire_event(
            WorkflowCompleteEvent(
                workflow_name=self.agent_name,
                elapsed_time=elapsed_time,
                actions_completed=summary.get("completed", 0),
                actions_partial=summary.get("completed_with_failures", 0),
                actions_skipped=summary.get("skipped", 0),
                actions_failed=summary.get("failed", 0),
                empty_final_actions=empty,
                records_failed_checks=self._records_that_failed_their_checks(),
            )
        )

        if self.services.support.manifest_manager:
            self.services.support.manifest_manager.mark_workflow_completed(
                self.services.core.state_manager.get_status_details
            )

    def _storage_backend(self):
        executor = getattr(self.services.core, "action_executor", None)
        runner = getattr(getattr(executor, "deps", None), "action_runner", None)
        return getattr(runner, "storage_backend", None)

    def _records_that_failed_their_checks(self) -> int:
        """Records the workflow's actions hold that shipped with a failing verdict.

        Read from the store, as the action counts beside it are read from the status
        file: a batch workflow finishes over several runs, and the line must count what
        the earlier runs collected.

        A record of a loop counts once for each action of the branch, by the last
        iteration that ran for it: a record that failed in one iteration and passed in a
        later one did not fail its checks. The loop name repeats the verdict of the
        result action, so it is not counted again.
        """
        from agent_actions.config.loops import instance_name, is_loop_pick, loop_of

        backend = self._storage_backend()
        if backend is None:
            return 0
        executor = getattr(self.services.core, "action_executor", None)
        runner = getattr(getattr(executor, "deps", None), "action_runner", None)
        configs = getattr(runner, "action_configs", None) or {}
        failed = 0
        # (loop, branch action, record) -> (iteration, whether its checks failed there)
        last: dict[tuple[str, str, str], tuple[int, bool]] = {}
        for name in self.execution_order:
            config = configs.get(name)
            loop = loop_of(config)
            if loop is not None and is_loop_pick(config):
                continue
            for row in backend.get_disposition(
                name, disposition=DISPOSITION_SUCCESS, snapshots=False
            ):
                failed_here = row.get("reason") == EXPECTATIONS_FAILED
                if loop is None:
                    failed += failed_here
                    continue
                # The name without its iteration, so each variant of a versioned action
                # counts on its own.
                iteration = instance_name(loop["name"], loop["iteration"])
                key = (loop["name"], name.removeprefix(f"{iteration}__"), row["record_id"])
                if key not in last or loop["iteration"] > last[key][0]:
                    last[key] = (loop["iteration"], failed_here)
        return failed + sum(1 for _, failed_last in last.values() if failed_last)

    def _final_actions_left_empty(self) -> list[str]:
        """Actions nothing reads that completed or were skipped holding no record.

        A failed one is reported as failed already, and one still waiting on a batch has
        not finished.
        """
        executor = getattr(self.services.core, "action_executor", None)
        backend = self._storage_backend()
        if executor is None or backend is None:
            return []
        state = self.services.core.state_manager
        finished = {*COMPLETED_STATUSES, ActionStatus.SKIPPED}
        empty: list[str] = []
        for name in self.execution_order:
            if state.get_status(name) not in finished or executor.readers_of(name):
                continue
            try:
                if not _holds_a_record(backend, name):
                    empty.append(name)
            except Exception as error:
                logger.debug("Could not count the records of %s: %s", name, error)
        return empty

    def handle_workflow_error(
        self, error: Exception, elapsed_time: float = 0.0, failed_action: str = ""
    ):
        """Handle workflow execution error with structured output."""
        detail = get_error_detail(error)
        self._mark_run_terminal(
            detail,
            lambda: self.services.core.state_manager.mark_running_as_failed(detail),
            ActionStatus.FAILED,
        )

        fire_event(
            WorkflowFailedEvent(
                workflow_name=self.agent_name,
                error_message=str(error),
                error_detail=get_error_detail(error),
                error_type=type(error).__name__,
                elapsed_time=elapsed_time,
                failed_action=failed_action,
            )
        )

        # CLI decorator checks this attribute to prevent duplicate output
        error._already_displayed = True  # type: ignore[attr-defined]

    def handle_workflow_interrupt(
        self, interrupt: BaseException, elapsed_time: float = 0.0, failed_action: str = ""
    ):
        """Record terminal state for a run killed by Ctrl-C, SIGTERM or cancellation, or
        stopped by a provider's quota: its actions read interrupted, which a run resumes."""
        error_type = type(interrupt).__name__
        if isinstance(interrupt, ProviderQuotaStop):
            reason = str(interrupt)
            # A batch's quota stop reads as the run's one kind of quota stop.
            error_type = ProviderQuotaStop.__name__
            # The CLI reads this, as it does on an error, and prints nothing more.
            interrupt._already_displayed = True  # type: ignore[attr-defined]
        else:
            reason = f"Run interrupted ({type(interrupt).__name__})"

        self._mark_run_terminal(
            reason,
            self.services.core.state_manager.mark_running_as_interrupted,
            ActionStatus.INTERRUPTED,
        )

        fire_event(
            WorkflowFailedEvent(
                workflow_name=self.agent_name,
                error_message=reason,
                error_detail=reason,
                error_type=error_type,
                elapsed_time=elapsed_time,
                failed_action=failed_action,
            )
        )

    def _mark_run_terminal(
        self, detail: str, sweep: Callable[[], list[str]], status: ActionStatus
    ) -> None:
        """Record terminal state for in-flight work so a dead run reads as dead.

        Persisted before the caller fires its event, and with the status file
        written before the manifest. Event handlers do real disk I/O, so a
        second Ctrl-C landing inside one would otherwise discard the very write
        that stops readers seeing a dead run as live.
        """
        swept = sweep()

        manifest = self.services.support.manifest_manager
        if manifest is None:
            return

        try:
            manifest.mark_actions_terminal(swept, status)
            manifest.mark_workflow_failed(
                detail, self.services.core.state_manager.get_status_details
            )
        except (OSError, RuntimeError) as exc:
            # The status file already carries the terminal state. Letting a
            # manifest write failure out here would replace the interrupt the
            # caller is about to re-raise, turning Ctrl-C into a generic error.
            logger.warning("Could not record terminal state in manifest: %s", exc)
