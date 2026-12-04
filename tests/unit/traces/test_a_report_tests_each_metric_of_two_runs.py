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


def test_the_whole_answer_is_measured_for_a_text_action():
    plain = [_trace(n, f"answer {n}") for n in range(25)]
    longer = [_trace(n, f"answer {n}!!") for n in range(25)]

    report = _report(plain, longer)

    assert _metric(report, "answer.length").effect == 2.0
    assert _metric(report, "answer.empty").effect == 0.0
    assert _metric(report, "answer.parse_error").effect == 0.0


def test_an_answer_the_provider_could_not_parse_is_a_parse_error_not_a_field():
    a, b = _runs(25)
    for trace in b[:10]:
        unread = [{"raw_response": "Sure! Here is", "_parse_error": "Failed to parse JSON"}]
        trace["response_text"] = json.dumps(unread)

    report = _report(a, b)

    parse_error = _metric(report, "answer.parse_error")
    assert (parse_error.b, parse_error.significant) == (10 / 25, True)
    names = {metric.name for metric in report.metrics} | {s["name"] for s in report.skipped}
    assert not names & {"field.raw_response", "field._parse_error"}


def test_a_label_has_a_test_and_no_interval():
    label = _metric(_report(*_runs()), "field.label")

    assert (label.interval, label.p) == (None, 1.0)


def test_a_value_that_is_not_finite_is_left_out_of_its_pair():
    a, b = _runs(25)
    b[0]["response_text"] = b[0]["response_text"].replace('"score": 1', '"score": NaN')

    report = _report(a, b)

    score = _metric(report, "field.score")
    assert (score.pairs, score.effect, score.significant) == (24, 1.0, True)
    assert json.loads(json.dumps(report.as_dict())) == report.as_dict()


def test_answers_of_several_objects_say_their_fields_are_not_measured():
    a, b = _runs(25)
    b[3]["response_text"] = json.dumps([{"score": 1}, {"score": 2}])

    skipped = _report(a, b).skipped

    assert {
        "name": "fields of answers with several objects",
        "reason": "1 answers are lists of several objects, whose fields have no automatic metric",
    } in skipped


def test_a_report_is_versioned_json():
    document = _report(*_runs()).as_dict()

    assert document["schema_version"] == SCHEMA_VERSION
    assert document["a"] == {"name": "run_a", "label": "baseline"}
    assert json.loads(json.dumps(document)) == document


def test_a_provider_answer_with_no_text_is_empty_not_a_parse_error():
    a, b = _runs(25)
    for trace in b[:10]:
        nothing = [{"raw_response": "", "_parse_error": "Empty response from API (stop)"}]
        trace["response_text"] = json.dumps(nothing)

    report = _report(a, b)

    assert _metric(report, "answer.empty").b == 10 / 25
    assert _metric(report, "answer.parse_error").b == 0.0


def test_a_number_field_too_large_to_compare_is_skipped():
    a, b = _runs(25)
    for n, (left, right) in enumerate(zip(a, b, strict=True)):
        left["response_text"] = json.dumps({"x": 1e308, "huge": 10**400 if n == 0 else n})
        right["response_text"] = json.dumps({"x": -1e308, "huge": n})

    report = _report(a, b)

    assert {"name": "field.x", "reason": "its values are too large to compare"} in report.skipped
    assert _metric(report, "field.huge").pairs == 24
    assert json.loads(json.dumps(report.as_dict())) == report.as_dict()


def test_a_field_on_too_few_pairs_says_why_it_has_no_test():
    a, b = _runs(30)
    for left, right in zip(a[:15], b[:15], strict=True):
        for trace in (left, right):
            trace["response_text"] = json.dumps({**json.loads(trace["response_text"]), "new": 1})

    new = _metric(_report(a, b), "field.new")

    assert (new.p, new.note) == (None, "15 pairs hold a value on both sides; a test needs 20")
