"""Batch repair rounds for `expect:`, as a deferred graduated pool.

Online, `ExpectationService.execute` loops around one call. Batch cannot: a
round is a whole batch submission, so the loop is the graduated pool — evaluate
the set, resubmit only what failed, never re-evaluate what passed — and each
round defers, so a long-running provider batch
does not hold the process open.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agent_actions.llm.batch.core.batch_context_metadata import BatchContextMetadata
from agent_actions.llm.batch.processing.preparator import RepairFeedback
from agent_actions.processing.types import ExpectationsMetadata, RecoveryMetadata

if TYPE_CHECKING:
    from agent_actions.llm.batch.infrastructure.recovery_state import RecoveryState
    from agent_actions.llm.providers.batch_base import BaseBatchClient, BatchResult
    from agent_actions.processing.evaluation.strategies import ExpectationStrategy
    from agent_actions.storage.backend import StorageBackend

logger = logging.getLogger(__name__)


def _load_source_data(storage_backend: StorageBackend | None) -> list[Any] | None:
    """The run's source records, read back for a repair round's prompt rebuild.

    Initial preparation is handed ``source_data`` so the ``source.*`` observe
    namespace resolves. A repair round needs the same data and is not on that
    call path, so it reads back what was persisted at ingest.

    None when no backend is configured or no source files exist, which leaves
    the caller on its own fallback.
    """
    if storage_backend is None:
        return None

    try:
        source_files = storage_backend.list_source_files()
        if not source_files:
            return None

        all_source_data: list[Any] = []
        for path in source_files:
            try:
                all_source_data.extend(storage_backend.read_source(path))
            except FileNotFoundError:
                logger.warning("Source file not found while loading repair data: %s", path)
                continue

        return all_source_data or None
    except Exception:
        logger.warning("Could not load source data for repair", exc_info=True)
        return None


@dataclass(frozen=True)
class RepairSubmission:
    """What a repair round actually put in flight.

    `sent_ids` is what preparation admitted, not what the caller asked for: a
    record with no context_map row or no source_guid is skipped, and one a guard
    turns away is never sent. Recording either as submitted makes the next round
    reconstruct it as a provider drop over real content.
    """

    batch_id: str
    record_count: int
    sent_ids: list[str]


def build_repair_strategy(
    agent_config: dict[str, Any] | None,
    judge_budget_remaining: int | None = None,
    judge_verdicts: dict[str, Any] | None = None,
    context_map: dict[str, Any] | None = None,
) -> ExpectationStrategy | None:
    """The action's repair strategy, or None when it does not repair.

    Each deferred round rebuilds this, so the judge budget left from the
    previous round is handed back in — otherwise the budget would bound a round
    instead of the run, and `max_iterations` rounds could spend that many times
    the configured cap. The verdicts the judge batches returned are handed back
    the same way. *context_map* gives each record the judge context its
    preparation kept, which a rule's ``context:`` refs resolve against.
    """
    from agent_actions.expectations.service import create_expectation_service_from_config
    from agent_actions.processing.evaluation.strategies import ExpectationStrategy

    config = agent_config or {}
    service = create_expectation_service_from_config(
        config.get("expect"),
        action_name=config.get("action_name") or config.get("name", "unknown"),
        agent_config=config,
        judge_budget_remaining=judge_budget_remaining,
        judge_verdicts=judge_verdicts,
    )
    if service is None or service.repair == "none":
        return None
    return ExpectationStrategy(service, BatchContextMetadata.judge_contexts(context_map))


def stamp_exhausted(
    results: list[BatchResult],
    strategy: ExpectationStrategy,
    attempts: int,
) -> None:
    """Record which expectations were still failing when the iterations ran out."""
    for result in results:
        verdict = strategy.verdict_for(result.custom_id)
        meta = result.recovery_metadata
        if not isinstance(meta, RecoveryMetadata):
            meta = RecoveryMetadata()
        if verdict is not None:
            failed = [outcome.id for outcome in verdict.failed]
        else:
            # The map is rebuilt each round, so a record this one never
            # evaluated — one the provider did not return — has no fresh
            # verdict. It still failed whatever it failed when it was sent.
            previous = meta.expectations
            failed = list(previous.failed) if previous else []
        meta.expectations = ExpectationsMetadata(attempts=attempts, failed=failed)
        result.recovery_metadata = meta


def _can_carry_a_verdict(content: Any) -> bool:
    """Whether a verdict can actually be written onto this response.

    A record is a mapping, and an expansion is a list of them. Anything else —
    a bare string the model returned instead of JSON, a list of scalars — has
    nowhere to hold one.
    """
    if isinstance(content, dict):
        return True
    if isinstance(content, list):
        return bool(content) and all(isinstance(record, dict) for record in content)
    return False


def apply_exhaustion_policy(
    exhausted: list[BatchResult],
    strategy: ExpectationStrategy,
    action_name: str,
) -> Exception | None:
    """`return_last` keeps the annotated record; `fail` and `raise` tombstone it.

    Returns the error `raise` wants thrown rather than throwing it, because the
    caller has not written the output file yet: raising here would halt the run
    by discarding every record the round had already graduated, each of which
    cost a generation. The caller raises it once the file is on disk.
    """
    policy = strategy.on_exhausted
    if not exhausted:
        return None

    # Online routes an exhausted response with nowhere to put a verdict to the
    # tombstone channel, whatever the policy. Shipping it as a success would
    # hand a downstream `guard: X.expect.overall_pass` a record with no verdict
    # rather than one that failed.
    for result in exhausted:
        if result.content is not None and not _can_carry_a_verdict(result.content):
            result.success = False
            result.content = None
            result.exhausted = True

    if policy == "return_last":
        return None

    # `fail` and `raise` both end the record as exhausted. Under `raise` the records are
    # still stored before the halt is thrown, and shipping them as successes would hand the
    # record that broke its rule to the actions below once the halt is resumed.
    for result in exhausted:
        # A record that never produced content failed at the provider, not at
        # its expectations. Overwriting that error replaces a true cause with a
        # false one, and the message would read "failed: none" because there was
        # no verdict to report.
        if result.content is None and result.error:
            result.success = False
            continue
        meta = result.recovery_metadata
        expectations = meta.expectations if meta else None
        failed = ", ".join(expectations.failed) if expectations and expectations.failed else "none"
        attempts = expectations.attempts if expectations else strategy.max_attempts
        result.success = False
        result.exhausted = True
        result.error = f"Expectations exhausted after {attempts} iteration(s) (failed: {failed})"

    if policy == "raise":
        from agent_actions.expectations.service import ExpectationsExhaustedError

        first = exhausted[0].recovery_metadata
        expectations = first.expectations if first else None
        return ExpectationsExhaustedError(
            action_name,
            expectations.failed if expectations else [],
            expectations.attempts if expectations else strategy.max_attempts,
        )
    return None


def submit_repair_batch(
    *,
    action_indices: dict[str, int],
    dependency_configs: dict[str, dict],
    storage_backend: StorageBackend | None,
    provider: BaseBatchClient,
    failed_results: list[BatchResult],
    strategy: ExpectationStrategy,
    context_map: dict[str, Any],
    output_directory: str,
    file_name: str,
    agent_config: dict[str, Any] | None,
    attempt: int,
    workflow_metadata: dict[str, Any] | None = None,
) -> RepairSubmission | None:
    """Submit a repair batch for records whose expectations failed, without blocking.

    Returns the submission, or None when there is nothing to send or preparation admitted no task.
    """
    from agent_actions.llm.batch.services.shared import (
        recovery_preparator,
        submit_recovery_batch,
    )

    repair_records: list[dict[str, Any]] = []
    feedback_by_id: dict[str, RepairFeedback] = {}
    for failed in failed_results:
        custom_id = failed.custom_id
        if custom_id not in context_map:
            logger.warning("Cannot repair %s: not found in context_map", custom_id)
            continue
        if not context_map[custom_id].get("source_guid"):
            # Preparation would refuse it; left out, enrichment refuses what it answered.
            logger.warning("Cannot repair %s: it has no source_guid", custom_id)
            continue
        record = context_map[custom_id].copy()
        record.setdefault("target_id", custom_id)
        feedback_by_id[str(custom_id)] = strategy.build_feedback(failed)
        repair_records.append(record)

    if not repair_records:
        logger.debug("No records to repair")
        return None

    batch_name = f"{file_name}_repair_{attempt}"
    preparator = recovery_preparator(
        storage_backend, agent_config, action_indices, dependency_configs
    )
    prepared = preparator.prepare_tasks(
        agent_config=agent_config or {},
        data=repair_records,
        provider=provider,
        output_directory=output_directory,
        batch_name=batch_name,
        source_data=_load_source_data(storage_backend),
        attempt=attempt,
        feedback_by_id=feedback_by_id,
        workflow_metadata=workflow_metadata,
    )

    if not prepared.tasks:
        logger.warning("No tasks prepared for repair batch (file_name=%s)", file_name)
        return None

    batch_id, _status = submit_recovery_batch(
        provider,
        agent_config,
        tasks=prepared.tasks,
        batch_name=batch_name,
        output_directory=output_directory,
    )
    logger.info(
        "Async repair batch submitted: %s with %d records (iteration %d)",
        batch_id,
        len(prepared.tasks),
        attempt,
    )
    return RepairSubmission(
        batch_id=batch_id,
        record_count=len(prepared.tasks),
        sent_ids=[
            str(r["target_id"])
            for r in repair_records
            if BatchContextMetadata.is_included(prepared.context_map.get(str(r["target_id"]), {}))
        ],
    )


def pool_records(
    pooled: list[dict[str, Any]],
    added: list[BatchResult],
    *,
    in_flight: list[str] | None = None,
) -> list[dict[str, Any]]:
    """The graduated pool with *added* folded in, keyed by record, latest winning.

    The pool is what finalisation ships, and both the submitting and the
    resuming pass add to it. The original batch also stays COMPLETED at the
    provider, so every resume re-processes it and re-graduates the same records
    — appending would ship each one again for one source, and a later round's
    repaired content has to replace the attempt it superseded.
    """
    from agent_actions.llm.batch.services.retry_serialization import serialize_results
    from agent_actions.llm.providers.batch_base import UNIDENTIFIED_RECORD

    # A record that went back to the model is not finished, so it leaves the
    # pool: it returns through the next round and would otherwise be merged
    # with its own stale copy, shipping the record twice under one id.
    sent_back = set(in_flight or ())

    by_id: dict[str, dict[str, Any]] = {}
    unkeyed: list[dict[str, Any]] = []
    for record in [*pooled, *serialize_results(added)]:
        key = record.get("custom_id")
        identified = bool(key) and key != UNIDENTIFIED_RECORD
        # Eviction needs an identity for the same reason deduplication does. The
        # sentinel is not one, so matching on it would evict every record that
        # lost its correlation because one of them went back to the model — a
        # silent loss, which is the failure the identity rule below avoids.
        if identified and key in sent_back:
            continue
        # Identity is the record id — and the sentinel a provider stamps on a
        # result carrying none is not one. Folding those together would drop
        # records rather than duplicate them, the worse of the two failures.
        #
        # The sentinel shares a namespace with user data (a target_id could
        # literally be it), so a record named that is treated as unidentified
        # and appears once per processing pass instead of deduplicating. That
        # is the wrong answer for a case nothing here can distinguish, and it
        # errs towards a visible duplicate rather than a silent loss.
        if identified:
            by_id[str(key)] = record
        else:
            unkeyed.append(record)
    if unkeyed:
        # Correlation is already broken upstream if this happens — the record
        # cannot be matched to its input either. Say so rather than let it look
        # like an ordinary duplicate in the output.
        logger.warning(
            "%d pooled record(s) carry no usable correlation id and cannot be "
            "deduplicated; they will appear once per processing pass",
            len(unkeyed),
        )
    return [*by_id.values(), *unkeyed]


def carry_forward(
    prior: RecoveryState | None,
    *,
    repair_attempt: int,
    repair_max_attempts: int,
    graduated: list[BatchResult],
    submitted_ids: list[str] | None = None,
    judge_budget_remaining: int | None = None,
) -> RecoveryState:
    """The state a repair round persists, keeping what retry put there.

    Finalisation rebuilds `exhausted_recovery` from `missing_ids` and
    `record_failure_counts`, so a repair round that replaced the state with a
    fresh one would drop every record's retry-exhaustion metadata purely because
    a repair happened to fire.
    """
    from agent_actions.llm.batch.core.batch_constants import RecoveryPhase
    from agent_actions.llm.batch.infrastructure.recovery_state import RecoveryState

    state = RecoveryState(
        phase=RecoveryPhase.REPAIR,
        repair_attempt=repair_attempt,
        repair_max_attempts=repair_max_attempts,
        repair_submitted_ids=list(submitted_ids or []),
        repair_judge_budget_remaining=judge_budget_remaining,
        graduated_results=pool_records(
            prior.graduated_results if prior else [], graduated, in_flight=submitted_ids
        ),
        evaluation_strategy_name="expectations",
    )
    if prior is None:
        return state

    state.missing_ids = list(prior.missing_ids)
    state.record_failure_counts = dict(prior.record_failure_counts)
    state.retry_attempt = prior.retry_attempt
    state.retry_max_attempts = prior.retry_max_attempts
    state.on_exhausted = prior.on_exhausted
    state.accumulated_results = list(prior.accumulated_results)
    state.failure_type_counts = dict(prior.failure_type_counts)
    state.side_attempts = dict(prior.side_attempts)
    state.side_results = {kind: dict(results) for kind, results in prior.side_results.items()}
    return state


def dropped_from(submitted_ids: list[str], returned: list[BatchResult]) -> set[str]:
    """The ids sent in a repair round that the provider never returned."""
    from agent_actions.llm.batch.processing.reconciler import BatchResultReconciler

    return set(submitted_ids) - BatchResultReconciler.collect_result_custom_ids(returned)
