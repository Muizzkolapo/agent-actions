"""The failure limit counts the records the action answered, and breaches only above the share."""

import pytest

from agent_actions.config.schema import FailureLimitConfig
from agent_actions.workflow.failure_limit import CHECKED_COUNTS, breach


def _counts(**held: int) -> dict[str, int]:
    names = (*CHECKED_COUNTS, "guard_skipped", "unprocessed", "filtered", "skipped", "deferred")
    return {name: held.get(name, 0) for name in names}


def _limit(**setting) -> FailureLimitConfig:
    return FailureLimitConfig.model_validate({"min_records": 1, **setting})


def test_a_share_above_the_limit_is_a_breach_naming_the_counts():
    found = breach("extract", _counts(success=7, failed=2, exhausted=1), _limit(max_share=0.2))

    assert found is not None
    assert (found.action, found.bad, found.checked) == ("extract", 3, 10)
    assert found.message() == (
        "Run stopped by the failure limit of 'extract': 3 of its 10 checked records are "
        "failed or exhausted (30.0%), above max_share 0.2 (20.0%)."
    )


def test_a_share_equal_to_the_limit_is_within_it():
    assert breach("extract", _counts(success=8, failed=2), _limit(max_share=0.2)) is None


def test_records_the_action_did_not_answer_are_not_checked():
    counts = _counts(
        success=8, failed=2, guard_skipped=50, unprocessed=50, filtered=50, skipped=5, deferred=5
    )

    # 2 of 10 checked, not 2 of 170.
    assert breach("extract", counts, _limit(max_share=0.1)) is not None
    assert breach("extract", counts, _limit(max_share=0.2)) is None


def test_the_limit_applies_from_min_records_checked_records():
    counts = _counts(success=1, failed=4, unprocessed=100)

    assert breach("extract", counts, _limit(max_share=0.2, min_records=6)) is None
    assert breach("extract", counts, _limit(max_share=0.2, min_records=5)) is not None


@pytest.mark.parametrize(
    ("count", "bad"),
    [
        (["failed", "exhausted"], 0),
        (["failed_checks"], 4),
        (["failed", "failed_checks", "failed_checks"], 4),
        (["passthrough"], 3),
    ],
)
def test_count_names_the_dispositions_that_are_bad(count, bad):
    counts = _counts(success=3, failed_checks=4, passthrough=3)
    found = breach("extract", counts, _limit(max_share=0.0, count=count))

    if bad:
        assert found is not None
        assert (found.bad, found.checked) == (bad, 10)
    else:
        assert found is None


def test_a_max_share_of_one_never_stops_the_run():
    assert breach("extract", _counts(failed=10), _limit(max_share=1.0)) is None
