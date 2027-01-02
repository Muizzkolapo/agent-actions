"""Online LLM processing strategy for UnifiedProcessor.

Handles per-record processing: prepare task, invoke LLM, handle response,
transform output.
"""

import contextvars
import functools
import logging
import sqlite3
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, cast

from agent_actions.config.types import RunMode
from agent_actions.errors import (
    ConfigurationError,
    ProviderQuotaStop,
    RecordContextError,
    mark_action_fatal,
    raised_by_exhaustion_policy,
)
from agent_actions.errors.operations import TemplateVariableError
from agent_actions.errors.processing import EmptyOutputError
from agent_actions.expectations.service import ExpectationsExhaustedError
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.diagnostics import DIAGNOSTIC
from agent_actions.logging.events.data_pipeline_events import (
    BatchDataProcessingCompleteEvent,
    BatchProcessingProgressEvent,
    BatchProcessingStartedEvent,
    RecordEmptyOutputEvent,
    RecordFilteredEvent,
    RecordProcessingStartedEvent,
    RecordTransformedEvent,
)
from agent_actions.logging.events.llm_events import TemplateRenderingFailedEvent
from agent_actions.processing.exhausted_builder import ExhaustedRecordBuilder
from agent_actions.processing.helpers import (
    _empty_warn_reason,
    _is_empty_output,
    _is_tool_action,
)
from agent_actions.processing.invocation import InvocationStrategy, InvocationStrategyFactory
from agent_actions.processing.prepared_task import GuardStatus, PreparationContext
from agent_actions.processing.record_helpers import (
    build_exhausted_tombstone,
    build_tombstone,
    carry_framework_fields,
    quarantine_reason,
)
from agent_actions.processing.recovery.run_stop import stop_flag
from agent_actions.processing.result_collector import _safe_set_disposition
from agent_actions.processing.task_preparer import TaskPreparer, get_task_preparer
from agent_actions.processing.types import (
    ProcessingContext,
    ProcessingResult,
    ProcessingStatus,
)
from agent_actions.record.envelope import RecordEnvelope
from agent_actions.record.reasons import (
    EMPTY_OUTPUT,
    EXPECTATIONS_EXHAUSTED,
    GUARD_FILTER,
    GUARD_SKIP,
    LLM_LAYER_GUARD_FILTER,
    LLM_LAYER_GUARD_SKIP,
    PREP_FAILED,
    RETRY_EXHAUSTED,
)
from agent_actions.record.state import RecordState
from agent_actions.storage.backend import DISPOSITION_FAILED, DISPOSITION_SUCCESS
from agent_actions.utils import deep_json
from agent_actions.utils.content import get_existing_content
from agent_actions.utils.json_safety import not_json, whole_characters
from agent_actions.utils.safe_format import safe_format_error
from agent_actions.utils.schema_echo import is_schema_echo, make_schema_echo_error

logger = logging.getLogger(__name__)

# The key a checkpoint row carries its record's recovery metadata under.
CHECKPOINT_RECOVERY = "_checkpoint_recovery"


def _create_item_context(
    base_context: ProcessingContext, index: int, item: Any
) -> ProcessingContext:
    """Create per-item context with updated record_index."""
    return replace(
        base_context,
        record_index=index,
        current_item=item if isinstance(item, dict) else None,
    )


@dataclass
class _Tally:
    """What one pass has settled so far, for its progress events."""

    total: int
    settled: int = 0
    successes: int = 0
    failures: int = 0


