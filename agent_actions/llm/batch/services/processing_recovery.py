"""Async recovery orchestration for batch processing.

State machine:
    Initial batch → retry (if missing_ids) → repair (if expect:) → finalize

A step that would make side calls (an `llm_judge` is one kind) first sends them
as a side batch and resumes once it returns.

Entry points:
    process_recovery_batch() — dispatches on recovery_type
    finalize_batch_output() — convert, write, event, status
    cleanup_recovery() — remove registry entries after finalization
"""

import logging
import time
from collections.abc import Collection
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from agent_actions.errors import BatchEndedEarlyError, ProviderQuotaStop
from agent_actions.llm.batch.core.batch_constants import BatchStatus, RecoveryType
from agent_actions.llm.batch.core.batch_models import BatchIdentity, BatchJobEntry, RecoveryContext
from agent_actions.llm.batch.infrastructure.context import BatchContextManager
from agent_actions.llm.batch.infrastructure.recovery_state import (
    RecoveryState,
    RecoveryStateManager,
    retries_left,
)
from agent_actions.llm.batch.infrastructure.registry import (
    BatchRegistryManager,
)
from agent_actions.llm.batch.processing.reconciler import BatchResultReconciler
from agent_actions.llm.batch.services.collect import filtered_inputs, halt_survives_failure
from agent_actions.llm.batch.services.retry_serialization import (
    deserialize_results,
    serialize_results,
)
from agent_actions.llm.batch.services.shared import quota_answers, retrieve_and_reconcile
from agent_actions.llm.providers.batch_base import BatchResult
from agent_actions.llm.providers.local_batch_records import release_local_batch_record
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events import BatchCompleteEvent
from agent_actions.logging.filters import _redact_sensitive_data
from agent_actions.processing.types import RecoveryMetadata

if TYPE_CHECKING:
    from agent_actions.llm.batch.services.processing import BatchProcessingService
    from agent_actions.processing.evaluation.strategies import ExpectationStrategy

from agent_actions.errors import ConfigurationError
from agent_actions.llm.batch.services.repair_ops import RepairSubmission, pool_records
from agent_actions.llm.batch.services.retry_ops import RetrySubmissionImpossible

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Recovery batch orchestration
# ---------------------------------------------------------------------------


def process_recovery_batch(
    service: "BatchProcessingService",
    batch_id: str,
    file_name: str,
    entry: BatchJobEntry,
    output_directory: str,
    agent_config: dict[str, Any] | None,
    manager: BatchRegistryManager,
    action_name: str | None = None,
    workflow_metadata: dict[str, Any] | None = None,
) -> str | None:
    """Process a recovery batch (retry, repair, or side).

    Returns output file path if complete, None if more recovery is needed.
    """
    parent_file_name = entry.parent_file_name
    if not parent_file_name:
        logger.error(
            "Recovery entry file_name=%s batch_id=%s has no parent_file_name",
            file_name,
            entry.batch_id,
        )
        return None

    effective_action_name = service._resolve_action_name(action_name)
    state = RecoveryStateManager.load(
        service._storage_backend,  # type: ignore[arg-type]
        effective_action_name,  # type: ignore[arg-type]
        parent_file_name,
    )
    # An earlier release registered a side batch before it saved its state. A run that
    # stopped between the two left the state of the round before, whose entry the
    # registration replaced: read against it, the batch would write the file with no records.
    side_state_lost = (
        state is not None
        and entry.recovery_type == RecoveryType.SIDE
        and (
            state.side_kind != entry.side_kind
            or state.side_attempts.get(entry.side_kind or "", 0) != entry.recovery_attempt
        )
    )
    if side_state_lost:
        assert state is not None
        kind = entry.side_kind or ""
        logger.warning(
            "%s batch %s for %s was sent by a run that stopped before it saved the "
            "state of the file. Its replies cannot be read, and the provider has billed "
            "it. Dropping it so %s is processed again from its main batch",
            kind.capitalize() or "Side",
            entry.batch_id,
            parent_file_name,
            parent_file_name,
        )
        if entry.recovery_attempt:
            state.side_attempts[kind] = entry.recovery_attempt
        state.side_kind = None
        state.side_requests = {}
        state.side_waiting = []
        state.side_resumes = None
        RecoveryStateManager.save(
            service._storage_backend,  # type: ignore[arg-type]
            effective_action_name,  # type: ignore[arg-type]
            parent_file_name,
            state,
        )
        manager.remove_batch_job(file_name)
        if entry.batch_id:
            release_local_batch_record(entry.batch_id)
        return None
    if not state:
        # Without state this entry can never be interpreted, and while it exists
        # it supersedes its parent — so leaving it registered wedges the action
        # on the same error every run. Dropping it hands the parent back to the
        # from-scratch path, which is what a missing state means.
        logger.error(
            "No recovery state for parent=%s file_name=%s — dropping the entry so %s "
            "can be processed from scratch",
            parent_file_name,
            file_name,
            parent_file_name,
        )
        manager.remove_batch_job(file_name)
        if entry.batch_id:
            release_local_batch_record(entry.batch_id)
        return None

    agent_config = service._apply_workflow_session_id(agent_config, entry)
    provider = service._client_resolver.get_for_batch_id(
        batch_id, manager, output_directory, agent_config=agent_config
    )

    context = RecoveryContext(
        service=service,
        manager=manager,
        provider=provider,
        agent_config=agent_config or {},
        output_directory=output_directory,
        action_name=effective_action_name,
        start_time=time.time(),
        workflow_metadata=workflow_metadata,
    )
    identity = BatchIdentity(
        batch_id=batch_id,
        file_name=parent_file_name,
        entry=entry,
    )

    context_map = service._context_manager.load_batch_context_map(
        service._storage_backend,  # type: ignore[arg-type]
        effective_action_name,  # type: ignore[arg-type]
        parent_file_name,
    )

    # A terminally failed batch has nothing to retrieve; the empty result set
    # is exactly what it delivered, and the handlers below count the spent
    # attempt from it.
    if entry.status in (BatchStatus.FAILED, BatchStatus.CANCELLED):
        logger.info(
            "Recovery batch %s for parent=%s is %s at the provider — "
            "continuing recovery with no results",
            batch_id,
            parent_file_name,
            entry.status,
        )
        recovery_results: list[BatchResult] = []
    else:
        answers_side_calls = entry.recovery_type == RecoveryType.SIDE
        recovery_results = retrieve_and_reconcile(
            provider,
            batch_id,
            output_directory,
            # A side batch answers side calls, not the records of the map, and its
            # replies are read by their requester's own rules, not the action's mode.
            context_map=None if answers_side_calls else context_map,
            sent_ids=_ids_of_the_round(entry, state),
            record_count=entry.record_count,
            file_name=file_name,
            agent_config=None if answers_side_calls else agent_config or {},
            usage_kind=entry.usage_kind,
            vendor=entry.provider,
            model=(state.side_model if answers_side_calls else None)
            or (agent_config or {}).get("model_name"),
        )

    accumulated = deserialize_results(state.accumulated_results)

    # One wrapper for all of them: a halt parked inside any handler must not be
    # lost to an unrelated failure on the way to the finaliser.
    handlers = {
        RecoveryType.RETRY: handle_retry_recovery,
        RecoveryType.REPAIR: handle_repair_recovery,
        RecoveryType.SIDE: handle_side_recovery,
    }
    handler = handlers.get(entry.recovery_type) if entry.recovery_type else None
    if handler is not None:
        with halt_survives_failure(context):
            return handler(
                context,
                identity,
                state=state,
                recovery_results=recovery_results,
                accumulated=accumulated,
                context_map=context_map,
            )

    logger.error("Unknown recovery_type: %s", entry.recovery_type)
    return None


