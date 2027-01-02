"""Batch submission service for task preparation and job submission."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agent_actions.errors import (
    ConfigurationError,
    ConfigValidationError,
    ExternalServiceError,
    ProviderQuotaStop,
    mark_action_fatal,
    mark_submission_refused,
)
from agent_actions.llm.batch.core.batch_constants import BatchStatus, FilterStatus
from agent_actions.llm.batch.core.batch_context_metadata import BatchContextMetadata
from agent_actions.llm.batch.core.batch_models import BatchJobEntry, SubmissionResult
from agent_actions.llm.batch.infrastructure.batch_client_resolver import (
    BatchClientResolver,
)
from agent_actions.llm.batch.infrastructure.context import (
    BatchContextManager,
    batch_output_name,
)
from agent_actions.llm.batch.infrastructure.recovery_state import RecoveryStateManager
from agent_actions.llm.batch.infrastructure.registry import (
    BatchRegistryManager,
)
from agent_actions.llm.batch.processing.preparator import BatchTaskPreparator
from agent_actions.llm.batch.services.collect import (
    collect_batch_rows,
    filtered_inputs,
    store_batch_file,
    write_batch_file,
)
from agent_actions.llm.providers.error_wrapper import find_quota_error
from agent_actions.llm.providers.local_batch_records import release_local_batch_record
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events import BatchSubmittedEvent
from agent_actions.logging.events.batch_events import (
    BatchStatusCheckFailedEvent,
    BatchSubmissionFailedEvent,
)
from agent_actions.processing.repair_lineage import actions_below, note_rewritten_by_repair
from agent_actions.processing.result_collector import (
    _safe_set_disposition,
    write_node_level_disposition,
)
from agent_actions.record.reasons import GUARD_FILTER, SENT_ELSEWHERE
from agent_actions.storage.backend import (
    DISPOSITION_DEFERRED,
    DISPOSITION_FILTERED,
    DISPOSITION_PASSTHROUGH,
)
from agent_actions.utils.memory import peak_rss_mb

if TYPE_CHECKING:
    from agent_actions.processing.disposition_gate import DispositionGate
    from agent_actions.storage.backend import StorageBackend

logger = logging.getLogger(__name__)


class BatchSubmissionService:
    """Service for submitting batch jobs.

    Handles task preparation, batch submission to providers, and registry management.
    """

    def __init__(
        self,
        task_preparator: BatchTaskPreparator,
        client_resolver: BatchClientResolver,
        context_manager: BatchContextManager,
        registry_manager_factory: Callable[[str], BatchRegistryManager],
        force_batch: bool = False,
        storage_backend: Any | None = None,
        disposition_gate: DispositionGate | None = None,
    ):
        """Initialize submission service with dependencies.

        Args:
            task_preparator: Preparator for batch tasks
            client_resolver: Resolver for batch API clients
            context_manager: Manager for batch context persistence
            registry_manager_factory: Factory function to create registry managers
            force_batch: Whether to force new batch submission
            storage_backend: Optional storage backend for disposition writes
            disposition_gate: Optional per-record idempotency gate for retry
        """
        self._task_preparator = task_preparator
        self._client_resolver = client_resolver
        self._context_manager = context_manager
        self._registry_manager_factory = registry_manager_factory
        self._force_batch = force_batch
        self._storage_backend = storage_backend
        self._disposition_gate = disposition_gate

    def prepare_batch_tasks(
        self,
        agent_config: dict[str, Any],
        data: list[dict[str, Any]],
        output_directory: str | None = None,
        batch_name: str | None = None,
        source_data: Any | None = None,
        workflow_metadata: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Prepare batch tasks from data.

        Args:
            agent_config: Agent configuration
            data: Input data to process
            output_directory: Output directory path
            batch_name: Name for the batch
            workflow_metadata: Optional workflow metadata for {{ workflow.* }} templates

        Returns:
            Tuple of (tasks, context_map)
        """
        provider = self._client_resolver.get_for_config(agent_config)
        started = time.perf_counter()
        prepared = self._task_preparator.prepare_tasks(
            agent_config=agent_config,
            data=data,
            provider=provider,
            output_directory=output_directory,
            batch_name=batch_name,
            source_data=source_data,
            workflow_metadata=workflow_metadata,
        )
        elapsed = time.perf_counter() - started
        sent = prepared.stats.sent_elsewhere_items
        sent_note = f", {sent} sent elsewhere" if sent else ""
        peak = peak_rss_mb()
        log = logger.warning if prepared.stats.error_items else logger.info
        log(
            "Prepared %s/%s in %.1fs: %d record(s), %d task(s), %d filtered, %d skipped, "
            "%d failed (prep errors)%s; peak memory %s MB",
            agent_config.get("action_name", batch_name),
            batch_name,
            elapsed,
            len(data),
            prepared.task_count,
            prepared.stats.total_filtered,
            prepared.stats.total_skipped,
            prepared.stats.error_items,
            sent_note,
            "unknown" if peak is None else f"{peak:.0f}",
        )
        return prepared.tasks, prepared.context_map

    def check_status(
        self,
        batch_id: str,
        output_directory: str | None = None,
        action_name: str | None = None,
        agent_config: dict[str, Any] | None = None,
    ) -> BatchStatus:
        """Check the status of a batch job.

        Args:
            batch_id: ID of the batch job
            output_directory: Output directory for provider resolution
            action_name: Action name for registry lookup
            agent_config: The action's config, so the provider is asked with its API key

        Returns:
            Current batch status

        Raises:
            ConfigurationError: If action_name is None
            ExternalServiceError: If status check fails
        """
        if action_name is None:
            raise ConfigurationError(
                "check_status requires action_name for registry lookup",
                context={"batch_id": batch_id},
            )
        provider = None
        try:
            manager = self._registry_manager_factory(action_name)
            provider = self._client_resolver.get_for_batch_id(
                batch_id, manager, output_directory, agent_config=agent_config
            )
            return provider.check_status(batch_id)  # type: ignore[return-value]
        except ConfigurationError:
            raise
        except Exception as e:
            vendor = (
                getattr(provider, "vendor_type", "unknown") if provider is not None else "unknown"
            )
            fire_event(
                BatchStatusCheckFailedEvent(
                    batch_id=batch_id,
                    provider=vendor,
                    error=str(e),
                )
            )
            raise ExternalServiceError(
                f"Failed to check batch status: {e}", context={"vendor": vendor}, cause=e
            ) from e

    def _carried_to_look_at_again(
        self,
        to_process: list[dict[str, Any]],
        carry_ids: set[str],
        action_name: str,
        batch_name: str,
    ) -> set[str]:
        """The inputs the gate carried that online would not simply carry.

        Three kinds. An input the guard filtered, which has no row by design: online's
        guard runs above its gate and judges it afresh every run, where the gate here
        would call it done for good. Sent on, the guard filters it again at no cost, or
        it now passes and is answered. An input holding no stored row though its
        disposition says it should: finalize carries a row only for an input of the run,
        so one that left and returned has lost its row, and online re-queues it. And an
        input answered online after its file was stored, whose answer is held only by a
        checkpoint row finalize does not read, beside a stored row from before it.
        """
        if not carry_ids or self._storage_backend is None:
            return set()
        filtered = carry_ids & {
            row["record_id"]
            for row in self._storage_backend.get_disposition(
                action_name, disposition=DISPOSITION_FILTERED, snapshots=False
            )
        }
        holding = carry_ids - filtered
        if not holding:
            return filtered
        stored_name = batch_output_name(batch_name)
        try:
            # With no file stored, a carried input's only row is a checkpoint row, which
            # finalize does not read.
            try:
                self._storage_backend.read_target_for_rewrite(action_name, stored_name)
            except FileNotFoundError:
                return filtered | holding
            from agent_actions.processing.disposition_gate import (
                answered_since_stored,
                build_carry_forward,
            )

            # Answered online after the file was stored, so its stored row is older than
            # its answer; and finalize does not read the checkpoint row that holds it.
            answered_since = holding & answered_since_stored(
                self._storage_backend, action_name, stored_name
            )
            _found, missing = build_carry_forward(
                holding,
                action_name,
                stored_name,
                self._storage_backend,
                produced_by=holding,
                rewriting={guid for record in to_process if (guid := record.get("source_guid"))},
            )
            return filtered | missing | answered_since
        finally:
            # The reads above share one reconstruction through the store's cache, which
            # only a write clears, and a batch writes nothing while it prepares.
            self._storage_backend.forget_reconstructed(action_name, stored_name)

    def submit_batch_job(
        self,
        agent_config: dict[str, Any],
        batch_name: str,
        data: list[dict[str, Any]],
        output_directory: str | None = None,
        force: bool = False,
        source_data: Any | None = None,
        workflow_metadata: dict[str, Any] | None = None,
        run_inputs: list[dict[str, Any]] | None = None,
    ) -> SubmissionResult:
        """Submit a batch job, or return a passthrough when nothing is left to send.

        *batch_name* is the input file's path under the action's input root: every key
        the batch keeps, and the name its output is stored under, derive from it.
        *run_inputs* is this action's input above every narrowing, recorded for
        carry-forward, which cannot otherwise tell a record the run left out from one
        that no longer exists. None records nothing, and neither does a repair.
        When preparation leaves nothing to send, the file is collected and written
        here, as finalize would; the caller has nothing left to write. When no record
        is left to send at all, the file is written here for this run's inputs, and a
        file that took no input is stored empty, as online stores it. A batch the
        provider refuses raises an error fatal to the action, and leaves the record of
        what the file's last batch was sent as it stood.
        """
        force_submission = force or self._force_batch
        if not batch_name:
            raise ConfigurationError(
                "batch_name is required for batch submission",
                context={"agent_config_keys": list(agent_config.keys())},
            )
        action_name = agent_config.get("action_name", batch_name)

        if not force_submission and output_directory:
            manager = self._registry_manager_factory(action_name)
            entry = manager.get_batch_job(batch_name)
            if entry and entry.is_in_flight:
                logger.info(
                    "Found existing in-flight batch job for %s: %s",
                    batch_name,
                    entry.batch_id,
                )
                logger.info(
                    "Skipping new batch submission. "
                    "Use --batch_continue to process completed batches."
                )
                self._record_inputs_of_a_file_whose_batch_is_out(
                    action_name, batch_name, run_inputs
                )
                return SubmissionResult(batch_id=entry.batch_id)
            # A finished job blocks resubmission while its results are still owed, so
            # the run collects them instead. Once collected it is no reason to skip:
            # the action is here because it has to run. FAILED/CANCELLED fall through.
            if entry and entry.status == BatchStatus.COMPLETED and entry.collected_at is None:
                logger.info(
                    "Found completed batch job for %s: %s — skipping resubmission",
                    batch_name,
                    entry.batch_id,
                )
                self._record_inputs_of_a_file_whose_batch_is_out(
                    action_name, batch_name, run_inputs
                )
                return SubmissionResult(batch_id=entry.batch_id)
        # Never off `data`: the record limit and the gate below both narrow it, and a
        # record either drops still holds rows this action must carry.
        run_input_guids = (
            [guid for row in run_inputs if (guid := row.get("source_guid"))]
            if run_inputs is not None
            else None
        )
        repairing = self._disposition_gate is not None and bool(self._disposition_gate.repairing)
        if repairing:
            # A repair answers what it named, and online carries every stored row it
            # did not name. Read against its inputs, a row under an identity this run
            # does not derive would be left out.
            run_input_guids = None
        carry_ids: set[str] = set()
        if self._disposition_gate is not None:
            to_process, carry_ids = self._disposition_gate.filter(data, action_name)
            again = self._carried_to_look_at_again(to_process, carry_ids, action_name, batch_name)
            if still_carried := carry_ids - again:
                # Online's guard runs above its gate. Prepared again, one the guard now
                # filters or skips is marked so, and nothing is sent for it.
                again |= self._task_preparator.turned_away(
                    agent_config,
                    [record for record in data if record.get("source_guid") in still_carried],
                    source_data,
                    workflow_metadata,
                )
            carry_ids = carry_ids - again
            # Read off the input, so one looked at again keeps its place in it.
            data = (
                [record for record in data if record.get("source_guid") not in carry_ids]
                if again
                else to_process
            )

        if not data:
            if carry_ids:
                logger.info(
                    "All %d record(s) of %s left to send are already done — nothing submitted",
                    len(carry_ids),
                    batch_name,
                )
            else:
                logger.info("No record of %s is left to send — nothing submitted", batch_name)
            self._write_for_inputs_carried(
                action_name, batch_name, output_directory, run_inputs, run_input_guids
            )
            return SubmissionResult(batch_id=None, passthrough={"carry_forward_only": True})

        tasks, context_map = self.prepare_batch_tasks(
            agent_config, data, output_directory, batch_name, source_data, workflow_metadata
        )

        if not tasks:
            return self._collect_without_sending(
                agent_config,
                action_name,
                batch_name,
                context_map,
                output_directory,
                run_input_guids,
            )

        result = self._submit_to_provider(
            agent_config,
            batch_name,
            tasks,
            output_directory,
            action_name=action_name,
            record_sent=lambda: self._record_sent(
                action_name, batch_name, context_map, output_directory, run_input_guids, repairing
            ),
        )

        if self._storage_backend and result.is_submitted:
            self._stamp_deferred(context_map, action_name, result.batch_id)
            self._stamp_filtered(context_map, action_name)

        return result

    def _record_sent(
        self,
        action_name: str,
        batch_name: str,
        context_map: dict[str, Any],
        output_directory: str | None,
        run_input_guids: list[str] | None,
        repairing: bool,
    ) -> None:
        """Store what the batch for *batch_name* was sent, which is what collecting it reads."""
        if not (output_directory and self._storage_backend):
            return
        self._context_manager.save_batch_context_map(
            self._storage_backend, action_name, context_map, batch_name
        )
        if repairing:
            # Not left to whoever started the repair: finalize would read an earlier
            # run's inputs as this one's.
            self._context_manager.clear_batch_inputs(
                self._storage_backend, action_name, batch_name
            )
        elif run_input_guids is not None:
            self._context_manager.save_batch_inputs(
                self._storage_backend, action_name, run_input_guids, batch_name
            )

    def _collect_without_sending(
        self,
        agent_config: dict[str, Any],
        action_name: str,
        batch_name: str,
        context_map: dict[str, Any],
        output_directory: str | None,
        run_input_guids: list[str] | None,
    ) -> SubmissionResult:
        """Collect and write the file as finalize does, from no results.

        Every entry is one preparation held back: skipped or filtered by the guard,
        blocked by the action above, or failed. No batch exists, so the registry, the
        recovery state and the batch events are left alone.
        """
        if not output_directory:
            raise ConfigurationError(
                "output_directory is required to write a batch run with nothing to send",
                context={"action_name": action_name, "batch_name": batch_name},
            )
        logger.info(
            "Nothing left to send for %s: collecting its %d input(s) without a batch",
            batch_name,
            len(context_map),
        )
        rows, _stats, halt = collect_batch_rows(
            self._storage_backend,
            action_name,
            agent_config,
            context_map,
            [],
            output_directory=output_directory,
            file_name=batch_name,
        )
        stored_name = batch_output_name(batch_name)
        repairing = self._disposition_gate is not None and bool(self._disposition_gate.repairing)
        stored_before = self._stored_rows(action_name, stored_name) if repairing else []
        write_batch_file(
            self._storage_backend,
            action_name,
            rows,
            output_root=output_directory,
            stored_name=stored_name,
            batch_inputs=run_input_guids or (),
            filtered=filtered_inputs(context_map),
        )
        if repairing and self._storage_backend is not None:
            # As online notes it: a row the repair took out here, say of a record its
            # guard now sends elsewhere, is taken out of what the actions below built on it.
            note_rewritten_by_repair(
                self._storage_backend,
                actions_below(self._storage_backend, action_name),
                stored_before,
                self._stored_rows(action_name, stored_name),
            )
        # A file whose every record went to another branch is not the action's skip: it
        # completes on no records, as online does.
        if not _all_sent_elsewhere(context_map):
            write_node_level_disposition(
                self._storage_backend,
                action_name,
                DISPOSITION_PASSTHROUGH,
                "All records tombstoned",
            )
        # After the write, as finalize raises it: raised first, it takes the file too.
        if halt is not None:
            raise halt
        return SubmissionResult(passthrough={"type": "written"})

    def _stored_rows(self, action_name: str, stored_name: str) -> list[dict[str, Any]]:
        if self._storage_backend is None:
            return []
        try:
            rows: list[dict[str, Any]] = self._storage_backend.read_target_for_rewrite(
                action_name, stored_name
            )
        except FileNotFoundError:
            return []
        # The caller holds its own copy; the store's cache would keep another until a write.
        self._storage_backend.forget_reconstructed(action_name, stored_name)
        return rows

    def _write_for_inputs_carried(
        self,
        action_name: str,
        batch_name: str,
        output_directory: str | None,
        run_inputs: list[dict[str, Any]] | None,
        run_input_guids: list[str] | None,
    ) -> None:
        """Write the file for this run's inputs when nothing is left to send, as online does.

        Every input left is carried, so the merge keeps each stored row whose input is
        one of the run's and drops the rest. A file that took no input is stored empty,
        though nothing is stored for it yet. Nothing is collected and no node-level row
        is written: no batch and no context map exist for this run. A repair, or a run
        that recorded no inputs, writes nothing, so every stored row it did not answer
        stands. Nor is a file written that would be stored as it stands.
        """
        if run_input_guids is None or self._storage_backend is None or not output_directory:
            return
        if not run_inputs:
            self._forget_the_batch_of(self._storage_backend, action_name, batch_name)
        stored_name = batch_output_name(batch_name)
        try:
            stored: list[dict[str, Any]] | None = self._storage_backend.read_target_for_rewrite(
                action_name, stored_name
            )
        except FileNotFoundError:
            if run_inputs:
                return
            # Online stores a file that took no input empty, on a first run too.
            stored = None
        if run_inputs:
            from agent_actions.processing.disposition_gate import with_stored_rows_not_reproduced

            rows = with_stored_rows_not_reproduced(
                [], action_name, stored_name, self._storage_backend, batch_inputs=run_input_guids
            )
        else:
            # Handed to the merge, no inputs reads as none recorded and keeps every row.
            # An empty input is a file online writes empty.
            rows = []
        # Not read again: only the write below would clear it from the store's cache.
        self._storage_backend.forget_reconstructed(action_name, stored_name)
        # The merge only drops stored rows and puts them in the order of the input.
        if stored is not None and [row.get("source_guid") for row in rows] == [
            row.get("source_guid") for row in stored
        ]:
            return
        logger.info(
            "Writing %s for this run's %d input(s): %d of %d stored row(s) kept",
            stored_name,
            len(run_input_guids),
            len(rows),
            len(stored or ()),
        )
        store_batch_file(
            self._storage_backend,
            action_name,
            rows,
            output_root=output_directory,
            stored_name=stored_name,
        )

    def _record_inputs_of_a_file_whose_batch_is_out(
        self, action_name: str, batch_name: str, run_inputs: list[dict[str, Any]] | None
    ) -> None:
        """Record the inputs this run offers, since collecting writes the file for them.

        Not sent again, the file is collected against the inputs recorded when it was
        sent, which a record that has left since would still be written under. A repair
        records none.
        """
        repairing = self._disposition_gate is not None and bool(self._disposition_gate.repairing)
        if run_inputs is None or repairing or self._storage_backend is None:
            return
        if not run_inputs:
            self._context_manager.record_no_input(self._storage_backend, action_name, batch_name)
            return
        guids = [guid for row in run_inputs if (guid := row.get("source_guid"))]
        if guids:
            self._context_manager.save_batch_inputs(
                self._storage_backend, action_name, guids, batch_name
            )

    def _forget_the_batch_of(
        self, backend: StorageBackend, action_name: str, batch_name: str
    ) -> None:
        """Drop what the file's last batch left behind once the file takes no input.

        Nothing is owed for a file that holds no record, and what stays is read on every
        later run as a batch still to collect.
        """
        manager = self._registry_manager_factory(action_name)
        entry = manager.get_batch_job(batch_name)
        if entry is not None:
            manager.remove_batch_job(batch_name)
            if entry.batch_id:
                release_local_batch_record(entry.batch_id)
        self._context_manager.delete_batch_context_map(backend, action_name, batch_name)
        self._context_manager.clear_batch_inputs(backend, action_name, batch_name)
        RecoveryStateManager.delete(backend, action_name, batch_name)

    def _stamp_deferred(
        self,
        context_map: dict[str, Any],
        action_name: str,
        batch_id: str | None,
    ) -> None:
        """Stamp DISPOSITION_DEFERRED for every INCLUDED record that has a source_guid.

        One without has no identity to mark. Under its custom_id the mark would stand for
        good: collection refuses the record at enrichment and records nothing for it.
        """
        if not self._storage_backend:
            return
        for entry in context_map.values():
            if BatchContextMetadata.get_filter_status(entry) != FilterStatus.INCLUDED:
                continue
            record_id = entry.get("source_guid")
            if not record_id:
                continue
            _safe_set_disposition(
                self._storage_backend,
                action_name,
                record_id,
                DISPOSITION_DEFERRED,
                reason=f"batch_queued:batch_id={batch_id}",
            )

    def _stamp_filtered(self, context_map: dict[str, Any], action_name: str) -> None:
        """Stamp FILTERED for every record the guard filtered, now its outcome is known.

        Such a record is sent nothing and stamped no ``deferred``, so a FILTERED the
        collect pass alone wrote, and the store refused, left it holding no disposition.
        """
        if not self._storage_backend:
            return
        for entry in context_map.values():
            if BatchContextMetadata.get_filter_status(entry) != FilterStatus.FILTERED:
                continue
            record_id = entry.get("source_guid")
            if not record_id:
                continue
            _safe_set_disposition(
                self._storage_backend,
                action_name,
                record_id,
                DISPOSITION_FILTERED,
                reason=BatchContextMetadata.get_skip_reason(entry) or GUARD_FILTER,
            )

    def _submit_to_provider(
        self,
        agent_config: dict[str, Any],
        batch_name: str,
        tasks: list[dict[str, Any]],
        output_directory: str | None,
        action_name: str,
        record_sent: Callable[[], None] | None = None,
    ) -> SubmissionResult:
        """Submit batch to provider and save to registry.

        Args:
            agent_config: Agent configuration
            batch_name: Batch name
            tasks: Prepared tasks
            output_directory: Output directory path
            action_name: Action name for registry writes
            record_sent: Stores what the batch was sent, once the provider has taken it

        Returns:
            SubmissionResult with batch_id

        Raises:
            ConfigValidationError: If model_vendor missing
            ExternalServiceError: If submission fails, declared fatal to the action, and
                refused (``mark_submission_refused``) when the provider did not take the
                batch. A batch the provider took but that could not be recorded is named
                only here; the next run sends its records again.
        """
        provider_type = agent_config.get("model_vendor")
        if not provider_type:
            raise ConfigValidationError(
                "model_vendor",
                "Missing required field 'model_vendor' for batch processing.",
                context={"action_name": action_name, "missing_fields": ["model_vendor"]},
            )
        provider_type = provider_type.lower()
        batch_id = "unknown"  # Initialize for error handling
        taken = False

        try:
            provider = self._client_resolver.get_for_config(agent_config)
            batch_id, initial_status = provider.submit_batch(tasks, batch_name, output_directory)
            taken = True

            fire_event(
                BatchSubmittedEvent(
                    batch_id=batch_id,
                    action_name=action_name,
                    request_count=len(tasks),
                    provider=provider_type,
                )
            )

            # Only once the provider holds the batch: refused, the store would describe a
            # batch that does not exist. And before the registry names it, never after: a
            # collect pass reads this record for the batch the registry names.
            if record_sent is not None:
                record_sent()

            if output_directory:
                registry_name = action_name
                manager = self._registry_manager_factory(registry_name)
                file_key = batch_name
                entry = BatchJobEntry(
                    batch_id=batch_id,
                    status=initial_status,
                    timestamp=datetime.now(UTC).isoformat(),
                    provider=provider_type,
                    record_count=len(tasks),
                    workflow_session_id=agent_config.get("workflow_session_id"),
                    file_name=file_key,
                    is_versioned_agent=agent_config.get("is_versioned_agent"),
                    version_base_name=agent_config.get("version_base_name"),
                    model_name=agent_config.get("model_name"),
                )
                # A FAILED or CANCELLED entry falls through the resubmission
                # guard and is overwritten here; the batch it named stops being
                # reachable at that moment.
                superseded = manager.batch_id_at(file_key)
                if self._storage_backend is not None:
                    # A run killed as it ended the recovery of the last batch left its state.
                    RecoveryStateManager.delete(self._storage_backend, action_name, file_key)
                manager.save_batch_job(file_key, entry)
                # After the save, never before: the successor has to be recorded
                # before anything is thrown away, or a crash in between leaves a
                # batch this run paid for named by nothing.
                if superseded and superseded != batch_id:
                    release_local_batch_record(superseded)

            return SubmissionResult(batch_id=batch_id)

        except ConfigValidationError:
            raise
        except Exception as e:
            quota = None if taken else find_quota_error(e, provider_type)
            if quota is not None:
                # Nothing was sent or stored for this file, so the next run sends it.
                raise ProviderQuotaStop(provider_type, quota.provider_message) from e
            fire_event(
                BatchSubmissionFailedEvent(
                    batch_id=batch_id,
                    provider=provider_type,
                    error=str(e),
                )
            )
            if taken:
                raise mark_action_fatal(
                    ExternalServiceError(
                        f"Batch {batch_id} was submitted but could not be recorded, so its "
                        f"records will be sent again: {e}",
                        context={"vendor": provider_type, "batch_id": batch_id},
                        cause=e,
                    )
                ) from e
            # Fatal to the action, not only to this file: otherwise the action completes on
            # its other files' batches, and nothing sends this one again. Declared refused
            # too, so the executor names the other files' batches the failure leaves waiting.
            raise mark_submission_refused(
                mark_action_fatal(
                    ExternalServiceError(
                        f"Failed to submit batch job: {e}",
                        context={"vendor": provider_type},
                        cause=e,
                    )
                )
            ) from e


def _all_sent_elsewhere(context_map: dict[str, Any]) -> bool:
    return bool(context_map) and all(
        BatchContextMetadata.get_skip_reason(entry) == SENT_ELSEWHERE
        for entry in context_map.values()
    )
