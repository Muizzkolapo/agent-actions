"""A result line answers one request of its batch: a repeated line gives no second answer, and
a line for a request that the batch does not hold gives no record at all."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

from agent_actions.llm.batch.processing.reconciler import BatchResultReconciler
from agent_actions.llm.batch.services.shared import retrieve_and_reconcile
from agent_actions.llm.providers.batch_base import BatchResult

SENT = {name: {"source_guid": f"g-{name}"} for name in ("r1", "r2", "r3")}


def _answer(custom_id: str, text: str) -> BatchResult:
    return BatchResult(custom_id=custom_id, content={"a": text}, success=True)


def _failure(custom_id: str) -> BatchResult:
    return BatchResult(custom_id=custom_id, content=None, success=False, error="HTTP 500")


@pytest.mark.parametrize(
    ("lines", "kept"),
    [
        ([_answer("r1", "one"), _answer("r1", "two")], ["one"]),
        ([_failure("r1"), _answer("r1", "two")], ["two"]),
        ([_answer("r1", "one"), _failure("r1")], ["one"]),
        ([_answer("nobody", "x"), _answer("r1", "one")], ["one"]),
    ],
)
def test_each_request_keeps_its_first_answer(lines, kept):
    provider = MagicMock()
    provider.retrieve_results.return_value = lines

    results = retrieve_and_reconcile(provider, "b", None, context_map=SENT)

    assert [r.content["a"] for r in results] == kept


def test_a_recovery_round_answers_only_the_records_it_was_sent_for():
    provider = MagicMock()
    provider.retrieve_results.return_value = [_answer("r1", "old"), _answer("r2", "new")]

    results = retrieve_and_reconcile(provider, "b", None, context_map=SENT, sent_ids=["r2"])

    assert [r.custom_id for r in results] == ["r2"]


def test_the_lines_left_out_are_counted_in_a_warning(caplog):
    lines = [_answer("r1", "one"), _answer("r1", "two"), _answer("nobody", "x")]

    with caplog.at_level(logging.WARNING):
        BatchResultReconciler.one_result_each(lines, SENT, "batch-7")

    said = " ".join(caplog.messages)
    assert "batch-7: 1 line(s) of the results answer no request" in said
    assert "1 line(s) of the results repeat a request" in said