# ---------------------------------------------------------------------------
# Retry recovery
# ---------------------------------------------------------------------------


def handle_retry_recovery(
    context: RecoveryContext,
    identity: BatchIdentity,
    state: RecoveryState,
    recovery_results: list[BatchResult],
    accumulated: list[BatchResult],
    context_map: dict[str, Any],
) -> str | None:
    """Handle retry recovery batch completion."""
    merged, still_missing, updated_counts, _ = (
        context.service._retry_service.process_retry_results(
            results=recovery_results,
            accumulated_results=accumulated,
            context_map=context_map,
            record_failure_counts=state.record_failure_counts,
            missing_ids=set(state.missing_ids),
        )
    )
    still_missing = BatchResultReconciler.resendable_ids(
        BatchResultReconciler.retriable_ids(still_missing, merged), context_map
    )

    submission_impossible = False
    left = retries_left(state.retry_attempt, state.retry_max_attempts)
    if still_missing and left > 0:
        next_attempt = state.retry_attempt + 1
        try:
            sender, vendor = recovery_sender(
                context.service, context.provider, identity.entry, context.agent_config
            )
            submission = context.service._retry_service.submit_retry_batch(
                provider=sender,
                missing_ids=still_missing,
                context_map=context_map,
                output_directory=context.output_directory,
                file_name=identity.file_name,
                agent_config=context.agent_config,
                workflow_metadata=context.workflow_metadata,
            )
        except RetrySubmissionImpossible as exc:
            # No later pass changes this: the records cannot be rebuilt into a
            # batch at all, so the loop has genuinely given up on them.
            logger.warning("Retry for %s cannot be resubmitted: %s", identity.file_name, exc)
            submission, submission_impossible = None, True
        if submission:
            state.retry_attempt = next_attempt
            state.missing_ids = list(still_missing)
            state.record_failure_counts = updated_counts
            state.accumulated_results = serialize_results(merged)
            register_recovery_batch(
                context.manager,
                submission,
                identity.file_name,
                vendor,
                RecoveryType.RETRY,
                next_attempt,
                state=state,
            )
            return None

    exhausted_recovery = None
    if still_missing and (left <= 0 or submission_impossible):
        exhausted_recovery = context.service._retry_service.build_exhausted_recovery(
            still_missing, updated_counts
        )
        # The repair finaliser rebuilds exhaustion from missing_ids: a record failed for
        # good this round is failed, not exhausted.
        state.missing_ids = list(still_missing)
        state.record_failure_counts = updated_counts
    elif still_missing:
        # A transient submission failure with attempts left. These records are not
        # exhausted, and the id set must be cleared as well as the stamp withheld:
        # the repair finaliser rebuilds exhaustion from missing_ids,
        # so leaving it populated reinstates exactly what was just declined.
        state.missing_ids = []
        logger.warning(
            "Retry submission for %s did not go out with %d of %d attempts left; "
            "%d record(s) carried forward unexhausted",
            identity.file_name,
            left,
            state.retry_max_attempts,
            len(still_missing),
        )
    else:
        # Every record came back, so nothing is exhausted for the finaliser to rebuild.
        state.missing_ids = []

    if not check_and_submit_repair(
        context, identity, batch_results=merged, context_map=context_map, recovery_state=state
    ):
        # Deferring skips the finaliser, which is the only place a parked halt is
        # raised, and the context does not survive the pass. Nothing is written on
        # this path, so raising here costs no records.
        raise_pending_exhaustion(context)
        return None

    return _finalize_and_cleanup(
        context,
        identity,
        batch_results=merged,
        context_map=context_map,
        exhausted_recovery=exhausted_recovery,
    )


# ---------------------------------------------------------------------------
# Finalization + cleanup
# ---------------------------------------------------------------------------


