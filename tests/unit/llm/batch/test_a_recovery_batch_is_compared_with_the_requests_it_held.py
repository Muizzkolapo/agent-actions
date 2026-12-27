"""A repair or retry batch sends some of a file's records, and is complete with those."""

import logging
from unittest.mock import MagicMock

import pytest

from agent_actions.llm.batch.services.shared import retrieve_and_reconcile
from agent_actions.llm.providers.batch_base import BatchResult


@pytest.mark.parametrize(("sent", "level"), [(1, logging.INFO), (2, logging.WARNING)])
def test_only_an_answer_that_was_asked_for_is_missing(sent, level, caplog):
    provider = MagicMock()
    provider.retrieve_results.return_value = [
        BatchResult(custom_id="a", content={"n": 1}, success=True)
    ]
    with caplog.at_level(logging.INFO):
        retrieve_and_reconcile(
            provider, "b1", None, context_map={"a": {}, "b": {}, "c": {}}, record_count=sent
        )

    said = next(r for r in caplog.records if "reconciliation" in r.message)
    assert (said.levelno, f"expected {sent} result(s), answered 1" in said.message) == (
        level,
        True,
    )
