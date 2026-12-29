"""Agent workflow orchestration."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from collections.abc import Container, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from rich.console import Console
from rich.markup import escape

from agent_actions.config import sandbox
from agent_actions.config.defaults import StorageDefaults
from agent_actions.config.loops import loop_members
from agent_actions.errors import ConfigurationError, enrich_exception_context
from agent_actions.llm.config.vendor import effective_run_mode
from agent_actions.llm.providers.local_batch_records import (
    discard_partial_batch_records,
    release_local_batch_record,
)
from agent_actions.llm.providers.tools.builtin import retrieve_steps_of
from agent_actions.llm.providers.usage_tracker import forget_usage
from agent_actions.logging.core.handlers.json_file import RUN_LOG_NAMES
from agent_actions.logging.core.manager import get_manager
from agent_actions.logging.diagnostics import DIAGNOSTIC
from agent_actions.prompt.context.scope_inference import expand_version_base_names
from agent_actions.storage.backend import RUNNING_CLEAR_DISPOSITIONS
from agent_actions.utils.limits import limits_of_the_environment
from agent_actions.workflow.config_pipeline import load_workflow_configs
from agent_actions.workflow.content import ProjectContent
from agent_actions.workflow.context_scope_pruning import strip_unreachable_drops
from agent_actions.workflow.execution_events import (
    WorkflowEventLogger,
    fire_step_complete,
    fire_step_start,
)
from agent_actions.workflow.executor import (
    ANSWERED_UNDER,
    action_is_halted,
    edits_since_its_work_began,
)
from agent_actions.workflow.failure_limit import (
    FailureLimitBreach,
    FailureLimitRefusal,
    failure_limit_breach,
)
from agent_actions.workflow.managers.state import (
    KEPT_ANSWERS_UNDER,
    MID_PROCESSING_STATUSES,
    ActionStatus,
)
from agent_actions.workflow.models import (
    ActionLogParams,
    RuntimeContext,
    WorkflowRuntimeConfig,
    WorkflowState,
)
from agent_actions.workflow.runner_file_processing import stored_ancestors
from agent_actions.workflow.service_init import initialize_services, initialize_storage_backend

logger = logging.getLogger(__name__)

# The actions that a repair ran first after an edit put them back, as stored metadata.
_PUT_BACK = "put_back_unwalked"
# The limits and models that the last plain run was given on its command line, and the limits
# of its environment, as metadata.
RUN_OPTIONS = "run_options"


def _stored_names(backend: Any, key: str) -> list[str]:
    """The action names stored as the metadata *key*; empty when there are none to read."""
    try:
        names = json.loads(backend.load_metadata(key) or "[]")
    except (TypeError, ValueError):
        return []
    return names if isinstance(names, list) else []


def options_of_the_last_run(backend: Any) -> dict[str, Any]:
    """The limits and models of the last run, as ``load_workflow`` takes them, and the limits of
    its ``environment``; empty for none."""
    try:
        options = json.loads(backend.load_metadata(RUN_OPTIONS) or "{}")
        return {
            **options,
            "model_overrides": [tuple(entry) for entry in options.get("model_overrides", ())],
        }
    except (AttributeError, TypeError, ValueError):
        return {}


class AgentWorkflow:
    """Orchestrates multi-agent workflow execution."""

    # Whether this load walked what an edit put back, or cleared everything there was.
    walked_what_was_put_back = False
    read_only = False

    def __init__(self, config: WorkflowRuntimeConfig, *, read_only: bool = False):
        """Initialize workflow with configuration and dependencies.

        ``read_only`` is for callers that only inspect persisted state.  It
        suppresses the startup reset, which would otherwise destroy the
        dispositions and statuses they were opened to read.
        """
        self.config = config
        self.read_only = read_only
        self.runtime = RuntimeContext(state=WorkflowState(), console=Console(stderr=True))
        self.failure_limit_breach: FailureLimitBreach | None = None

        # Config pipeline (fires WorkflowInitializationStartEvent internally)
        self.metadata = load_workflow_configs(config, self.console)
        self._check_rerun_names_an_action()
        self._run_static_validation()
        if not read_only:
            self._check_declared_outputs()
        schema_service = getattr(self, "schema_service", None)
        sandbox.check_scenario_outputs(
            schema_service.get_all_schemas() if schema_service else {}, self.action_configs
        )
        stubs = sandbox.stub_notice()
        if stubs is not None:
            self.console.print(
                f"[bold yellow]SANDBOX[/bold yellow]: {escape(stubs)}", soft_wrap=True
            )
        strip_unreachable_drops(self.action_configs)

        # Storage & services
        self.storage_backend = initialize_storage_backend(config, self.metadata, self.console)
        if self.storage_backend is None:
            raise ConfigurationError(
                "storage_backend could not be initialized — check storage configuration.",
                context={"component": "WorkflowCoordinator", "operation": "initialize_storage"},
            )
        sandbox.attach_store(self.storage_backend)
        self.services, _ = initialize_services(
            self.metadata, config, self.storage_backend, self.console
        )

        ProjectContent(self.config.resolve_project_root()).read(self.action_configs)
        self._prepare_state(read_only=read_only)
        if not read_only:
            options = {
                "record_limit": config.record_limit,
                "file_limit": config.file_limit,
                "model_overrides": config.model_overrides,
                "environment": limits_of_the_environment(),
            }
            self.storage_backend.save_metadata(RUN_OPTIONS, json.dumps(options))

        # Session
        self.workflow_session_id = self._generate_workflow_session_id()
        self._prepare_action_configs()

        # Event logger (after services are ready)
        self.event_logger = WorkflowEventLogger(
            self.agent_name, self.execution_order, self.config, self.services
        )

    # ── Static validation ─────────────────────────────────────────────

    def _run_static_validation(self) -> None:
        """Run static analysis on the workflow config before execution.

        Validates context_scope field references, schema structures, and
        data flow — like dbt compile before dbt run. Raises on errors.
        """
        from agent_actions.services.preflight_service import PreflightService

        service = PreflightService(
            agent_name=self.agent_name,
            action_configs=self.action_configs,
            project_root=self.config.resolve_project_root(),
            workflow_config_path=self.config.paths.constructor_path,
            verify_keys=self.config.verify_keys,
            sends_requests=self.config.sends_requests,
        )
        service.validate()
        # Reuse the rebuilt schema service to avoid a second pass.
        self.schema_service = service.schema_service

    def _check_declared_outputs(self) -> None:
        """Refuse ``outputs:`` that cannot be written before --fresh or --rerun clears anything."""
        declared = (self.config.manager.user_config or {}).get("outputs")
        # An isolated run (agac tune) writes no output, and may load only some actions.
        if not declared or sandbox.is_active() or sandbox.is_isolated():
            return
        from agent_actions.connections.export import check_outputs
        from agent_actions.utils.project_root import find_project_root

        # Walked up as the run's own output paths do: agac may start in a subfolder.
        root = self.config.resolve_project_root()
        root = find_project_root(str(root)) or root
        check_outputs(declared, root, actions=list(self.execution_order))

    def _prepare_state(self, *, read_only: bool) -> None:
        """Reset persisted state for the coming run; a read-only load mutates nothing."""
        if self.config.fresh and not read_only:
            self._clear_for_fresh_run()
            self.walked_what_was_put_back = True
            return
        self.services.core.state_manager.refuse_an_entry_that_is_not_an_object()
        if read_only:
            return
        self._wait_on_the_batches_the_store_holds()
        self._walk_what_an_edit_put_back()
        if not self.config.rerun:
            self._reset_retryable_actions()
            return
        # A batch out at an action --rerun resets is given up, not collected: name no edit
        # as collected as sent.
        executor = self.services.core.action_executor
        about_to_rerun = {
            reset
            for name in self._rerun_actions()
            for reset in (name, *executor._stale_readers(name))
        }
        self._refuse_a_rerun_a_kept_failure_limit_stops(about_to_rerun)
        self._reset_retryable_actions(about_to_rerun)
        reopened = self.services.core.action_executor.rerun(self._rerun_actions())
        logger.info("--rerun: %s answer every record again", ", ".join(reopened))

    def _walk_what_an_edit_put_back(self) -> None:
        """An action that the last run did not have can hold rows from a run before it."""
        if sandbox.is_isolated():
            return  # It may load only some actions of the workflow.
        last = _stored_names(self.storage_backend, "execution_order") or self.execution_order
        noted = _stored_names(self.storage_backend, _PUT_BACK)
        self.services.core.action_executor.answer_what_changed_while_it_was_out(
            name for name in self.execution_order if name not in last or name in noted
        )
        # Named by the order alone from here on, which this run stores.
        self.storage_backend.save_metadata(_PUT_BACK, "[]")
        self.walked_what_was_put_back = True
        for name, count in self._rows_left_out_of_the_workflow().items():
            if name in self.action_configs:
                continue  # It is only switched off (`is_operational: false`).
            logger.warning(
                "%s is not in the workflow any more: the %d row(s) that it stored stay as they "
                "were. --fresh removes them, with every other result",
                name,
                count,
            )

    def _note_what_an_edit_put_back(self, backend: Any) -> None:
        """Name, for the next plain run to walk, what a repair is the first run to have again.

        A repair answers only the records it names, and the order it stores would hide that
        the actions were out.
        """
        last = _stored_names(backend, "execution_order") or self.execution_order
        noted = _stored_names(backend, _PUT_BACK)
        put_back = [name for name in self.execution_order if name not in last]
        if put_back:
            backend.save_metadata(_PUT_BACK, json.dumps(sorted({*noted, *put_back})))

    def _rows_left_out_of_the_workflow(self) -> dict[str, int]:
        """How many rows the store holds of each action that no run of the workflow does."""
        rows = self.storage_backend.get_storage_stats().get("nodes", {})
        return {n: count for n, count in rows.items() if count and n not in self.execution_order}

    def _refuse_a_rerun_a_kept_failure_limit_stops(self, about_to_rerun: Container[str]) -> None:
        """Refuse ``--rerun`` before it clears anything when an action it keeps is over its
        ``failure_limit``, at which the run would stop before it answered anything again."""
        retrieve_steps = {
            step
            for name in self._rerun_actions()
            for step in retrieve_steps_of(self.action_configs, name)
        }
        for action in self.execution_order:
            if action in about_to_rerun or action in retrieve_steps:
                continue
            breach = self._failure_limit_breach_of(action)
            if breach is None:
                continue
            raise FailureLimitRefusal(
                f"{breach.action} is above its failure_limit: {breach.share()}. --rerun keeps "
                f"it as it is, so the run would stop there before it answered anything again. "
                f"Nothing was changed. Repair it first with agac retry -w {self.agent_name} "
                f"--from {breach.action}{sandbox.run_flags()}, or change failure_limit of "
                f"'{breach.action}'.",
                context={"rerun": list(self.config.rerun), "workflow": self.agent_name},
            )

    def _rerun_actions(self) -> list[str]:
        """The actions ``--rerun`` names: each action, every version of a versioned one, and
        every iteration of a loop with the loop's result.
        """
        expanded = expand_version_base_names(list(self.config.rerun), list(self.action_configs))
        expanded = [
            member
            for name in expanded
            for member in (loop_members(name, self.action_configs) or [name])
        ]
        return list(dict.fromkeys(expanded))

    def _check_rerun_names_an_action(self) -> None:
        unknown = [
            name
            for name in dict.fromkeys(self.config.rerun)
            if not set(expand_version_base_names([name], list(self.action_configs)))
            & set(self.action_configs)
        ]
        if unknown:
            quoted = ", ".join(f"'{name}'" for name in unknown)
            verb = "is not an action" if len(unknown) == 1 else "are not actions"
            raise ConfigurationError(
                f"--rerun: {quoted} {verb} of {self.agent_name}. "
                f"Actions: {', '.join(self.action_configs)}",
                context={"rerun": unknown, "workflow": self.agent_name},
            )

    def _clear_for_fresh_run(self) -> None:
        """Clear stored results, dispositions, status, and event logs for a fresh run."""
        io_dir = Path(self.services.core.action_runner.get_action_folder(self.agent_name))
        target_dir = sandbox.run_dir(io_dir) / "target"
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        # One whose first batch is still out holds no row, and the registry names it.
        batched = BatchRegistryManager.list_action_names(self.storage_backend)
        left_out = [
            name
            for name in dict.fromkeys([*self._rows_left_out_of_the_workflow(), *batched])
            if name not in self.execution_order
        ]
        for name in left_out:
            if name in self.action_configs:
                # Switched off, it keeps its rows, and answers again once it is back.
                self.services.core.action_executor.forget_what_it_did(name)
        gone = [name for name in left_out if name not in self.action_configs]
        for action_name in [*self.execution_order, *gone]:
            for op_name, op_call in [
                ("target", lambda a=action_name: self.storage_backend.delete_target(a)),
                ("dispositions", lambda a=action_name: self.storage_backend.clear_disposition(a)),
                (
                    "prompt_traces",
                    lambda a=action_name: self.storage_backend.clear_prompt_traces(a),
                ),
                (
                    "checkpoints",
                    lambda a=action_name: self.storage_backend.clear_checkpoint_records(a),
                ),
            ]:
                try:
                    op_call()
                except Exception as e:
                    logger.warning("Failed to clear %s for %s: %s", op_name, action_name, e)

            # The registry is the only thing naming these batches. Clearing it
            # over a record that would not go strands that payload for good, so
            # the name stays and the next --fresh can try again.
            try:
                released = self._release_batch_records(action_name)
            except Exception as e:
                # Reports rather than raises, like every clear above — and keeps
                # the registry, since a read that failed proves nothing went.
                logger.warning("Failed to reclaim batch records for %s: %s", action_name, e)
                released = False
            if released:
                try:
                    self.storage_backend.clear_batch_state(action_name)
                except Exception as e:
                    logger.warning("Failed to clear batch_state for %s: %s", action_name, e)
            else:
                self.console.print(
                    f"[yellow]--fresh: kept the batch registry for {action_name} — a provider's "
                    f"local record would not go, and the registry is what names it[/yellow]"
                )

            batch_dir = target_dir / action_name / "batch"
            if batch_dir.is_dir():
                for f in batch_dir.iterdir():
                    if f.suffix in (".jsonl", ".json"):
                        try:
                            f.unlink(missing_ok=True)
                        except OSError:
                            logger.debug("Could not delete batch artifact: %s", f)

            # A local review that stopped before its submit left its decisions here
            # (`.hitl_reviews_*.json`, and a `.hitl_tmp_*.json` if killed mid-write);
            # the next server over the same records would restore them.
            action_dir = target_dir / action_name
            if action_dir.is_dir():
                for f in action_dir.rglob(".hitl_*.json"):
                    if f.parent.name != "hitl":
                        continue
                    try:
                        f.unlink(missing_ok=True)
                    except OSError as e:
                        logger.warning("Failed to clear saved HITL review %s: %s", f, e)

        # Not per action: a half-written record names no batch, so it belongs to
        # no action either. Reports rather than raises, like every clear above.
        discard_partial_batch_records()

        try:
            self.storage_backend.clear_source_data()
        except Exception as e:
            logger.warning("Failed to clear source data: %s", e)

        try:
            sandbox.forget_attempts(self.storage_backend)
        except Exception as e:
            logger.warning("Failed to clear the sandbox scenario's attempt counts: %s", e)

        # What the cleared results cost goes with them; artefact/runs.json keeps each run's.
        try:
            forget_usage(self.storage_backend)
        except Exception as e:
            logger.warning("Failed to clear the stored token usage: %s", e)

        self.services.core.state_manager.reset()

        # JSONFileHandler opens lazily, so deleting between handler init
        # and first event write is safe.
        logs_dir = sandbox.run_dir(io_dir) / "logs"
        stale_logs = [path for name in RUN_LOG_NAMES for path in logs_dir.glob(f"{name}.*json")]
        for log_file in stale_logs:
            try:
                log_file.unlink(missing_ok=True)
            except OSError as e:
                logger.warning("Failed to clear %s: %s", log_file, e)

        # The indexes of the records the cleared results held.
        from agent_actions.knowledge.action_corpus import RETRIEVE_DIR

        retrieve_dir = sandbox.run_dir(io_dir) / RETRIEVE_DIR
        if retrieve_dir.is_dir():
            try:
                shutil.rmtree(retrieve_dir)
            except OSError as e:
                logger.warning("Failed to clear %s: %s", retrieve_dir, e)

        self.console.print(
            "[yellow]--fresh: cleared stored results and reset all actions to pending[/yellow]"
        )

    def _release_batch_records(self, action_name: str) -> bool:
        """Reclaim what a provider recorded about this action's batches.

        Before the registry goes — the opposite order to the overwrite sites, and
        for the same reason: both pick the failure that can be undone. Clearing
        first could leave records nothing names and no command can reach; this
        way round, a registry naming gone records is repaired by another --fresh.

        Scoped to this action like every other clear here, since the records sit
        in one directory for the whole project.
        """
        # Ids as stored, not parsed entries: the registry this is about to delete
        # may hold one a `BatchJobEntry` refuses, and refusing to read it here
        # would strand its record for good.
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        return all(
            [
                release_local_batch_record(batch_id)
                for batch_id in BatchRegistryManager.batch_ids(self.storage_backend, action_name)
            ]
        )

    def _wait_on_the_batches_the_store_holds(self) -> None:
        """Mark a pending action with a batch out in the store as waiting on it.

        The status file may be gone (another machine resumes the run from the store, or
        a soft reset removed it). Left pending, the action's pass would find its records
        in flight, send nothing and pause again, without polling the batch.
        """
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        state_mgr = self.services.core.state_manager
        for name in state_mgr.execution_order:
            if state_mgr.get_status(name) != ActionStatus.PENDING:
                continue
            if BatchRegistryManager.uncollected_batch_ids(self.storage_backend, name):
                logger.info("%s has a batch out in the store: collecting it", name)
                executor = self.services.core.action_executor
                executor.wait_on_a_batch_the_store_holds(name)
                if executor.has_an_input_file_never_sent(name):
                    # It walks its input again once the batch is collected. With every file
                    # sent, that would only pay again for the requests that failed.
                    state_mgr.mark_input_changed_while_it_waited([name])

    def _reset_retryable_actions(self, about_to_rerun: Container[str] = ()) -> None:
        """Put failed, skipped and stopped actions back to pending so this run retries them.

        An action whose run stopped partway (killed, interrupted, or stopped by an error)
        keeps the records it finished, and their prompt traces: only failure dispositions
        are cleared, and the DispositionGate carries the rest. Edited since, it keeps them
        too and answers the rest under the edit, with a warning. Any other action is
        cleared in bulk.
        """
        state_mgr = self.services.core.state_manager
        halted = {
            name
            for name in state_mgr.execution_order
            if state_mgr.get_status(name) == ActionStatus.FAILED
            and action_is_halted(self.storage_backend, name)
        }
        if halted:
            logger.warning(
                "Not resetting %d action(s) halted by 'on_exhausted: raise': %s. "
                "Inspect with 'agac dispositions', then resume with 'agac retry' "
                "or start over with 'agac run --fresh'.",
                len(halted),
                sorted(halted),
            )
        stopped_partway = MID_PROCESSING_STATUSES | {ActionStatus.FAILED}
        keeps = set()
        for name in state_mgr.execution_order:
            status = state_mgr.get_status(name)
            if status == ActionStatus.BATCH_SUBMITTED:
                if name not in about_to_rerun:
                    self._name_an_edit_under_a_batch_out(name)
                continue
            if status not in stopped_partway or name in halted:
                continue
            edits = edits_since_its_work_began(
                state_mgr.get_status_details(name), self.action_configs.get(name)
            )
            if edits and name not in about_to_rerun:
                if self._holds_answers(name):
                    logger.warning(
                        "%s was edited since its last run started (%s): the records it "
                        "finished stand, a batch already sent is collected as it was sent, and "
                        "the rest are answered under the edit. Run again with --rerun %s to "
                        "answer every record under the edit",
                        name,
                        ", ".join(edits),
                        name,
                    )
                    # Its stamps are then held to the config those answers were given
                    # under, so the run that completes it does not stamp them as edited.
                    details = state_mgr.get_status_details(name)
                    state_mgr.update_status(
                        name, status, **{KEPT_ANSWERS_UNDER: details[ANSWERED_UNDER]}
                    )
                else:
                    logger.warning(
                        "%s was edited since its last run started (%s): it kept no answers, "
                        "so every record is answered under the edit",
                        name,
                        ", ".join(edits),
                    )
            # With no config recorded as its work began, the state is reset as it was
            # then: by its status alone.
            if edits is not None or status in MID_PROCESSING_STATUSES:
                keeps.add(name)
        reset_actions = state_mgr.reset_retryable(exclude=halted)
        if not reset_actions:
            return
        # Cleared in bulk, these answer every record again: no answer of another config stays.
        state_mgr.forget_mixed_answers(name for name in reset_actions if name not in keeps)
        for action_name in reset_actions:
            try:
                if action_name in keeps:
                    for disp in RUNNING_CLEAR_DISPOSITIONS:
                        self.storage_backend.clear_disposition(action_name, disp)
                else:
                    self.storage_backend.clear_disposition(action_name)
            except Exception as e:
                logger.warning("Failed to clear dispositions for %s: %s", action_name, e)
        logger.info("Reset %d action(s) for retry: %s", len(reset_actions), reset_actions)

    def _name_an_edit_under_a_batch_out(self, action_name: str) -> None:
        """Warn of an edit made while the action's batch is out; it is collected as sent.

        Not for an action held to answers it kept from another config: its stamp names that
        config, not the one the batch was sent under, and the mix is named once it completes.
        """
        details = self.services.core.state_manager.get_status_details(action_name)
        if isinstance(details.get(KEPT_ANSWERS_UNDER), dict):
            return
        edits = edits_since_its_work_began(details, self.action_configs.get(action_name))
        if edits:
            logger.warning(
                "%s was edited since its batch was sent (%s): the batch is collected as it "
                "was sent. Run again with --rerun %s to answer every record under the edit",
                action_name,
                ", ".join(edits),
                action_name,
            )

    def _holds_answers(self, action_name: str) -> bool:
        """Whether a stopped action keeps an answer through the reset: a stored row that
        holds one, a verdict that is not a failure, or a batch sent and not yet collected.

        An answer checkpointed in a file the run never stored is carried only under its
        verdict, so the verdict sees it.
        """
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        if BatchRegistryManager.uncollected_batch_ids(self.storage_backend, action_name):
            return True
        if any(
            row.get("disposition") not in RUNNING_CLEAR_DISPOSITIONS
            for row in self.storage_backend.get_disposition(action_name, snapshots=False)
        ):
            return True
        return self.storage_backend.has_answer_rows(action_name)

    # ── Properties ──────────────────────────────────────────────────────

    @property
    def state(self):
        """Return workflow state from runtime context."""
        return self.runtime.state

    @property
    def console(self):
        """Return console from runtime context."""
        return self.runtime.console

    @property
    def agent_name(self) -> str:
        """Return agent name from metadata."""
        return self.metadata.agent_name

    @property
    def execution_order(self) -> list:
        """Return execution order from metadata."""
        return self.metadata.execution_order

    @property
    def action_indices(self) -> dict:
        """Return action indices from metadata."""
        return self.metadata.action_indices

    @property
    def action_configs(self) -> dict:
        """Return action configs from metadata."""
        return self.metadata.action_configs

    # ── Session management ──────────────────────────────────────────────

    def _generate_workflow_session_id(self) -> str:
        """A deterministic workflow session ID from the workflow's name alone.

        Version correlation ids are minted from it, and a merge pairs each record's
        versions by them. Answers kept from earlier runs must therefore carry the
        same ids as answers given now, wherever the project sits: a path in it let
        a run from another checkout, worktree or mount mint other ids, and the merge
        stranded every version answered there.
        """
        config_hash = hashlib.sha256(self.agent_name.encode()).hexdigest()[:16]
        return f"workflow_{config_hash}"

    def _prepare_action_configs(self):
        """Inject workflow-level metadata into all action configurations.

        Sets action_name and workflow_session_id on each config so both
        online and batch paths resolve identity from the same source.
        """
        from agent_actions.utils.correlation import VersionIdGenerator

        VersionIdGenerator.clear_version_correlation_registry()

        for action_name, action_config in self.action_configs.items():
            action_config["action_name"] = action_name
            action_config["workflow_session_id"] = self.workflow_session_id

    def _initialize_event_context(self) -> None:
        """Initialize event context for workflow execution."""
        get_manager().set_context(workflow_name=self.agent_name, correlation_id=str(uuid4())[:8])

    # ── Execution ───────────────────────────────────────────────────────

    def _persist_execution_metadata(self, levels: list[list[str]]) -> None:
        """Store the execution order, and each action's ancestors as the dependency graph.

        Readers take the graph as exactly what is upstream of an action: the storage
        walk drops what a guard filtered there, and delta storage rejoins its namespaces.
        An action that an edit took out keeps its entry, as it keeps its rows.
        """
        backend = getattr(self, "storage_backend", None)
        if backend is None:
            return
        if not self.walked_what_was_put_back and not sandbox.is_isolated():
            self._note_what_an_edit_put_back(backend)
        if self.read_only and (options := options_of_the_last_run(backend)):
            # A repair answers under the config's models, and so does what follows it.
            backend.save_metadata(RUN_OPTIONS, json.dumps({**options, "model_overrides": []}))
        backend.save_metadata("execution_order", json.dumps(self.execution_order))
        orchestrator = self.services.core.action_level_orchestrator
        graph = orchestrator.upstream_actions(levels)
        backend.save_metadata(
            "dependency_graph", json.dumps((stored_ancestors(backend) or {}) | graph)
        )

    async def async_run(self, concurrency_limit: int = 5):
        """Execute workflow level-by-level with parallelism within each level."""
        self._initialize_event_context()

        workflow_start = datetime.now()
        self.event_logger.log_workflow_start(workflow_start, is_async=True)

        manager = get_manager()
        with manager.context():
            try:
                levels = self.services.core.action_level_orchestrator.compute_execution_levels()
                self._persist_execution_metadata(levels)

                from agent_actions.workflow.parallel.action_executor import LevelExecutionParams

                for level_idx, level_actions in enumerate(levels):
                    # The orchestrator labels each action's events itself: its
                    # actions run at once, so no single label is right for a level.
                    orchestrator = self.services.core.action_level_orchestrator
                    level_complete = await orchestrator.execute_level_async(
                        LevelExecutionParams(
                            level_idx=level_idx,
                            level_actions=level_actions,
                            action_indices=self.action_indices,
                            state_manager=self.services.core.state_manager,
                            action_executor=self.services.core.action_executor,
                            concurrency_limit=concurrency_limit,
                            total_steps=len(levels),
                            batch_preparation_concurrency=self._workflow_setting(
                                "batch_preparation_concurrency"
                            ),
                        )
                    )

                    if not level_complete:
                        return
                    # The actions of a level run at once, so they are checked when it ends.
                    if self._stops_at_failure_limit(level_actions):
                        return

                state_mgr = self.services.core.state_manager
                duration = (datetime.now() - workflow_start).total_seconds()

                if state_mgr.is_workflow_complete():
                    self.event_logger.finalize_workflow(elapsed_time=duration)
                    self._run_storage_maintenance()
                    return ("success", {})

                if state_mgr.is_workflow_done():
                    self.state.failed = True
                    self.event_logger.finalize_workflow(elapsed_time=duration)
                    self._run_storage_maintenance()
                    failed = state_mgr.get_failed_actions(self.execution_order)
                    return ("completed_with_failures", {"failed": failed})

                return None

            except Exception as e:
                duration = (datetime.now() - workflow_start).total_seconds()
                self.state.failed = True
                # Enrich BEFORE firing the error event so the formatter
                # has full context when it renders the user-facing message.
                enrich_exception_context(
                    e,
                    workflow=self.metadata.agent_name,
                    operation="async_workflow_execution",
                )
                self.event_logger.handle_workflow_error(
                    e, elapsed_time=duration, failed_action=self._in_flight_actions()
                )
                raise

            except BaseException as e:
                # Ctrl-C, SIGTERM and task cancellation are not Exception subclasses,
                # so they skip the handler above and would leave the in-flight action
                # reading 'running' on disk long after the process is gone.
                duration = (datetime.now() - workflow_start).total_seconds()
                self.state.failed = True
                self.event_logger.handle_workflow_interrupt(
                    e, elapsed_time=duration, failed_action=self._in_flight_actions()
                )
                raise

    def _in_flight_actions(self) -> str:
        """The actions of the level the parallel run was in, as one name or a list."""
        in_flight = getattr(self.services.core.action_level_orchestrator, "in_flight", [])
        return ", ".join(in_flight) if isinstance(in_flight, list) else ""

    def set_retried_records(self, record_ids: Iterable[str]) -> None:
        """Tell this run which records it is repairing, by id.

        A repair processes these and no others. The selection is applied above
        every stage that writes before the disposition gate — the source save,
        the context scope and the guard — and the file walk resolves to the
        staged files holding them rather than walking to `file_limit`.

        Record limits still admit them on top of their own N, at the actions
        where the limit runs before the narrowing.
        """
        self.services.core.action_runner.retried_records = frozenset(record_ids)

    def keep_answers_under_any_limit(self) -> None:
        """Reset no action for a changed limit in this run: it would give up an open batch."""
        self.services.core.action_runner.answers_stand_under_any_limit = True

    def run(self):
        """Execute workflow sequentially."""
        self._initialize_event_context()

        workflow_start = datetime.now()
        self.event_logger.log_workflow_start(workflow_start, is_async=False)

        return self._run_workflow_with_context(workflow_start)

    def _run_workflow_with_context(self, workflow_start):
        """Execute workflow with retry tracking context active."""
        manager = get_manager()
        running = ""
        with manager.context():
            try:
                total_actions = len(self.execution_order)
                levels = self.services.core.action_level_orchestrator.compute_execution_levels()
                self._persist_execution_metadata(levels)
                state_mgr = self.services.core.state_manager
                executor = self.services.core.action_executor

                for level_idx, level_actions in enumerate(levels):
                    # Verify completed actions still have outputs (matches
                    # parallel executor — resets stale completions to pending)
                    for action_name in level_actions:
                        if state_mgr.is_completed(action_name):
                            executor.verify_completion_status(action_name)

                    pending = [a for a in level_actions if not state_mgr.is_completed(a)]
                    kept = [a for a in level_actions if a not in pending]
                    if kept:
                        executor.track_kept(*kept)
                    if self._stops_at_failure_limit(kept):
                        break
                    level_start = datetime.now()
                    fire_step_start(level_idx, len(levels), level_actions, pending)

                    # A step that opened must close, however this level exits.
                    stop = False
                    try:
                        for action_name in pending:
                            idx = self.action_indices[action_name]
                            running = action_name
                            with manager.context(action_name=action_name, action_index=idx):
                                should_stop = self._run_single_action(
                                    idx, action_name, total_actions
                                )
                            running = ""
                            if should_stop or self._stops_at_failure_limit([action_name]):
                                stop = True
                                break
                    finally:
                        fire_step_complete(
                            level_idx,
                            len(levels),
                            (datetime.now() - level_start).total_seconds(),
                            level_actions,
                            state_mgr,
                            batch_pending=state_mgr.get_batch_submitted_actions(level_actions),
                        )

                    if stop:
                        break

                state_mgr = self.services.core.state_manager
                duration = (datetime.now() - workflow_start).total_seconds()

                if state_mgr.is_workflow_complete():
                    self.event_logger.finalize_workflow(elapsed_time=duration)
                    self._run_storage_maintenance()
                    return ("success", {})

                if state_mgr.is_workflow_done():
                    # All actions reached a terminal state but some failed
                    self.state.failed = True
                    self.event_logger.finalize_workflow(elapsed_time=duration)
                    self._run_storage_maintenance()
                    failed = state_mgr.get_failed_actions(self.execution_order)
                    return ("completed_with_failures", {"failed": failed})

                return None

            except Exception as e:
                duration = (datetime.now() - workflow_start).total_seconds()
                self.state.failed = True
                # Enrich BEFORE firing the error event so the formatter
                # has full context when it renders the user-facing message.
                enrich_exception_context(
                    e,
                    workflow=self.metadata.agent_name,
                    operation="sequential_workflow_execution",
                )
                self.event_logger.handle_workflow_error(
                    e, elapsed_time=duration, failed_action=running
                )
                raise

            except BaseException as e:
                # Ctrl-C, SIGTERM and task cancellation are not Exception subclasses,
                # so they skip the handler above and would leave the in-flight action
                # reading 'running' on disk long after the process is gone.
                duration = (datetime.now() - workflow_start).total_seconds()
                self.state.failed = True
                self.event_logger.handle_workflow_interrupt(
                    e, elapsed_time=duration, failed_action=running
                )
                raise

    def _stops_at_failure_limit(self, actions: Iterable[str]) -> bool:
        """Keep the first completed action of *actions* over its ``failure_limit``; True if one is.

        A completed action carried from an earlier run is checked as well, so a run that
        stopped stops again until the records are repaired or the limit is changed.
        """
        for action in actions:
            breach = self._failure_limit_breach_of(action)
            if breach is not None:
                logger.debug(breach.message())
                self.failure_limit_breach = breach
                return True
        return False

    def _failure_limit_breach_of(self, action: str) -> FailureLimitBreach | None:
        """The breach of *action*'s ``failure_limit``, or None unless it is completed."""
        setting = self.action_configs.get(action, {}).get("failure_limit")
        if setting is None or not self.services.core.state_manager.is_completed(action):
            return None
        return failure_limit_breach(self.storage_backend, action, setting)

    def _workflow_setting(self, key: str) -> Any:
        """A top-level key of the workflow file as written; the config load has checked it."""
        config_mgr = getattr(self.config, "manager", None)
        user_cfg = getattr(config_mgr, "user_config", None)
        return user_cfg.get(key) if isinstance(user_cfg, dict) else None

    def _run_storage_maintenance(self) -> None:
        """Run post-workflow storage maintenance (WAL checkpoint, cleanup)."""
        backend = getattr(self, "storage_backend", None)
        if backend is None:
            return

        storage_config: dict = {}
        config_mgr = getattr(self.config, "manager", None)
        if config_mgr is not None:
            user_cfg = getattr(config_mgr, "user_config", None)
            if isinstance(user_cfg, dict):
                storage_config = user_cfg.get("storage", {})

        backend.perform_maintenance(
            prompt_trace_retention_runs=storage_config.get(
                "prompt_trace_retention_runs",
                StorageDefaults.PROMPT_TRACE_RETENTION_RUNS,
            ),
            source_data_ttl_days=storage_config.get(
                "source_data_ttl_days",
                StorageDefaults.SOURCE_DATA_TTL_DAYS,
            ),
        )

    def _run_single_action(self, idx: int, action_name: str, total_actions: int) -> bool:
        """Run a single action in sequential mode. Return True if workflow should stop."""
        action_config = self.action_configs[action_name]
        start_time = datetime.now()

        self.event_logger.fire_action_start(idx, action_name, total_actions, action_config)

        run_mode = effective_run_mode(action_config)

        if self.services.core.state_manager.is_completed(action_name):
            if self.services.core.action_executor.verify_completion_status(action_name):
                self.services.core.action_executor.track_kept(action_name)
                self.event_logger.log_action_skip(idx, action_name, total_actions, run_mode)
                return False
            # verify_completion_status reset the action to "pending" — fall through to re-run

        is_last = idx == len(self.execution_order) - 1
        result = self.services.core.action_executor.execute_action_sync(
            action_name, action_idx=idx, action_config=action_config, is_last_action=is_last
        )

        end_time = datetime.now()
        duration = (end_time - start_time).total_seconds()
        self.event_logger.log_action_result(
            ActionLogParams(
                idx=idx,
                action_name=action_name,
                total_actions=total_actions,
                result=result,
                end_time=end_time,
                duration=duration,
                run_mode=run_mode,
                action_config=action_config,
            )
        )

        if result.success:
            if result.status == ActionStatus.BATCH_SUBMITTED:
                return True

            if result.status == ActionStatus.SKIPPED:
                return False  # Continue to next action

            return False

        # Action failed — log and continue (circuit breaker handles downstream)
        logger.warning("Action '%s' failed: %s", action_name, result.error, extra=DIAGNOSTIC)
        return False