class HaltCarrier(Protocol):
    """What parks a halt for a finaliser: a file's recovery context, or a whole collect pass."""

    pending_exhaustion: BaseException | None


def park_halt(context: HaltCarrier, pending: BaseException | None) -> None:
    """Keep the first halt decided for this file, and say so when a second is dropped.

    Only one error can be raised, and the run stops either way — but an operator
    reading the message would otherwise never learn the other policy had also
    given up.
    """
    if pending is None:
        return
    if context.pending_exhaustion is None:
        context.pending_exhaustion = pending
        return
    logger.warning(
        "A second exhaustion policy also stopped this file; raising the first. Also: %s: %s",
        type(pending).__name__,
        pending,
    )


def _ids_of_the_round(entry: BatchJobEntry, state: RecoveryState) -> list[str]:
    """The records that the round of *entry* was sent for; none where the state names none."""
    if entry.recovery_type == RecoveryType.RETRY:
        return list(state.missing_ids)
    if entry.recovery_type == RecoveryType.REPAIR:
        return list(state.repair_submitted_ids)
    return []


def finalize_batch_output(
    context: RecoveryContext,
    identity: BatchIdentity,
    batch_results: list[BatchResult],
    context_map: dict[str, Any],
    exhausted_recovery: dict[str, RecoveryMetadata] | None = None,
) -> str:
    """Finalize batch processing: collect, write output, fire events."""
    service = context.service
    effective_action_name = service._resolve_action_name(context.action_name)
    refused = quota_answers(identity.entry.provider, batch_results)
    if refused:
        # A quota stop fails no record: these keep no row and no outcome of this batch.
        held = {str(result.custom_id) for result in refused}
        batch_results = [r for r in batch_results if str(r.custom_id) not in held]
        context_map = {key: row for key, row in context_map.items() if str(key) not in held}
    processed_data, _stats, converted_halt = service._convert_batch_results_to_workflow_format(
        batch_results,
        context_map=context_map,
        output_directory=context.output_directory,
        agent_config=context.agent_config,
        exhausted_recovery=exhausted_recovery,
        action_name=effective_action_name,
        file_name=identity.file_name,
    )

    # The conversion hands back a retry-exhaustion halt rather than throwing it,
    # for the same reason the expectations policy does. An expectations halt was
    # decided first, so it keeps precedence.
    park_halt(context, converted_halt)

    output_file = service._determine_output_path(
        context.output_directory, identity.file_name, identity.batch_id
    )
    # Not the context map: the gate narrows before the map is built, so the map holds
    # only what was submitted and reading it deletes the rows of everything it carried.
    batch_inputs: list[str] | None = None
    takes_no_input = False
    if service._storage_backend and identity.file_name:
        batch_inputs = BatchContextManager.load_batch_inputs(
            service._storage_backend, effective_action_name, identity.file_name
        )
        takes_no_input = BatchContextManager.takes_no_input(
            service._storage_backend, effective_action_name, identity.file_name
        )
    service._write_batch_output(
        output_file,
        processed_data,
        context.output_directory,
        context.action_name,
        batch_inputs=batch_inputs or (),
        filtered=filtered_inputs(context_map),
        takes_no_input=takes_no_input,
    )

    elapsed_time = time.time() - context.start_time
    total_count = len(batch_results)
    successful_count = sum(1 for r in batch_results if BatchResultReconciler.is_answered(r))

    fire_event(
        BatchCompleteEvent(
            batch_id=identity.batch_id,
            action_name=effective_action_name,
            total=total_count,
            completed=successful_count,
            failed=total_count - successful_count,
            elapsed_time=elapsed_time,
        )
    )

    context.manager.update_status(identity.batch_id, BatchStatus.COMPLETED)
    if refused:
        text = _redact_sensitive_data(str(refused[0].error))
        park_halt(context, ProviderQuotaStop(identity.entry.provider, text))
    else:
        park_halt(context, _ended_early(identity, batch_results, exhausted_recovery or {}))
    # Separate from the status: a provider poll writes COMPLETED as soon as the
    # batch finishes, so only a stamp set here distinguishes results that were
    # written from results that merely exist. Stamped on the file rather than
    # the batch, because a recovery round finalises under its own id and the
    # cleanup below then removes that entry.
    context.manager.mark_collected(identity.file_name)
    return str(output_file)


def _ended_early(
    identity: BatchIdentity, batch_results: list[BatchResult], given_up: Collection[str]
) -> BatchEndedEarlyError | None:
    """The error that has the next run send what the provider did not reach.

    Only for requests no retry was sent for: one whose retries are spent is *given_up*.
    """
    left = [r for r in batch_results if r.cut_short and str(r.custom_id) not in given_up]
    if not left:
        return None
    return BatchEndedEarlyError(
        f"{identity.file_name}: the provider ended the batch before it answered {len(left)} of "
        f"{len(batch_results)} requests. The answers it gave are stored. The next run sends "
        "only the requests without an answer",
        context={"file_name": identity.file_name, "batch_id": identity.batch_id},
    )


def cleanup_recovery(
    context: RecoveryContext,
    identity: BatchIdentity,
) -> None:
    """Drop the recovery entries this file spawned, and the records naming them.

    An entry going means nothing can be sent back to the batch it named, so its
    record has nothing left to say. Read before the removal, which is what names
    them.

    The parent entry is not one of these — it survives finalisation, and `agac
    retry` replays the batch id it still holds.
    """
    spent = [
        entry.batch_id
        for entry in (context.manager.get_all_jobs() or {}).values()
        if entry.batch_id and entry.parent_file_name == identity.file_name
    ]

    context.service._cleanup_recovery_entries(context.manager, identity.file_name)

    for batch_id in sorted(spent):
        release_local_batch_record(batch_id)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