def _reject_schema_echo_result(result: ProcessingResult, action_name: str) -> ProcessingResult:
    """Fail a result whose action namespace is the compiled schema, not conforming output.

    The executed-LLM path rejects echoes in ``transform_with_passthrough``; this is the
    funnel every result crosses before checkpoint/collection, so any branch that plants a
    schema echo is caught here — the namespace becomes ``_parse_error`` and the result
    becomes FAILED, keeping status and persisted data consistent (never a silent success).
    """
    if not result.data:
        return result
    sanitized: list[dict[str, Any]] = []
    changed = False
    for record in result.data:
        content = record.get("content") if isinstance(record, dict) else None
        if isinstance(content, dict) and is_schema_echo(content.get(action_name)):
            changed = True
            sanitized.append(
                {
                    **record,
                    "content": {
                        **content,
                        action_name: make_schema_echo_error(content[action_name]),
                    },
                }
            )
        else:
            sanitized.append(record)
    if not changed:
        return result
    logger.warning(
        "[%s] Schema-echo namespace in a %s result (source_guid=%s) — "
        "converting to parse-error and failing the record.",
        action_name,
        result.status.value,
        result.source_guid,
    )
    return replace(
        result,
        status=ProcessingStatus.FAILED,
        data=sanitized,
        error="Schema-echo: action namespace was the compiled schema, not conforming output",
    )


def _build_prep_failed_result(
    item: Any,
    context: ProcessingContext,
    error_msg: str,
) -> ProcessingResult:
    """Build a FAILED ProcessingResult for a record that failed prompt preparation.

    A prep failure is a genuine failure of this action, not upstream
    cascade-quarantine, so it is classified FAILED (matching the batch path) and
    counts toward terminal-failure detection. The tombstone preserves lineage so
    downstream actions still see the record and cascade-skip it.
    """
    input_record = item if isinstance(item, dict) else None
    source_guid = input_record.get("source_guid") if input_record else None

    tombstone = build_tombstone(
        action_name=context.agent_name,
        input_record=input_record,
        reason=PREP_FAILED,
        source_guid=source_guid,
    )
    RecordEnvelope.transition(tombstone, RecordState.FAILED, context.agent_name, error_msg[:200])

    if context.storage_backend and source_guid:
        _safe_set_disposition(
            context.storage_backend,
            context.agent_name,
            source_guid,
            DISPOSITION_FAILED,
            reason=error_msg[:500],
        )

    result = ProcessingResult.failed(
        error=error_msg,
        source_guid=source_guid,
        input_record=input_record,
    )
    result.data = [tombstone]
    result.skip_reason = PREP_FAILED
    return result


