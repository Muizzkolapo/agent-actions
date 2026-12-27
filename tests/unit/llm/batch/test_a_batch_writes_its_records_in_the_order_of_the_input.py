"""A batch stores its records in the order of the input, as an online run does.

A provider answers a batch in any order, and a retry took its records from a set. So the order,
and with it what a later action merged or deduplicated first, could change from run to run.
"""

from agent_actions.llm.batch.processing.batch_result_strategy import BatchResultStrategy
from agent_actions.llm.batch.services.retry_ops import _collect_missing_records
from agent_actions.llm.providers.batch_base import BatchResult

IDS = [f"rec-{number}" for number in range(9)]
SENT = {rid: {"source_guid": f"guid-{rid}", "content": {"source": {"id": rid}}} for rid in IDS}


def test_a_retry_batch_asks_in_the_order_of_the_input():
    missing = _collect_missing_records(set(IDS[1:]), SENT)

    assert [record["target_id"] for record in missing] == IDS[1:]


def test_answers_in_another_order_are_stored_in_the_order_of_the_input():
    answers = [
        BatchResult(custom_id=rid, content={"seen": rid}, success=rid != "rec-4")
        for rid in reversed(IDS)
    ]
    # What a parser makes of a line that names no record.
    answers.insert(0, BatchResult(custom_id="line-1", content=None, success=False, error="cut"))

    results = BatchResultStrategy().process(
        answers, context_map=SENT, agent_config={"kind": "llm", "action_name": "look"}
    )

    assert [result.source_guid for result in results][:9] == [f"guid-{rid}" for rid in IDS]
    assert len(results) == 10