# A repair round in one of these states will never return records, so it no
# longer owns them and the loop must be free to move on.
_ROUND_ENDED_WITHOUT_RESULTS = frozenset({BatchStatus.FAILED, BatchStatus.CANCELLED})


def _repair_round_in_flight(
    context: RecoveryContext,
    identity: BatchIdentity,
    recovery_type: RecoveryType = RecoveryType.REPAIR,
) -> bool:
    """Whether a repair round (or a round of *recovery_type*) for this file still owns its records.

    The provider is asked, not the registry. A recovery entry is written
    SUBMITTED and only marked COMPLETED inside `finalize_batch_output`, so its
    status reads as running for the whole life of the file — a round the
    provider had failed would defer every later pass and the output would never
    be written at all.

    A completed round still owns them: its results have not been folded in yet,
    and starting another would buy a second generation of each record. Only a
    round that ended without results releases them.

    A status read that fails is left to propagate. The per-file handler logs it
    and moves to the next file, which beats guessing: "nothing running" pays
    twice, "something running" never finalises.
    """
    jobs = context.manager.get_all_jobs() or {}
    rounds = [
        entry
        for entry in jobs.values()
        if entry.parent_file_name == identity.file_name
        and entry.recovery_type == recovery_type
        and entry.batch_id
    ]
    for entry in rounds:
        if _holder(context, identity, entry).check_status(entry.batch_id) in (
            _ROUND_ENDED_WITHOUT_RESULTS
        ):
            logger.warning(
                "[%s] %s round %s ended at the provider without results (%s); "
                "its records are back in play",
                identity.file_name,
                str(entry.recovery_name).capitalize(),
                entry.recovery_attempt,
                entry.batch_id,
            )
            continue
        return True
    return False


def _holder(context: RecoveryContext, identity: BatchIdentity, entry: BatchJobEntry) -> Any:
    """The client of the vendor that holds the batch of *entry*.

    A round sent after an edit of ``model_vendor`` is not at the vendor of the file's batch.
    """
    if entry.provider == identity.entry.provider:
        return context.provider
    return context.service._client_resolver.get_for_batch_id(
        entry.batch_id,
        context.manager,
        context.output_directory,
        agent_config=context.agent_config,
    )


def _not_sent(repairable: list[BatchResult], submission: RepairSubmission) -> list[BatchResult]:
    """The records a round set out to repair and did not send: a guard turned them
    away at preparation, or they could not be prepared. The round ends for them."""
    sent = set(submission.sent_ids)
    return [r for r in repairable if str(r.custom_id) not in sent]


def _exhaust(
    context: RecoveryContext,
    strategy: "ExpectationStrategy",
    exhausted: list[BatchResult],
    attempts: int,
) -> None:
    """End the loop for *exhausted*, applying the action's on_exhausted."""
    from agent_actions.llm.batch.services.repair_ops import (
        apply_exhaustion_policy,
        stamp_exhausted,
    )

    if not exhausted:
        return
    strategy.write_verdicts(exhausted)
    stamp_exhausted(exhausted, strategy, attempts)
    park_halt(
        context,
        apply_exhaustion_policy(
            exhausted, strategy, context.service._resolve_action_name(context.action_name)
        ),
    )