class OnlineLLMStrategy:
    """Online LLM processing strategy for UnifiedProcessor.

    Handles per-record: prepare task -> invoke LLM -> handle response -> transform.
    Does NOT perform enrichment (handled by UnifiedProcessor).
    """

    def __init__(
        self,
        agent_config: dict[str, Any],
        agent_name: str,
        invocation_strategy: InvocationStrategy | None = None,
    ) -> None:
        self._agent_config = agent_config
        self._invocation_strategy = invocation_strategy or InvocationStrategyFactory.create(
            mode=RunMode.ONLINE,
            agent_config=agent_config,
        )

    def invoke(
        self,
        records: list[dict[str, Any]],
        context: ProcessingContext,
    ) -> list[ProcessingResult]:
        """Process records through the online LLM pipeline.

        Records arrive already cascade-filtered by UnifiedProcessor.
        Per-record errors (RecordContextError, missing template vars) become
        tombstones and the pass continues; action-fatal errors re-raise marked,
        so the layers above can tell a broken action from one bad input.
        """
        start_time = datetime.now(UTC)

        fire_event(
            BatchProcessingStartedEvent(
                action_name=context.agent_name,
                batch_size=len(records),
            )
        )

        tally = _Tally(total=len(records))
        results: list[ProcessingResult | None] = [None] * len(records)
        limit = self._record_concurrency()
        if limit > 1 or not self._stays_on_this_thread():
            self._invoke_window(records, context, limit, results, tally)
        else:
            for idx, item in enumerate(records):
                answer = functools.partial(self._answer, idx, item, context)
                results[idx] = self._settle(idx, item, context, answer, tally)

        elapsed_time = (datetime.now(UTC) - start_time).total_seconds()
        fire_event(
            BatchDataProcessingCompleteEvent(
                action_name=context.agent_name,
                total_records=len(records),
                elapsed_time=elapsed_time,
            )
        )

        return [result for result in results if result is not None]

    def _record_concurrency(self) -> int:
        """How many of this action's records may be in flight at once; 1 unless set."""
        if _is_tool_action(self._agent_config):
            return 1
        return int(self._agent_config.get("record_concurrency") or 1)

    def _stays_on_this_thread(self) -> bool:
        """Whether answering a record runs a function of the project, which may hold an object
        of the thread that loaded it: a SQLite connection refuses any other."""
        from agent_actions.workflow.content import runs_project_code

        return _is_tool_action(self._agent_config) or runs_project_code(self._agent_config)

    def _answer(self, idx: int, item: Any, context: ProcessingContext) -> ProcessingResult:
        """One record's result: everything that may run off the coordinating thread."""
        item_context = _create_item_context(context, idx, item)
        result = self.process_record(item, item_context)
        result = _reject_schema_echo_result(result, context.action_name)
        if result.status != ProcessingStatus.SUCCESS:
            return result
        for row in result.data or []:
            content = row.get("content") if isinstance(row, dict) else None
            answer = content.get(context.action_name) if isinstance(content, dict) else None
            if found := not_json(answer):
                raise ValueError(f"{found[0] or 'the answer'} holds {found[1]}")
        return result

    def _invoke_window(
        self,
        records: list[dict[str, Any]],
        context: ProcessingContext,
        limit: int,
        results: list[ProcessingResult | None],
        tally: _Tally,
    ) -> None:
        """Answer records with at most *limit* in flight, settling each as it completes.

        Also a window of one: a stop signal ends this thread at once, and an answer that
        waits on another one is kept. See ``_stays_on_this_thread`` for what has no window.

        Nothing is queued beyond the window, so an action-fatal error leaves at most
        *limit* answers unsettled. Settling (checkpoint, counts, progress) stays on this
        thread, so the store and the counters have one writer.
        """
        with (
            stop_flag() as stopping,
            ThreadPoolExecutor(max_workers=limit, thread_name_prefix="record") as pool,
        ):
            in_flight: dict[Future[ProcessingResult], int] = {}
            try:
                self._fill_and_settle(pool, in_flight, records, context, limit, results, tally)
            except (KeyboardInterrupt, SystemExit, ProviderQuotaStop):
                stopping.set()
                self._keep_answers_in_flight(in_flight, context)
                raise

    def _fill_and_settle(
        self,
        pool: ThreadPoolExecutor,
        in_flight: dict[Future[ProcessingResult], int],
        records: list[dict[str, Any]],
        context: ProcessingContext,
        limit: int,
        results: list[ProcessingResult | None],
        tally: _Tally,
    ) -> None:
        """Keep the window full and settle each record as it completes."""
        next_idx = 0
        while next_idx < len(records) or in_flight:
            while next_idx < len(records) and len(in_flight) < limit:
                # In the window before it is submitted: Ctrl-C can land the moment
                # submit returns, and a record already sent must be found in flight.
                future: Future[ProcessingResult] = Future()
                in_flight[future] = next_idx
                # Each record runs in a copy of this context, so its events and
                # model call are logged against this action.
                pool.submit(
                    self._send,
                    future,
                    contextvars.copy_context(),
                    next_idx,
                    records[next_idx],
                    context,
                )
                next_idx += 1
            done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
            for future in sorted(done, key=in_flight.__getitem__):
                # Out of the window only once settled: Ctrl-C can land mid-checkpoint,
                # and the answer must still be found in flight and kept.
                idx = in_flight[future]
                results[idx] = self._settle(idx, records[idx], context, future.result, tally)
                del in_flight[future]

    def _send(
        self,
        future: Future[ProcessingResult],
        run_context: contextvars.Context,
        idx: int,
        item: Any,
        context: ProcessingContext,
    ) -> None:
        """Answer one record on a worker thread into *future*, unless it was cancelled first.

        Marking the future running is the point after which the request may go out, so a
        record is sent only while its future is in the window an interrupt keeps.
        """
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(run_context.run(self._answer, idx, item, context))
        except BaseException as error:  # noqa: BLE001 - handed to the coordinator, as the pool did
            future.set_exception(error)

    def _keep_answers_in_flight(
        self, in_flight: dict[Future[ProcessingResult], int], context: ProcessingContext
    ) -> None:
        """On an interrupt or a quota stop, wait for the records already sent and checkpoint
        their answers.

        Nothing more is sent: a record that needs one more request, for a repair, a judge or a
        retry, is left for the resume. An answer already paid for is kept, so the resumed run
        does not send that record again; one that raised is left for the resume. An
        answer the interrupt caught mid-checkpoint is written again, over the same row
        and disposition.
        """
        for future in sorted(in_flight, key=in_flight.__getitem__):
            # One not yet started is never sent: cancelled here, its worker skips it.
            if future.cancel() or future.exception() is not None:
                continue
            result = future.result()
            if context.storage_backend and result.source_guid:
                self._checkpoint_record(result, context)

    def _settle(
        self,
        idx: int,
        item: Any,
        context: ProcessingContext,
        answer: Callable[[], ProcessingResult],
        tally: _Tally,
    ) -> ProcessingResult:
        """Take one record's answer and count, checkpoint and report it.

        Per-record errors (RecordContextError, missing template vars) become
        tombstones; action-fatal errors re-raise marked.
        """
        tally.settled += 1
        try:
            result = answer()

            if result.status == ProcessingStatus.SUCCESS:
                tally.successes += 1
            elif result.status == ProcessingStatus.FAILED:
                tally.failures += 1

            # Checkpoint: commit this record's result to SQLite immediately
            # so interrupted runs can resume from where they left off.
            if context.storage_backend and result.source_guid:
                self._checkpoint_record(result, context)

            if tally.settled % 10 == 0 or tally.settled == tally.total:
                fire_event(
                    BatchProcessingProgressEvent(
                        action_name=context.agent_name,
                        processed=tally.settled,
                        total=tally.total,
                        successes=tally.successes,
                        failures=tally.failures,
                    )
                )
            return result

        except RecordContextError as e:
            # Per-record recoverable — build tombstone, continue processing
            record_id = item.get("source_guid", idx) if isinstance(item, dict) else idx
            logger.warning(
                "[%s] Record %s prep failed (context incomplete): %s",
                context.agent_name,
                record_id,
                e,
            )
            tally.failures += 1
            return _build_prep_failed_result(item, context, str(e))
        except TemplateVariableError as e:
            fire_event(
                TemplateRenderingFailedEvent(
                    action_name=context.agent_name,
                    missing_variables=e.missing_variables,
                    error_message=str(e),
                )
            )
            if not e.missing_variables:
                # No variable to blame: a malformed template (already marked
                # action-fatal where it was parsed) or a render failure this
                # record's data provoked. Either way, not a tombstone.
                raise
            # Missing variables — per-record recoverable
            record_id = item.get("source_guid", idx) if isinstance(item, dict) else idx
            logger.warning(
                "[%s] Record %s prep failed (missing template vars): %s",
                context.agent_name,
                record_id,
                e,
            )
            tally.failures += 1
            return _build_prep_failed_result(item, context, str(e))
        except (ConfigurationError, EmptyOutputError) as e:
            mark_action_fatal(e)
            raise
        except ExpectationsExhaustedError:
            # on_exhausted: raise means halt the run, not fail the record.
            raise
        except Exception as e:
            # An on_exhausted: raise halt is action-fatal by definition —
            # the config asked the run to stop. Flattening it into a record
            # result discards the policy with the exception.
            if raised_by_exhaustion_policy(e):
                raise
            # A tool's output that fails its schema is failed here too: it is
            # checked one record at a time, so it indicts this record alone.
            # The result collector reports this record to the user, for
            # online and batch alike. This copy carries the traceback for
            # the log file, and the item index the collector cannot know.
            logger.exception(
                "[%s] Error processing item %d: %s",
                context.agent_name,
                idx,
                str(e),
                extra=DIAGNOSTIC,
            )
            input_record = item if isinstance(item, dict) else None
            # Read the stamped guid — a first-stage record is stamped at
            # ingestion/unified before processing, so re-deriving here would hash the
            # now-stamped item and diverge from the persisted source_data key.
            source_guid = input_record.get("source_guid") if input_record else None
            source_snapshot = (
                TaskPreparer._prepare_source_snapshot(item) if context.is_first_stage else None
            )
            tally.failures += 1
            return ProcessingResult.failed(
                # The cause, unwrapped: every layer above renders this, and
                # the item index is already on the log line just above.
                error=safe_format_error(e),
                source_guid=source_guid,
                source_snapshot=source_snapshot,
                input_record=input_record,
            )

    @staticmethod
    def _checkpoint_record(result: ProcessingResult, context: ProcessingContext) -> None:
        """Write a single record's output, then its disposition, to SQLite immediately.

        Called after each record's LLM call completes so that interrupted
        runs can resume via the DispositionGate carry-forward path. The row goes
        first because the disposition is what the gate carries, and the row is what
        tells the carry that a file stored earlier is older than this answer. A schema
        echo is failed here as well, since the failure the store records as it saves
        the row would be replaced by the disposition written after it.
        """
        backend = context.storage_backend
        result = _reject_schema_echo_result(result, context.action_name)
        if not backend or not result.source_guid:
            return

        disposition = (
            DISPOSITION_SUCCESS
            if result.status == ProcessingStatus.SUCCESS
            else DISPOSITION_FAILED
        )
        reason = result.error if result.status == ProcessingStatus.FAILED else None

        try:
            if result.data:
                # Under the file's stored name: a resume reads the checkpoint only where
                # it finds no stored file, and it looks for both by that one name.
                relative_path = context.target_relative_path
                if relative_path:
                    # Copy records to avoid mutating result.data in-place —
                    # downstream consumers (enrichment, collectors) hold
                    # references to the same dicts.
                    # What the record earned on the way to its answer travels with the
                    # row: enrichment on a resume has nothing else to write `_recovery` from.
                    earned = result.recovery_metadata
                    recovery = {CHECKPOINT_RECOVERY: earned.to_dict()} if earned else {}
                    checkpoint_records = [
                        {**item, "_state": RecordState.PROCESSED, **recovery}
                        if isinstance(item, dict) and "_state" not in item
                        else item
                        for item in result.data
                    ]
                    backend.save_checkpoint_records(
                        context.action_name, relative_path, checkpoint_records
                    )
            backend.set_disposition(
                context.action_name,
                result.source_guid,
                disposition,
                reason=reason,
            )
            logger.info(
                "[%s] Checkpointed record %s (%s)",
                context.action_name,
                result.source_guid,
                disposition,
            )
        except (OSError, sqlite3.Error):
            logger.warning(
                "[%s] Checkpoint write failed for %s — will reprocess on resume",
                context.action_name,
                result.source_guid,
                exc_info=True,
            )

    def process_record(
        self, item: Any, context: ProcessingContext, *, skip_guard: bool = False
    ) -> ProcessingResult:
        """Process a single record: prepare, invoke LLM, handle response, transform.

        Args:
            skip_guard: When False (default), per-record guard evaluates with
                full context from TaskPreparer._load_full_context().  The
                prefilter in UnifiedProcessor is a fast-path optimization;
                per-record guard is the authoritative evaluation.

        Does NOT enrich the result — enrichment is handled by UnifiedProcessor.
        """
        prep_context = PreparationContext.from_processing_context(context)
        prep_context.current_item = item if isinstance(item, dict) else None

        task_preparer = get_task_preparer()
        prepared = task_preparer.prepare(item, prep_context, skip_guard=skip_guard)

        input_record = item if isinstance(item, dict) else None
        source_guid = prepared.source_guid
        source_snapshot = prepared.source_snapshot
        content = prepared.original_content

        fire_event(
            RecordProcessingStartedEvent(
                action_name=context.agent_name,
                record_index=context.record_index,
                source_guid=source_guid or "",
            )
        )

        # Upstream unprocessed — passthrough as tombstone
        if prepared.guard_status == GuardStatus.UPSTREAM_UNPROCESSED:
            reason = quarantine_reason(input_record)
            tombstone = build_tombstone(
                context.action_name,
                input_record,
                reason,
                source_guid=source_guid,
            )
            return ProcessingResult.unprocessed(
                data=[tombstone],
                reason=reason,
                source_guid=source_guid,
                source_snapshot=source_snapshot,
                input_record=input_record,
            )

        # Per-record guard outcomes (only when skip_guard=False)
        if prepared.guard_status == GuardStatus.FILTERED:
            fire_event(
                RecordFilteredEvent(
                    action_name=context.agent_name,
                    record_index=context.record_index,
                    source_guid=source_guid or "",
                    filter_reason=GUARD_FILTER,
                )
            )
            return ProcessingResult.filtered(
                source_guid=source_guid,
                source_snapshot=source_snapshot,
                input_record=input_record,
            )

        if prepared.guard_status == GuardStatus.SKIPPED:
            fire_event(
                RecordFilteredEvent(
                    action_name=context.agent_name,
                    record_index=context.record_index,
                    source_guid=source_guid or "",
                    filter_reason=f"guard_{prepared.guard_behavior}",
                )
            )
            tombstone = build_tombstone(
                context.action_name,
                input_record,
                GUARD_SKIP,
                source_guid=source_guid,
            )
            # Unprocessed, as the prefilter records it: a skip answers nothing.
            return ProcessingResult.unprocessed(
                data=[tombstone],
                reason=GUARD_SKIP,
                source_guid=source_guid,
                source_snapshot=source_snapshot,
                input_record=input_record,
            )

        # Invoke the LLM strategy
        invocation_result = self._invocation_strategy.invoke(prepared, context)

        response = invocation_result.response
        executed = invocation_result.executed
        passthrough_fields = invocation_result.passthrough_fields
        recovery_metadata = invocation_result.recovery_metadata

        # Update prompt trace in storage
        if context.storage_backend is not None and executed and response is not None:
            context.storage_backend.update_prompt_trace_response(
                action_name=context.agent_name,
                record_id=prepared.target_id,
                response_text=whole_characters(
                    deep_json.dumps(response, ensure_ascii=False, default=str)
                ),
                attempt=invocation_result.trace_attempt,
            )

        # Deferred (batch mode)
        if invocation_result.deferred:
            return ProcessingResult.deferred(
                task_id=invocation_result.task_id or "",
                source_guid=source_guid,
                passthrough_fields=passthrough_fields,
                source_snapshot=source_snapshot,
                input_record=input_record,
            )

        # Not executed — exhausted, filtered, or guard skip
        if not executed:
            if response is None:
                if recovery_metadata and (
                    recovery_metadata.retry or recovery_metadata.expectations
                ):
                    empty_content = ExhaustedRecordBuilder.build_empty_content(
                        cast(dict[str, Any], context.agent_config)
                    )
                    extra_metadata: dict[str, Any] | None = None
                    if recovery_metadata.expectations:
                        # Expectations wrap the inner recovery layers, so their
                        # exhaustion is the terminal cause even when inner retry
                        # metadata is also present.
                        tombstone_reason = EXPECTATIONS_EXHAUSTED
                        error_msg, extra_metadata = ExhaustedRecordBuilder.expectations_exhaustion(
                            recovery_metadata.expectations
                        )
                    else:
                        retry = recovery_metadata.retry
                        assert retry is not None
                        tombstone_reason = RETRY_EXHAUSTED
                        error_msg = retry.exhausted_message()
                    tombstone = build_exhausted_tombstone(
                        context.action_name,
                        input_record,
                        empty_content,
                        source_guid=source_guid,
                        extra_metadata=extra_metadata,
                        reason=tombstone_reason,
                    )
                    return ProcessingResult.exhausted(
                        error=error_msg,
                        data=[tombstone],
                        source_guid=source_guid,
                        recovery_metadata=recovery_metadata,
                        source_snapshot=source_snapshot,
                        input_record=input_record,
                    )
                fire_event(
                    RecordFilteredEvent(
                        action_name=context.agent_name,
                        record_index=context.record_index,
                        source_guid=source_guid or "",
                        filter_reason=LLM_LAYER_GUARD_FILTER,
                    )
                )
                return ProcessingResult.filtered(
                    source_guid=source_guid,
                    source_snapshot=source_snapshot,
                    input_record=input_record,
                )
            fire_event(
                RecordFilteredEvent(
                    action_name=context.agent_name,
                    record_index=context.record_index,
                    source_guid=source_guid or "",
                    filter_reason=LLM_LAYER_GUARD_SKIP,
                )
            )
            tombstone = build_tombstone(
                context.action_name,
                input_record,
                GUARD_SKIP,
                source_guid=source_guid,
            )
            return ProcessingResult.unprocessed(
                data=[tombstone],
                reason=GUARD_SKIP,
                source_guid=source_guid,
                source_snapshot=source_snapshot,
                input_record=input_record,
            )

        if context.agent_config.get("terminal"):
            # A sink's side effect is its output: the record passes on whatever it returned.
            response = {}
        # Empty output handling
        elif _is_empty_output(response):
            on_empty = context.agent_config.get("on_empty", "warn")
            input_field_count = len(content) if isinstance(content, dict) else 0

            fire_event(
                RecordEmptyOutputEvent(
                    action_name=context.agent_name,
                    record_index=context.record_index,
                    source_guid=source_guid or "",
                    input_field_count=input_field_count,
                    output=response,
                    on_empty=on_empty,
                )
            )

            if on_empty == "error":
                raise EmptyOutputError(
                    f"Action '{context.agent_name}' produced empty output for record "
                    f"'{source_guid}' (on_empty=error)",
                    context={
                        "agent_name": context.agent_name,
                        "source_guid": source_guid,
                        "output": str(response),
                    },
                )

            if on_empty == "warn":
                return ProcessingResult.failed(
                    error=_empty_warn_reason(
                        context.agent_config, context.agent_name, source_guid
                    ),
                    source_guid=source_guid,
                    source_snapshot=source_snapshot,
                    input_record=input_record,
                )

            # on_empty == "skip": produce tombstone so record is visible in output
            tombstone = build_tombstone(
                context.action_name,
                input_record,
                EMPTY_OUTPUT,
                source_guid=source_guid,
            )
            return ProcessingResult.skipped(
                passthrough_data=tombstone,
                reason=EMPTY_OUTPUT,
                source_guid=source_guid,
                source_snapshot=source_snapshot,
                input_record=input_record,
            )

        # Transform response
        item_existing_content = (
            get_existing_content(item, is_first_stage=context.is_first_stage)
            if isinstance(item, dict)
            else None
        )
        transformed = self._transform_response(
            response,
            content,
            source_guid or "",
            passthrough_fields,
            context,
            existing_content=item_existing_content,
            input_record=input_record,
        )

        # Carry prepared.target_id to output records so the prompt trace
        # (keyed by target_id) can be matched by the scanner.
        # Uses a synthetic source dict because prepared.target_id may not
        # exist on input_record for first-stage actions where the ID is
        # generated by TaskPreparer.prepare().
        for record in transformed:
            if isinstance(record, dict):
                carry_framework_fields(
                    {"target_id": prepared.target_id},
                    record,
                    fields=("target_id",),
                )

        input_size = 1 if not isinstance(response, list) else len(response)
        output_size = len(transformed) if isinstance(transformed, list) else 1
        fire_event(
            RecordTransformedEvent(
                action_name=context.agent_name,
                record_index=context.record_index,
                source_guid=source_guid or "",
                input_size=input_size,
                output_size=output_size,
            )
        )

        return ProcessingResult.success(
            data=transformed,
            source_guid=source_guid,
            passthrough_fields=passthrough_fields,
            source_snapshot=source_snapshot,
            raw_response=response,
            recovery_metadata=recovery_metadata,
            input_record=input_record,
            is_expansion=len(transformed) > 1,
            output_schema=invocation_result.output_schema,
        )

    def _transform_response(
        self,
        response: Any,
        content: Any,
        source_guid: str,
        passthrough_fields: dict[str, Any],
        context: ProcessingContext,
        existing_content: dict[str, Any] | None = None,
        input_record: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Transform LLM response to output format."""
        from agent_actions.processing.helpers import transform_with_passthrough

        return transform_with_passthrough(
            response,
            content,
            source_guid,
            cast(dict[str, Any], context.agent_config),
            action_name=context.action_name,
            passthrough_fields=passthrough_fields,
            existing_content=existing_content,
            input_record=input_record,
        )
