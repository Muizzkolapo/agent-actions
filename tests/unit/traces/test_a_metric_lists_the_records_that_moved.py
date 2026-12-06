"""Each row of the ``--stats`` table opens on the records whose value moved between runs."""

import json

import pytest

from agent_actions.traces import user_metrics
from agent_actions.traces.diff import compare
from agent_actions.traces.report import (
    CompareSettings,
    UnknownMetricError,
    build_report,
    changed_records,
)


@pytest.fixture(autouse=True)
def _empty_registry(monkeypatch):
    monkeypatch.setattr(user_metrics, "_REGISTRY", {})


def _trace(n, answer):
    return {
        "record_id": f"r{n}",
        "source_guid": f"g{n}",
        "attempt": 0,
        "response_text": json.dumps(answer),
    }


def _verdict(accurate):
    outcome = {"id": "accurate", "type": "llm_judge", "severity": "error", "passed": accurate}
    return {"overall_pass": accurate, "outcomes": [outcome]}


def _answer(n, bump):
    return {
        "score": n % 5 + (bump if n % 3 == 0 else 0),
        "urgent": n % 4 == 0 if not bump else n % 2 == 0,
        "severity": ["low", "high"][(n + bump) % 2] if n < 12 else "low",
        "summary": f"case {n}" + (" again" if bump and n % 7 == 0 else ""),
        "expect": _verdict(n % 6 != 0 or not bump),
    }


def _pairs(count=40):
    a = [_trace(n, _answer(n, 0)) for n in range(count)]
    b = [_trace(n, _answer(n, 1)) for n in range(count)]
    a[5]["response_text"] = "not json"
    return compare(a, b)


def test_each_row_counts_the_same_pairs_and_changes_as_its_records():
    pairs = _pairs()
    report = build_report("t", ("a", None), ("b", None), pairs)

    assert len(report.metrics) >= 7
    for metric in report.metrics:
        records = changed_records(pairs, metric.name)
        assert (records.kind, records.pairs) == (metric.kind, metric.pairs), metric.name
        assert records.changed == round(metric.changed * metric.pairs), metric.name
        assert len(records.records) == records.changed


def test_a_number_lists_the_largest_change_first_with_each_side():
    a = [_trace(n, {"score": 10}) for n in range(5)]
    b = [_trace(n, {"score": 10 + [0, 3, -7, 1, 0][n]}) for n in range(5)]

    records = changed_records(compare(a, b), "field.score")

    assert [(r.source, r.a, r.b) for r in records.records] == [
        ("g2", 10, 3),
        ("g1", 10, 13),
        ("g3", 10, 11),
    ]
    assert (records.pairs, records.changed) == (5, 3)


def test_a_label_of_numbers_compares_as_text_and_the_list_has_a_limit():
    a = [_trace(n, {"tier": 1}) for n in range(30)]
    b = [_trace(n, {"tier": 1 if n < 5 else 2}) for n in range(30)]
    settings = CompareSettings(kinds={"tier": "label"})

    records = changed_records(compare(a, b), "field.tier", settings, limit=10)

    assert (records.kind, records.changed, len(records.records)) == ("label", 25, 10)
    assert records.as_dict()["records"][0] == {"source": "g5", "a": 1, "b": 2}


def test_a_user_metric_lists_what_its_function_scored():
    @user_metrics.compare_metric(kind="number", description="Words in the summary")
    def words(record):
        return len(record["answer"]["summary"].split())

    pairs = _pairs()
    settings = CompareSettings(user_metrics=user_metrics.registered())

    records = changed_records(pairs, "metric.words", settings)

    assert records.changed > 0
    assert all(r.b - r.a == 1 for r in records.records)


@pytest.mark.parametrize(
    ("name", "settings"),
    [
        ("field.nothing", CompareSettings()),
        ("rule.nothing", CompareSettings()),
        ("metric.words", CompareSettings()),
        ("field.score", CompareSettings(exclude=frozenset({"field.score"}))),
    ],
)
def test_a_metric_the_report_does_not_have_is_refused(name, settings):
    with pytest.raises(UnknownMetricError):
        changed_records(_pairs(), name, settings)