def check_and_submit_repair(
    context: RecoveryContext,
    identity: BatchIdentity,
    batch_results: list[BatchResult],
    context_map: dict[str, Any],
    recovery_state: RecoveryState | None = None,
) -> bool:
    """Evaluate `expect:` and, under a repair policy, submit the next round.

    Returns True when processing should continue — the suite passed, the action
    does not repair, or the iterations are spent. False when a repair batch was
    submitted and the caller should defer.

    On True, *batch_results* holds what the caller should write: a resume of the
    original batch arrives with the results it produced before any repair round,
    so anything the loop has since rewritten is folded in over them.
    """
    from agent_actions.llm.batch.services.judge_ops import judge_verdicts, with_judge_results
    from agent_actions.llm.batch.services.repair_ops import (
        build_repair_strategy,
        carry_forward,
        submit_repair_batch,
    )
    from agent_actions.llm.batch.services.retry_serialization import serialize_results
    from agent_actions.processing.evaluation import EvaluationLoop

    # Load before building the strategy: the counter and the judge budget both
    # live in persisted state. An entry point that receives None and reads the
    # counter as attempt 0 can never stop iterating, and one that rebuilds the
    # service without the balance spends the budget again every round.
    if recovery_state is None:
        # Every caller that has a live state passes it; the ones that pass None
        # are the re-entry paths, and the persisted bookkeeping is the only
        # record of where the loop got to. A phase guard cannot separate stale
        # from live here — a run that crashed mid-repair leaves a REPAIR state
        # too — so the budget's staleness is a known limitation, not something
        # to approximate by discarding state the repair loop needs.
        recovery_state = RecoveryStateManager.load(
            context.service._storage_backend,
            context.service._resolve_action_name(context.action_name),
            identity.file_name,
        )

    # The original batch's entry is never retired, so a resume can arrive here
    # while the side batch this step waits on is still out. That batch owns the
    # step: sending another pays for every call twice.
    if (
        recovery_state is not None
        and recovery_state.side_requests
        and _repair_round_in_flight(context, identity, RecoveryType.SIDE)
    ):
        kind = recovery_state.side_kind or ""
        logger.info(
            "[%s] %s batch %d is still out; deferring to it",
            identity.file_name,
            kind.capitalize(),
            recovery_state.side_attempts.get(kind, 0),
        )
        return False

    strategy = build_repair_strategy(
        context.agent_config,
        recovery_state.repair_judge_budget_remaining if recovery_state else None,
        judge_verdicts(recovery_state),
        context_map,
    )
    if strategy is None:
        if _send_side_batch(
            context, identity, recovery_state, batch_results, "evaluate", context_map
        ):
            return False
        recovery_state = recovery_state or _stored_state(context, identity)
        # Observe mode validates in the result writer, so the verdicts go with the config.
        context.agent_config = with_judge_results(context.agent_config, recovery_state)
        return True

    # The original batch's registry entry is never retired, so a resume
    # re-enters here holding the pre-repair results. Whatever the loop has
    # already rewritten supersedes them, or finalising this pass would ship the
    # stale content and throw the pool away.
    if recovery_state and recovery_state.graduated_results:
        batch_results[:] = deserialize_results(
            pool_records(
                serialize_results(batch_results),
                deserialize_results(recovery_state.graduated_results),
            )
        )

    if _send_side_batch(context, identity, recovery_state, batch_results, "evaluate", context_map):
        return False
    recovery_state = recovery_state or _stored_state(context, identity)
    # A call that could not be sent has its result in the state now.
    strategy = build_repair_strategy(
        context.agent_config,
        recovery_state.repair_judge_budget_remaining if recovery_state else None,
        judge_verdicts(recovery_state),
        context_map,
    )
    assert strategy is not None

    loop = EvaluationLoop(strategy)
    graduated, still_failing, _failure_types = loop.split(batch_results)
    loop.tag_graduated(graduated)
    strategy.write_verdicts(graduated)

    # A result with no content failed at the provider, not at its expectations,
    # so there is nothing to regenerate from. It still has to reach the output
    # carrying its own error — dropping it here would turn a reported API
    # failure into a silent "never returned" passthrough.
    repairable = [r for r in still_failing if r.content is not None]
    unrepairable = [r for r in still_failing if r.content is None]

    # The original batch's entry is never retired, so every resume arrives here
    # with the same records. A live round owns the ones it is regenerating:
    # sending them again buys a second generation of each, and only one of the
    # two can finalise — the loser is orphaned when the winner deletes the
    # state. Records it never held are not its to hold up.
    held = set(recovery_state.repair_submitted_ids) if recovery_state else set()
    if held.intersection(r.custom_id for r in repairable) and _repair_round_in_flight(
        context, identity
    ):
        logger.info(
            "[%s] A repair round is already regenerating %s; deferring to it",
            identity.file_name,
            sorted(held),
        )
        return False

    # max_iterations counts total generations, and the first one already
    # happened — so the rounds available here are one fewer.
    max_rounds = max(strategy.max_attempts - 1, 0)
    current_attempt = recovery_state.repair_attempt if recovery_state else 0

    def _give_up(exhausted: list[BatchResult]) -> bool:
        """Stop the loop for *exhausted*, applying the action's on_exhausted.

        Every exit from here is the loop ending for those records, so they all
        settle the policy the same way — otherwise whether a run halts depends
        on which exit the pass happened to take. Not for a request that the provider never
        reached: it failed no rule, and the next run sends it (``_ended_early``).
        """
        judged = [r for r in exhausted if not r.cut_short]
        _exhaust(context, strategy, judged, current_attempt + 1)
        return True

    if not repairable:
        return _give_up(still_failing)

    if current_attempt >= max_rounds:
        return _give_up(still_failing)

    next_attempt = current_attempt + 1
    try:
        sender, vendor = recovery_sender(
            context.service, context.provider, identity.entry, context.agent_config
        )
    except RetrySubmissionImpossible as exc:
        logger.warning("Repair for %s cannot be submitted: %s", identity.file_name, exc)
        return _give_up(still_failing)
    submission = submit_repair_batch(
        action_indices=context.service._action_indices,
        dependency_configs=context.service._dependency_configs,
        storage_backend=context.service._storage_backend,
        provider=sender,
        failed_results=repairable,
        strategy=strategy,
        context_map=context_map,
        output_directory=context.output_directory,
        file_name=identity.file_name,
        agent_config=context.agent_config,
        attempt=next_attempt,
        workflow_metadata=context.workflow_metadata,
    )
    if not submission:
        return _give_up(still_failing)
    not_sent = _not_sent(repairable, submission)
    _exhaust(context, strategy, not_sent, next_attempt)

    state = carry_forward(
        recovery_state,
        repair_attempt=next_attempt,
        repair_max_attempts=max_rounds,
        graduated=graduated + unrepairable + not_sent,
        submitted_ids=list(submission.sent_ids),
        judge_budget_remaining=strategy.judge_budget_remaining,
    )
    state.repair_submitted_results = _answers_sent_for_repair(repairable, submission)
    register_recovery_batch(
        context.manager,
        submission,
        identity.file_name,
        vendor,
        RecoveryType.REPAIR,
        next_attempt,
        state=state,
    )
    logger.info(
        "[%s] Repair round %d/%d submitted for %d record(s); deferring",
        identity.file_name,
        next_attempt,
        max_rounds,
        len(submission.sent_ids),
    )
    return False


def _answers_sent_for_repair(
    repairable: list[BatchResult], submission: RepairSubmission
) -> list[dict[str, Any]]:
    sent = set(submission.sent_ids)
    return serialize_results([r for r in repairable if str(r.custom_id) in sent])


