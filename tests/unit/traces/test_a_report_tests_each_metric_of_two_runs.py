"""``--stats`` turns the pairs of two runs into a tested, corrected and ranked metric table."""

import json

from agent_actions.traces.diff import compare
from agent_actions.traces.report import (
    BOOLEAN,
    LABEL,
    MIN_PAIRS,
    NUMBER,
    SCHEMA_VERSION,
    TEXT,
    build_report,
)


def _trace(n, answer, response=None):
    text = response if response is not None else json.dumps(answer)
    return {"record_id": f"r{n}", "source_guid": f"g{n}", "attempt": 0, "response_text": text}


def _runs(count=30):
    a, b = [], []
    for n in range(count):
        common = {"label": "bug" if n % 3 else "question", "tags": ["x"]}
        a.append(_trace(n, {**common, "score": n % 5, "urgent": False, "why": "w" * 50}))
        b.append(
            _trace(n, {**common, "score": n % 5 + 1, "urgent": n < 10, "why": "w" * (60 + n)})
        )
    return a, b


def _report(a, b):
    return build_report("triage", ("run_a", "baseline"), ("run_b", None), compare(a, b))


def _metric(report, name):
    return next(metric for metric in report.metrics if metric.name == name)


def test_each_field_gets_the_metric_of_its_kind():
    report = _report(*_runs())

    kinds = {metric.name: metric.kind for metric in report.metrics}
    assert kinds["field.urgent"] == BOOLEAN
    assert kinds["field.score"] == NUMBER
    assert kinds["field.label"] == LABEL
    assert kinds["field.why"] == TEXT
    assert report.skipped == [
        {"name": "field.tags", "reason": "holds lists or objects, which have no automatic metric"}
    ]


def test_a_real_change_is_flagged_and_an_unchanged_field_is_not():
    report = _report(*_runs())

    score = _metric(report, "field.score")
    assert (score.effect, score.interval, score.significant) == (1.0, (1.0, 1.0), True)
    urgent = _metric(report, "field.urgent")
    assert urgent.effect == 10 / 30 and urgent.significant
    label = _metric(report, "field.label")
    assert (label.effect, label.p, label.significant) == (0.0, 1.0, False)


def test_the_metrics_are_ranked_by_their_corrected_p_value():
    report = _report(*_runs())

    corrected = [metric.p_corrected for metric in report.metrics]
    assert corrected == sorted(corrected)
    assert all(metric.p_corrected >= metric.p for metric in report.metrics)


def test_the_same_runs_give_the_same_report():
    a, b = _runs()

    assert _report(a, b).as_dict() == _report(a, b).as_dict()


def test_too_few_pairs_show_the_effects_without_a_test():
    report = _report(*_runs(MIN_PAIRS - 1))

    assert report.note.startswith(f"{MIN_PAIRS - 1} pairs: too few for a test")
    assert all(metric.p is None and metric.interval is None for metric in report.metrics)
    assert _metric(report, "field.score").effect == 1.0


def test_the_whole_answer_is_measured_and_a_plain_text_action_gets_no_parse_error_rate():
    plain = [_trace(n, None, response=f"answer {n}") for n in range(25)]
    longer = [_trace(n, None, response=f"answer {n}!!") for n in range(25)]

    report = _report(plain, longer)

    names = [metric.name for metric in report.metrics]
    assert "answer.parse_error" not in names
    assert _metric(report, "answer.length").effect == 2.0
    assert _metric(report, "answer.empty").effect == 0.0


def test_a_report_is_versioned_json():
    document = _report(*_runs()).as_dict()

    assert document["schema_version"] == SCHEMA_VERSION
    assert document["a"] == {"name": "run_a", "label": "baseline"}
    assert json.loads(json.dumps(document)) == document
