"""Reconciliation of batch request IDs to batch responses."""

import logging
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from agent_actions.llm.batch.core.batch_constants import FilterStatus
from agent_actions.llm.batch.core.batch_context_metadata import BatchContextMetadata

logger = logging.getLogger(__name__)

# What the result parsers fall back to when a response carries no custom_id.
UNATTRIBUTED_CUSTOM_ID = "unknown"


@dataclass
class BatchReconciliationResult:
    """Result of reconciling batch results with expected records."""

    processed_ids: set[str]
    missing_ids: set[str]
    passthrough_records: list[tuple[str, dict[str, Any]]]


class BatchResultReconciler:
    """Reconciles batch results with expected records from context map."""

    def __init__(self, context_map: dict[str, Any]):
        """Initialize reconciler with context map."""
        self.context_map = context_map or {}
        self._processed_ids: set[str] = set()
        self._key_index: dict[str, int] = {str(k): i for i, k in enumerate(self.context_map)}

    def mark_processed(self, custom_id: Any) -> None:
        """Mark a custom_id as processed."""
        if custom_id is not None:
            self._processed_ids.add(str(custom_id))

    def get_expected_ids(self) -> set[str]:
        """Get custom_ids expected in batch results (status='included' only)."""
        return self.collect_expected_custom_ids(self.context_map)

    def get_missing_ids(self) -> set[str]:
        """Get custom_ids that were expected but not processed."""
        expected_ids = self.get_expected_ids()
        missing_ids = expected_ids - self._processed_ids
        return missing_ids

    def get_passthrough_records(self) -> list[tuple[str, dict[str, Any]]]:
        """Get records needing passthrough (skipped or missing, excluding filtered)."""
        passthrough_records = []

        for custom_id, original_row in self.context_map.items():
            if str(custom_id) in self._processed_ids:
                continue

            filter_status = BatchContextMetadata.get_filter_status(original_row)

            if filter_status == FilterStatus.FILTERED:
                continue

            if filter_status in (
                FilterStatus.SKIPPED,
                FilterStatus.INCLUDED,
                FilterStatus.FAILED,
                None,
            ):
                passthrough_records.append((custom_id, original_row))

        return passthrough_records

    def reconcile(self) -> BatchReconciliationResult:
        """Perform full reconciliation of processed, missing, and passthrough records."""
        missing_ids = self.get_missing_ids()

        if missing_ids:
            logger.info(
                "Missing %d records in batch results. Continuing with available data.",
                len(missing_ids),
            )
            logger.debug("Missing custom_ids: %s", sorted(missing_ids))

        passthrough_records = self.get_passthrough_records()

        return BatchReconciliationResult(
            processed_ids=self._processed_ids.copy(),
            missing_ids=missing_ids,
            passthrough_records=passthrough_records,
        )

    def get_record_by_id(self, custom_id: str) -> dict[str, Any]:
        """Get original record data by custom_id, or empty dict if not found."""
        return self.context_map.get(str(custom_id), {})  # type: ignore[no-any-return]

    def get_source_guid(self, custom_id: str) -> str | None:
        """The source_guid of the record sent as *custom_id*, or None where it has none.

        Never the custom_id itself. For a record the map holds that is its target_id,
        minted afresh by a run whose input has none; an id it does not hold, such as a
        parser placeholder, names no record at all. Nothing that selects a record reads
        either, so a disposition under one is a failure ``agac retry`` clears and cannot
        repair.
        """
        return self.get_record_by_id(custom_id).get("source_guid") or None

    def get_record_index(self, custom_id: str) -> int:
        """Get the index of a custom_id in context_map order, or -1 if not found."""
        return self._key_index.get(str(custom_id), -1)

    @staticmethod
    def is_provider_placeholder(custom_id: Any) -> bool:
        """True for an id the result parser mints when it cannot attribute a line.

        ``error_line_N`` stands in for an unparseable line and ``unknown`` for a
        response carrying no id of its own. Neither is a record: they have no
        context-map entry, and nothing downstream can rebuild or regenerate them.
        """
        custom_id_str = str(custom_id or "")
        return custom_id_str.startswith("error_line_") or custom_id_str == UNATTRIBUTED_CUSTOM_ID

    @staticmethod
    def is_answered(batch_result: Any) -> bool:
        """True when a result carries an answer that can become a success row.

        A record can come back under its real custom_id carrying nothing: a
        per-record provider failure, or a 200 whose content is null (a refusal,
        a safety block, an empty choices list). Recovery and result processing
        must decide this the same way, or a record counts as recovered in one
        and failed in the other.
        """
        return (
            getattr(batch_result, "success", False)
            and getattr(batch_result, "content", None) is not None
        )

    @staticmethod
    def find_missing_ids(
        context_map: dict[str, Any],
        batch_results: list[Any],
    ) -> set[str]:
        """Find custom_ids expected but not answered in batch results.

        Presence does not mean answered — see ``is_answered``. A result that
        cannot become a success row stays in the set retry resubmits.
        """
        expected = BatchResultReconciler.collect_expected_custom_ids(context_map)
        answered = [
            batch_result
            for batch_result in batch_results or []
            if BatchResultReconciler.is_answered(batch_result)
        ]
        received = BatchResultReconciler.collect_result_custom_ids(answered)
        return expected - received

    @staticmethod
    def is_retriable(batch_result: Any) -> bool:
        """Whether an unanswered result is worth sending again, as online's retry policy decides.

        Online retries a rate limit, a server or network error and an answer cut off at the
        output limit (``is_retriable_error``) and fails anything else at once. A result whose
        client classified the error online raises for it (``retriable``) is taken at its
        word. Else an answer with no content is retried only when cut off, and a failure by
        its status; one whose line gives no status is retried.
        """
        from agent_actions.llm.providers.error_wrapper import error_for_status, is_truncated
        from agent_actions.processing.recovery.retry import is_retriable_error

        retriable = getattr(batch_result, "retriable", None)
        if isinstance(retriable, bool):
            return retriable
        if getattr(batch_result, "success", False):
            metadata = getattr(batch_result, "metadata", None) or {}
            return is_truncated(metadata.get("finish_reason") or metadata.get("stop_reason"))
        status = getattr(batch_result, "error_status", None)
        if status is None:
            return True
        return is_retriable_error(
            error_for_status(status, getattr(batch_result, "error", "") or "")
        )

    @staticmethod
    def retriable_ids(custom_ids: set[str], batch_results: list[Any]) -> set[str]:
        """*custom_ids* less those whose result failed in a way online would not retry.

        Each is left out to be failed with the provider's error; an id no result answers stays.
        """
        latest = {str(r.custom_id): r for r in batch_results or []}
        return {
            custom_id
            for custom_id in custom_ids
            if custom_id not in latest or BatchResultReconciler.is_retriable(latest[custom_id])
        }

    @staticmethod
    def resendable_ids(custom_ids: set[str], context_map: dict[str, Any]) -> set[str]:
        """*custom_ids* less those whose context-map row has no source_guid.

        Preparation refuses such a row, so a recovery batch would admit nothing for it.
        Left out, it is collected as it stands and refused at enrichment.
        """
        return {
            custom_id
            for custom_id in custom_ids
            if custom_id not in context_map or context_map[custom_id].get("source_guid")
        }

    @staticmethod
    def was_sent(original_row: dict[str, Any]) -> bool:
        """True for a context-map entry preparation handed to the provider.

        An entry with no status is one a map saved without them holds, which was sent.
        """
        return (
            BatchContextMetadata.is_included(original_row)
            or BatchContextMetadata.get_filter_status(original_row) is None
        )

    @staticmethod
    def collect_expected_custom_ids(context_map: dict[str, Any]) -> set:
        """Collect custom_ids of records submitted to batch API (status='included' only)."""
        return {
            str(custom_id)
            for custom_id, original_row in (context_map or {}).items()
            if BatchResultReconciler.was_sent(original_row)
        }

    @staticmethod
    def collect_result_custom_ids(batch_results: list[Any]) -> set:
        """Collect custom_ids from batch results, ignoring parser-minted placeholders."""
        result_ids: set = set()
        for batch_result in batch_results or []:
            custom_id = getattr(batch_result, "custom_id", None)
            if not custom_id:
                continue
            custom_id_str = str(custom_id)
            if BatchResultReconciler.is_provider_placeholder(custom_id_str):
                continue
            result_ids.add(custom_id_str)
        return result_ids

    @staticmethod
    def one_result_each(
        batch_results: list[Any], sent_ids: Collection[str], batch_id: str
    ) -> list[Any]:
        """The result of each request, less the lines that answer no request or one answered
        already.

        A provider can repeat a line, name an id nobody sent, or cut a line. Each stored as a
        row of its own would give one record two answers, or an answer no record.
        """
        kept: dict[str, Any] = {}
        strays, repeated = 0, 0
        for result in batch_results:
            custom_id = str(result.custom_id)
            if custom_id not in sent_ids:
                strays += not BatchResultReconciler.is_provider_placeholder(custom_id)
                continue
            if custom_id in kept:
                repeated += 1
                if BatchResultReconciler.is_answered(kept[custom_id]) or not (
                    BatchResultReconciler.is_answered(result)
                ):
                    continue
            kept[custom_id] = result
        if strays:
            logger.warning(
                "Batch %s: %d line(s) of the results answer no request of the batch, and are "
                "left out",
                batch_id,
                strays,
            )
        if repeated:
            logger.warning(
                "Batch %s: %d line(s) of the results repeat a request; its first answer is kept",
                batch_id,
                repeated,
            )
        return list(kept.values())

    @staticmethod
    def report_unparseable_lines(batch_results: list[Any]) -> None:
        """Warn about synthetic placeholders standing in for unreadable result lines.

        Reported from the raw result set: callers that narrow the results first
        would otherwise filter the anomaly out before anyone saw it.
        """
        placeholders = [
            str(getattr(batch_result, "custom_id", ""))
            for batch_result in batch_results or []
            if BatchResultReconciler.is_provider_placeholder(
                getattr(batch_result, "custom_id", "")
            )
        ]
        if placeholders:
            logger.warning(
                "Provider returned %d unreadable line(s), filtered from reconciliation: %s",
                len(placeholders),
                placeholders,
            )

    @staticmethod
    def log_batch_reconciliation(
        *, batch_id: str, expected_count: int, answered_count: int, file_name: str | None = None
    ) -> None:
        """Log batch reconciliation status (expected vs answered counts).

        Counts answers, not returned rows: a record the provider returned without
        an answer is about to be retried, so reporting it as received would tell
        the operator nothing is wrong on the line above the retry.
        """
        if expected_count == 0:
            return

        label = file_name or batch_id
        if expected_count == answered_count:
            logger.info(
                "Batch reconciliation for %s: expected %d result(s), answered %d",
                label,
                expected_count,
                answered_count,
            )
        else:
            logger.warning(
                "Batch reconciliation for %s: expected %d result(s), answered %d",
                label,
                expected_count,
                answered_count,
            )