def _with_the_answers_not_reached(
    context: RecoveryContext,
    identity: BatchIdentity,
    state: RecoveryState,
    returned: list[BatchResult],
) -> list[BatchResult]:
    """*returned*, with its last answer for each record of a repair batch that its provider
    ended before it reached the record.

    A record refused for quota is not one: it goes to the pool as it is, so
    ``finalize_batch_output`` leaves it out and stops the run, and the next run sends it.
    """
    refused = quota_answers(identity.entry.provider, returned)
    if refused:
        held = {str(r.custom_id) for r in refused}
        returned = [r for r in returned if str(r.custom_id) not in held]
        state.graduated_results = pool_records(state.graduated_results, refused)
        state.repair_submitted_ids = [i for i in state.repair_submitted_ids if str(i) not in held]
        state.repair_submitted_results = [
            r for r in state.repair_submitted_results if str(r["custom_id"]) not in held
        ]
    reached = {str(r.custom_id) for r in returned if not r.cut_short}
    last = [r for r in state.repair_submitted_results if r["custom_id"] not in reached]
    state.repair_submitted_results = []
    if not last or (
        not any(r.cut_short for r in returned)
        and _ended_early_as(context.provider, identity.batch_id) is None
    ):
        return returned
    logger.warning(
        "[%s] The provider ended repair round %d before it reached %d record(s): each keeps "
        "the answer it had",
        identity.file_name,
        state.repair_attempt,
        len(last),
    )
    kept = {r["custom_id"] for r in last}
    return [r for r in returned if str(r.custom_id) not in kept] + deserialize_results(last)


def _ended_early_as(provider: Any, batch_id: str) -> str | None:
    try:
        how: str | None = provider.ended_early(batch_id)
        return how
    except Exception as error:
        logger.warning("Batch %s: the provider could not say how it ended (%s)", batch_id, error)
        return None


def handle_repair_recovery(
    context: RecoveryContext,
    identity: BatchIdentity,
    state: RecoveryState,
    recovery_results: list[BatchResult],
    accumulated: list[BatchResult],
    context_map: dict[str, Any],
) -> str | None:
    """Continue the repair loop when a repair batch comes back."""
    from agent_actions.llm.batch.services.judge_ops import judge_verdicts
    from agent_actions.llm.batch.services.repair_ops import (
        apply_exhaustion_policy,
        build_repair_strategy,
        dropped_from,
        stamp_exhausted,
        submit_repair_batch,
    )
    from agent_actions.processing.evaluation import EvaluationLoop

    if identity.entry is not None and identity.entry.recovery_type == RecoveryType.REPAIR:
        recovery_results = _with_the_answers_not_reached(
            context, identity, state, recovery_results
        )

    strategy = build_repair_strategy(
        context.agent_config,
        state.repair_judge_budget_remaining,
        judge_verdicts(state),
        context_map,
    )

    if strategy is None:
        return _finalize_and_cleanup(
            context,
            identity,
            batch_results=deserialize_results(
                pool_records(state.graduated_results, recovery_results)
            ),
            context_map=context_map,
        )

    if _send_side_batch(context, identity, state, recovery_results, "repair", context_map):
        raise_pending_exhaustion(context)
        return None
    # A call that could not be sent has its result in the state now.
    strategy = build_repair_strategy(
        context.agent_config,
        state.repair_judge_budget_remaining,
        judge_verdicts(state),
        context_map,
    )
    assert strategy is not None

    loop = EvaluationLoop(strategy)
    graduated, still_failing, _failure_types = loop.split(recovery_results)
    loop.tag_graduated(graduated)
    strategy.write_verdicts(graduated)
    state.graduated_results = pool_records(state.graduated_results, graduated)
    state.evaluation_strategy_name = strategy.name

    # A record submitted for repair that the provider never returned is in
    # neither bucket. It still has to reach the output, carrying the verdict it
    # had when it was sent.
    dropped_ids = dropped_from(state.repair_submitted_ids, recovery_results)
    # This round has come back, so it no longer holds anything: leaving the ids
    # in place reads as a round still running and defers every continuation.
    state.repair_submitted_ids = []
    if dropped_ids:
        logger.warning(
            "[%s] Repair round %d: provider dropped %d record(s): %s",
            identity.file_name,
            state.repair_attempt,
            len(dropped_ids),
            sorted(dropped_ids),
        )
        # The record was sent for repair, so it is in none of the pools this
        # pass has: it must be reconstructed as a failure rather than left to
        # become a silent "never returned" passthrough.
        dropped = [
            BatchResult(
                custom_id=cid,
                content=None,
                success=False,
                error=f"Repair round {state.repair_attempt} did not return this record",
            )
            for cid in sorted(dropped_ids)
        ]
        stamp_exhausted(dropped, strategy, state.repair_attempt)
        still_failing.extend(dropped)

    repairable = [r for r in still_failing if r.content is not None]
    # Anything not going back to the model — a provider failure, or a record the
    # last round never returned — has to enter the persisted pool now. Only
    # what is resubmitted comes back on the next pass; the rest would be in no
    # pool at all and would vanish from the output.
    carried = [r for r in still_failing if r.content is None]
    if repairable and state.repair_attempt < state.repair_max_attempts:
        next_attempt = state.repair_attempt + 1
        submission = None
        try:
            sender, vendor = recovery_sender(
                context.service, context.provider, identity.entry, context.agent_config
            )
        except RetrySubmissionImpossible as exc:
            logger.warning("Repair for %s cannot be submitted: %s", identity.file_name, exc)
        else:
            submission = submit_repair_batch(
                action_indices=context.service._action_indices,
                dependency_configs=context.service._dependency_configs,
                storage_backend=context.service._storage_backend,
                provider=sender,
                failed_results=repairable,
                strategy=strategy,
                context_map=context_map,
                output_directory=context.output_directory,
                file_name=identity.file_name,
                agent_config=context.agent_config,
                attempt=next_attempt,
                workflow_metadata=context.workflow_metadata,
            )
        if submission:
            not_sent = _not_sent(repairable, submission)
            _exhaust(context, strategy, not_sent, next_attempt)
            carried.extend(not_sent)
            state.repair_attempt = next_attempt
            state.repair_submitted_ids = list(submission.sent_ids)
            state.repair_submitted_results = _answers_sent_for_repair(repairable, submission)
            state.repair_judge_budget_remaining = strategy.judge_budget_remaining
            state.graduated_results = pool_records(
                state.graduated_results, carried, in_flight=state.repair_submitted_ids
            )
            register_recovery_batch(
                context.manager,
                submission,
                identity.file_name,
                vendor,
                RecoveryType.REPAIR,
                next_attempt,
                state=state,
            )
            raise_pending_exhaustion(context)
            return None

    pending = None
    if still_failing:
        strategy.write_verdicts(still_failing)
        stamp_exhausted(still_failing, strategy, state.repair_attempt + 1)
        pending = apply_exhaustion_policy(
            still_failing, strategy, context.service._resolve_action_name(context.action_name)
        )

    # Through the pool rather than concatenated: the returning copy of a record
    # supersedes whatever the pool still holds for it, so one id is one row.
    final_results = deserialize_results(pool_records(state.graduated_results, still_failing))

    # Rebuilt from the retry bookkeeping the repair round carried forward, so a
    # record's retry exhaustion is not lost just because a repair also happened.
    exhausted_recovery = None
    if state.missing_ids:
        exhausted_recovery = context.service._retry_service.build_exhausted_recovery(
            set(state.missing_ids), state.record_failure_counts
        )

    # Parked last: everything above can throw, and the outer loop answers an error
    # not declared fatal by logging and moving to the next file. Through park_halt
    # so a policy that decided nothing cannot write None over one that did.
    park_halt(context, pending)
    return _finalize_and_cleanup(
        context,
        identity,
        batch_results=final_results,
        context_map=context_map,
        exhausted_recovery=exhausted_recovery,
    )


