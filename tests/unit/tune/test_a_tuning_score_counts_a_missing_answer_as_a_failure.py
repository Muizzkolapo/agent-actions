"""The tuning score: error rules and gold labels; a record with no answer fails everything.

A prompt that makes some calls fail must never score higher by losing those records,
and a warn or info rule never decides a record, so it does not count.
"""

import pytest

from agent_actions.tune.scoring import NO_ANSWER_RULE, score_records

ACTION = "classify"


def _row(guid, key, label, outcomes):
    return {
        "source_guid": guid,
        "content": {
            "source": {"id": key},
            ACTION: {"label": label, "expect": {"outcomes": outcomes}},
        },
    }


def _outcome(rule, passed, severity="error", skipped=False):
    return {"id": rule, "passed": passed, "severity": severity, "skipped": skipped, "detail": "x"}


ROWS = [
    _row("g1", "R-1", "good", [_outcome("known_label", True), _outcome("style", False, "warn")]),
    _row(
        "g2", "R-2", "bad", [_outcome("known_label", False), _outcome("skip", False, skipped=True)]
    ),
]


def test_only_error_rules_that_ran_count():
    score = score_records(ROWS, ACTION, ["g1", "g2"], rule_count=1)

    assert score.rule_rate == 0.5
    assert [r.failed for r in score.records] == [(), (("known_label", "x"),)]


def test_a_record_with_no_answer_fails_every_rule():
    score = score_records(ROWS, ACTION, ["g1", "g2", "g3"], rule_count=2)

    missing = score.records[2]
    assert missing.answer is None
    assert missing.failed[0][0] == NO_ANSWER_RULE
    assert (missing.rules_passed, missing.rules_total) == (0, 2)
    assert score.rule_rate == pytest.approx(1 / 4)


def test_an_empty_run_scores_zero():
    assert score_records([], ACTION, ["g1", "g2"], rule_count=1).value == 0.0


def test_gold_labels_are_matched_by_the_source_key_and_averaged_with_the_rules():
    gold = {"R-1": {"label": "good"}, "R-2": {"label": "good"}}
    score = score_records(ROWS, ACTION, ["g1", "g2"], rule_count=1, gold=gold)

    assert score.gold_rate == 0.5
    assert score.records[1].gold_misses == {"label": ("bad", "good")}
    assert score.value == pytest.approx((0.5 + 0.5) / 2)


def test_a_missing_record_misses_the_gold_fields_keyed_by_its_id():
    score = score_records(ROWS, ACTION, ["g3"], rule_count=1, gold={"g3": {"label": "good"}})

    assert score.records[0].gold_misses == {"label": (None, "good")}
    assert score.gold_rate == 0.0


def _scored(rules_passed, gold_missed, records=5):
    rows = [
        _row(
            f"g{i}",
            f"R-{i}",
            "bad" if i < gold_missed else "good",
            [_outcome("known_label", i < rules_passed)],
        )
        for i in range(records)
    ]
    gold = {f"R-{i}": {"label": "good"} for i in range(records)}
    return score_records(rows, ACTION, [f"g{i}" for i in range(records)], 1, gold=gold)


def test_two_equal_scores_from_different_rates_compare_equal():
    # (1/5 + 5/5) / 2 and (2/5 + 4/5) / 2 differ in the last bit as floats.
    current, tuned = _scored(rules_passed=1, gold_missed=0), _scored(rules_passed=2, gold_missed=1)

    assert current.value == tuned.value == 0.6
    assert not tuned.value > current.value