def _send_side_batch(
    context: RecoveryContext,
    identity: BatchIdentity,
    state: RecoveryState | None,
    results: list[BatchResult],
    resumes: str,
    context_map: dict[str, Any],
) -> bool:
    """Send the side calls the step reading *results* would make, as a side batch.

    Each registered requester is asked in turn, and the first with calls to make
    has them sent; another kind's go out when the step runs again. True when a
    batch went out and the step must defer: *results* are saved with the state,
    and `handle_side_recovery` runs the step named by *resumes* again once the
    batch returns, with those calls answered. A call whose request cannot be sent
    fails alone, its result saved with the state; when False comes back after that,
    the caller reads the results from the stored state.
    """
    from agent_actions.llm.batch.services.side_batch import (
        SideStep,
        side_requesters,
        submit_side_batch,
    )
    from agent_actions.llm.side_calls import SideReplies

    step = SideStep(
        context.agent_config,
        results,
        state if state is not None else RecoveryState(),
        context_map,
    )
    action_name = context.service._resolve_action_name(context.action_name)
    for requester in side_requesters():
        kind = requester.kind
        while True:
            calls = requester.collect(step)
            if not calls:
                break
            # Registering a side batch retires the file's live round; one still regenerating
            # these records is left to finish, and this step makes its calls as it always did.
            if (
                resumes == "evaluate"
                and state is not None
                and state.repair_submitted_ids
                and _repair_round_in_flight(context, identity)
            ):
                return False

            attempt = step.state.side_attempts.get(kind, 0) + 1
            try:
                sender, vendor = recovery_sender(
                    context.service, context.provider, identity.entry, context.agent_config
                )
            except RetrySubmissionImpossible as exc:
                logger.info("%s; the %s calls go out online", exc, kind)
                return False
            submission = submit_side_batch(
                sender,
                kind,
                calls,
                context.agent_config,
                file_name=identity.file_name,
                attempt=attempt,
                output_directory=context.output_directory,
            )
            requester.sent(step, submission.sent)
            settled = step.state.side_results.setdefault(kind, {})
            for key, error in submission.unsent.items():
                settled[key] = requester.settle(key, SideReplies(error=error))
            if submission.batch_id is None:
                RecoveryStateManager.save(
                    context.service._storage_backend, action_name, identity.file_name, step.state
                )
                continue

            saved = step.state
            saved.side_attempts[kind] = attempt
            saved.side_kind = kind
            saved.side_requests = submission.requests
            saved.side_model = next(iter(submission.sent.values())).model
            saved.side_waiting = serialize_results(results)
            saved.side_resumes = resumes
            register_recovery_batch(
                context.manager,
                (submission.batch_id, len(submission.requests)),
                identity.file_name,
                vendor,
                RecoveryType.SIDE,
                attempt,
                side_kind=kind,
                state=saved,
            )
            logger.info(
                "[%s] %s batch %d submitted for %d record(s); deferring",
                identity.file_name,
                kind.capitalize(),
                attempt,
                len(results),
            )
            return True
    return False


def _stored_state(context: RecoveryContext, identity: BatchIdentity) -> RecoveryState | None:
    return RecoveryStateManager.load(
        context.service._storage_backend,
        context.service._resolve_action_name(context.action_name),
        identity.file_name,
    )


def handle_side_recovery(
    context: RecoveryContext,
    identity: BatchIdentity,
    state: RecoveryState,
    recovery_results: list[BatchResult],
    accumulated: list[BatchResult],
    context_map: dict[str, Any],
) -> str | None:
    """Hand a returned side batch's replies to its requester, then run the step that waited on
    it."""
    from agent_actions.llm.batch.services.side_batch import read_side_batch, side_requester

    kind = state.side_kind or ""
    requester = side_requester(kind)
    settled = state.side_results.setdefault(kind, {})
    for key, replies in read_side_batch(recovery_results, state.side_requests, kind).items():
        settled[key] = requester.settle(key, replies)
    waiting = deserialize_results(state.side_waiting)
    resumes = state.side_resumes
    state.side_kind = None
    state.side_requests = {}
    state.side_model = None
    state.side_waiting = []
    state.side_resumes = None

    if resumes == "repair":
        return handle_repair_recovery(
            context,
            identity,
            state=state,
            recovery_results=waiting,
            accumulated=accumulated,
            context_map=context_map,
        )

    if not check_and_submit_repair(
        context, identity, batch_results=waiting, context_map=context_map, recovery_state=state
    ):
        raise_pending_exhaustion(context)
        return None

    exhausted_recovery = None
    if state.missing_ids:
        exhausted_recovery = context.service._retry_service.build_exhausted_recovery(
            set(state.missing_ids), state.record_failure_counts
        )
    return _finalize_and_cleanup(
        context,
        identity,
        batch_results=waiting,
        context_map=context_map,
        exhausted_recovery=exhausted_recovery,
    )


def raise_pending_exhaustion(context: HaltCarrier) -> None:
    """Halt the run for `on_exhausted: raise`, once nothing is left to lose.

    Called from the finalisers rather than the policy itself: batch writes its
    file once at the end, so raising earlier takes down every record the round
    had already graduated. Callers park on the statement before the finaliser,
    because anything that throws in between reaches the outer loop, which logs
    an error not declared fatal and moves on — forgetting the halt.

    Also called before every early return that would otherwise skip a finaliser
    while a halt is parked. Those paths write nothing, so raising there costs no
    records — but returning past a parked halt discards it, and the context does
    not survive the pass. Two of those sites are not reachable today; the guard
    is uniform so that making one reachable does not silently reintroduce the
    loss.
    """
    pending = context.pending_exhaustion
    if pending is None:
        return
    context.pending_exhaustion = None
    raise pending


def _finalize_and_cleanup(
    context: RecoveryContext,
    identity: BatchIdentity,
    batch_results: list[BatchResult],
    context_map: dict[str, Any],
    exhausted_recovery: dict[str, RecoveryMetadata] | None = None,
) -> str:
    """Finalize the output, then clean up the registry entries and the recovery state.

    The state goes last: a round whose state is gone is paid again, while a state without a
    round is read by nobody.
    """
    output_path = finalize_batch_output(
        context,
        identity,
        batch_results=batch_results,
        context_map=context_map,
        exhausted_recovery=exhausted_recovery,
    )
    cleanup_recovery(context, identity)
    RecoveryStateManager.delete(
        context.service._storage_backend,
        context.service._resolve_action_name(context.action_name),
        identity.file_name,
    )
    raise_pending_exhaustion(context)
    return output_path


def recovery_sender(
    service: Any, provider: Any, entry: BatchJobEntry, agent_config: dict[str, Any] | None
) -> tuple[Any, str]:
    """The client that sends a further batch for *entry*, and the vendor it is registered under.

    *provider* collected the batch. After an edit of ``model_vendor`` it is the old vendor's
    client, and a further batch names the new vendor's model. Raises
    ``RetrySubmissionImpossible`` when the action's server now takes no batch.
    """
    config = agent_config or {}
    vendor = str(config.get("model_vendor") or "").lower()
    if vendor == "openai" and config.get("base_url"):
        # The URL stays out of the text, which is logged: it can hold a password.
        raise RetrySubmissionImpossible(
            "the action now sends to its own base_url, and a batch goes to OpenAI only"
        )
    if not vendor or vendor == entry.provider:
        return provider, entry.provider
    try:
        return service._client_resolver.get_for_config(config), vendor
    except ConfigurationError as exc:
        # Raised further, it would fail the records that the collected batch did answer.
        raise RetrySubmissionImpossible(f"no batch can be sent to '{vendor}': {exc}") from exc


def register_recovery_batch(
    manager: BatchRegistryManager,
    submission: "tuple[str, int] | RepairSubmission",
    parent_file_name: str,
    provider: str,
    recovery_type: RecoveryType,
    attempt: int,
    side_kind: str | None = None,
    *,
    state: RecoveryState,
) -> None:
    """Register a new recovery batch entry, replacing the attempt it supersedes.

    *state* is what the file waits with, stored with the entry: read against the state of
    the round before, the batch would answer only its own records.

    A side batch is filed under its *side_kind*: ``<file>_<kind>_<attempt>``.

    One recovery state per parent means one live recovery batch per parent. Left
    in place, a spent attempt is still COMPLETED, so the next run re-processes it
    and finalizes on stale results — deleting the live attempt's entry, and with
    it whatever that attempt recovered.
    """
    if isinstance(submission, tuple):
        batch_id, record_count = submission
    else:
        batch_id, record_count = submission.batch_id, submission.record_count
    recovery_file_name = f"{parent_file_name}_{side_kind or recovery_type}_{attempt}"
    recovery_entry = BatchJobEntry(
        batch_id=batch_id,
        status=BatchStatus.SUBMITTED,
        timestamp=datetime.now(UTC).isoformat(),
        provider=provider,
        record_count=record_count,
        file_name=recovery_file_name,
        parent_file_name=parent_file_name,
        recovery_type=recovery_type,
        recovery_attempt=attempt,
        side_kind=side_kind,
    )
    # A retried attempt number lands on the key its predecessor holds, and saving
    # over it is the fourth way an entry stops naming a batch.
    replaced = manager.batch_id_at(recovery_file_name)
    manager.save_batch_job(
        recovery_file_name,
        recovery_entry,
        beside=RecoveryStateManager.row(manager.action_name, parent_file_name, state),
    )

    # After the save, never before: a crash in between must leave the successor
    # registered, not leave the parent with no recovery at all.
    if replaced and replaced != batch_id:
        release_local_batch_record(replaced)
    for name, entry in manager.get_all_jobs().items():
        if entry.parent_file_name == parent_file_name and name != recovery_file_name:
            logger.info("Superseding recovery entry %s with %s", name, recovery_file_name)
            manager.remove_batch_job(name)
            if entry.batch_id:
                release_local_batch_record(entry.batch_id)
