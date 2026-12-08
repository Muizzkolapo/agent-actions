"""``--stats`` turns the pairs of two runs into a tested, corrected and ranked metric table."""

import difflib
import json
import statistics

import pytest

from agent_actions.traces.diff import compare
from agent_actions.traces.report import (
    BOOLEAN,
    INCONCLUSIVE,
    INFERIOR,
    LABEL,
    LOWER_IS_BETTER,
    MIN_PAIRS,
    NO_DIRECTION,
    NON_INFERIOR,
    NUMBER,
    SCHEMA_VERSION,
    SIMILARITY_SAMPLE,
    TEXT,
    build_report,
    changed_records,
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


def _with_empty(count, empty_in_b):
    a, b = _runs(count)
    for trace in b[:empty_in_b]:
        trace["response_text"] = json.dumps([{}])
    return a, b


def test_a_significant_change_is_better_or_worse_with_a_direction_else_up_or_down():
    report = _report(*_with_empty(40, 12))

    empty = _metric(report, "answer.empty")
    assert (empty.direction, empty.change) == (LOWER_IS_BETTER, "worse")
    score = _metric(report, "field.score")
    assert (score.direction, score.change) == (NO_DIRECTION, "up")
    assert _metric(report, "field.label").change is None


def test_a_margin_judges_each_rate_with_a_direction():
    def verdict(empty_in_b):
        a, b = _with_empty(40, empty_in_b)
        report = build_report("t", ("a", None), ("b", None), compare(a, b), margin=0.05)
        return _metric(report, "answer.empty")

    assert verdict(0).verdict == NON_INFERIOR
    assert verdict(16).verdict == INFERIOR
    unsure = verdict(3)
    assert unsure.verdict == INCONCLUSIVE and unsure.pairs_to_decide > 40
    # An effect exactly at the margin: no number of pairs decides it.
    assert verdict(2).pairs_to_decide is None
    assert _metric(_report(*_with_empty(40, 3)), "answer.empty").verdict is None


def test_a_margin_gives_no_verdict_to_a_metric_with_no_direction_or_no_rate():
    a, b = _runs(30)
    report = build_report("t", ("a", None), ("b", None), compare(a, b), margin=0.05)

    assert _metric(report, "field.urgent").verdict is None
    assert _metric(report, "answer.length").verdict is None
    assert report.as_dict()["margin"] == 0.05


def _verdict(accurate, short=True, skipped=False, rule_hash="h1"):
    outcomes = [
        {
            "id": "accurate",
            "type": "llm_judge",
            "severity": "error",
            "passed": accurate,
            "skipped": False,
            "definition_hash": rule_hash,
        },
        {
            "id": "short",
            "type": "word_count_between",
            "severity": "warn",
            "passed": short,
            "skipped": skipped,
            "definition_hash": "h2",
        },
    ]
    return {
        "overall_pass": accurate,
        "failed": [] if accurate else ["accurate"],
        "skipped": [],
        "outcomes": outcomes,
    }


def _judged_runs(count=30, failing_in_b=12, **b_rule):
    a = [_trace(n, {"answer": f"a{n}", "expect": _verdict(True)}) for n in range(count)]
    b = [
        _trace(n, {"answer": f"a{n}", "expect": _verdict(n >= failing_in_b, **b_rule)})
        for n in range(count)
    ]
    return a, b


def test_each_rule_of_the_kept_verdict_gets_a_pass_rate():
    report = _report(*_judged_runs())

    accurate = _metric(report, "rule.accurate")
    assert (accurate.kind, accurate.direction) == (BOOLEAN, "higher_is_better")
    assert (accurate.a, accurate.b, accurate.change) == (1.0, 18 / 30, "worse")
    assert _metric(report, "rule.all").change == "worse"
    assert _metric(report, "rule.short").change is None
    assert accurate.description == "Rule accurate (llm_judge, error)"


def test_the_verdict_is_not_measured_as_a_field():
    report = _report(*_judged_runs())

    names = {metric.name for metric in report.metrics} | {s["name"] for s in report.skipped}
    assert "field.expect" not in names
    assert "field.answer" in names


def test_a_margin_judges_a_rule_pass_rate():
    a, b = _judged_runs(failing_in_b=12)
    report = build_report("t", ("a", None), ("b", None), compare(a, b), margin=0.05)

    assert _metric(report, "rule.accurate").verdict == INFERIOR


def test_a_rule_skipped_on_one_side_leaves_that_pair_out():
    a, b = _judged_runs(failing_in_b=0)
    for trace in b[:5]:
        trace["response_text"] = json.dumps(
            {"answer": "x", "expect": _verdict(True, short=False, skipped=True)}
        )

    assert _metric(_report(a, b), "rule.short").pairs == 25


def test_a_rule_whose_definition_changed_is_flagged():
    a, b = _judged_runs(failing_in_b=0, rule_hash="h9")

    report = _report(a, b)

    assert _metric(report, "rule.accurate").detail == {"definition_changed": True}
    assert "definition_changed" not in _metric(report, "rule.short").detail


def test_an_answer_that_holds_only_its_verdict_is_empty():
    a, b = _judged_runs(failing_in_b=0)
    b[0]["response_text"] = json.dumps({"expect": _verdict(False)})

    assert _metric(_report(a, b), "answer.empty").b == 1 / 30


def _settled(a, b, **settings):
    from agent_actions.traces.report import CompareSettings

    return build_report(
        "t", ("a", None), ("b", None), compare(a, b), settings=CompareSettings(**settings)
    )


def test_compare_settings_exclude_metrics_and_fields():
    from agent_actions.traces.metric_names import metric_name

    report = _settled(*_runs(), exclude=frozenset({metric_name("why"), "answer.length"}))

    names = {metric.name for metric in report.metrics}
    assert not names & {"field.why", "answer.length"}
    assert {"name": "field.why", "reason": "left out by compare.exclude"} in report.skipped
    assert {"name": "answer.length", "reason": "left out by compare.exclude"} in report.skipped


def test_a_metric_takes_a_direction_and_a_margin_in_its_own_unit():
    from agent_actions.traces.report import HIGHER_IS_BETTER, MetricSettings

    report = _settled(
        *_runs(),
        metrics={"field.score": MetricSettings(direction=HIGHER_IS_BETTER, margin=0.5)},
    )

    score = _metric(report, "field.score")
    assert (score.direction, score.change, score.verdict) == (
        HIGHER_IS_BETTER,
        "better",
        NON_INFERIOR,
    )


def test_a_declared_kind_wins_over_the_values():
    from agent_actions.traces.report import MetricSettings

    report = _settled(
        *_runs(),
        kinds={"why": LABEL, "label": TEXT},
        metrics={"field.urgent": MetricSettings(kind=NUMBER)},
    )

    assert _metric(report, "field.why").kind == LABEL
    assert _metric(report, "field.label").kind == TEXT
    assert {
        "name": "field.urgent",
        "reason": "declared number, but holds values that are not",
    } in (report.skipped)


def test_alpha_min_pairs_and_the_correction_are_settings():
    report = _settled(*_runs(25), alpha=0.001, min_pairs=30, correction="holm")

    assert (report.alpha, report.min_pairs, report.correction) == (0.001, 30, "holm")
    assert report.note.startswith("25 pairs: too few for a test (at least 30)")
    loose = _settled(*_runs(), alpha=0.5, correction="holm")
    assert _metric(loose, "field.score").significant


def test_a_schema_enum_of_numbers_is_a_label():
    a = [_trace(n, {"stars": n % 3 + 1}) for n in range(25)]
    b = [_trace(n, {"stars": n % 3 + 1}) for n in range(25)]

    stars = _metric(_settled(a, b, kinds={"stars": LABEL}), "field.stars")

    assert (stars.kind, stars.detail["a"]) == (LABEL, {"1": 9, "2": 8, "3": 8})


def test_a_direction_on_a_label_is_ignored_and_said_so():
    from agent_actions.traces.report import LOWER_IS_BETTER, MetricSettings

    a = [_trace(n, {"severity": "high"}) for n in range(30)]
    b = [_trace(n, {"severity": "low" if n < 15 else "high"}) for n in range(30)]

    report = _settled(a, b, metrics={"field.severity": MetricSettings(direction=LOWER_IS_BETTER)})

    severity = _metric(report, "field.severity")
    assert (severity.direction, severity.change) == (NO_DIRECTION, "up")
    assert severity.detail["direction_ignored"] is True


def _texts(count):
    words = [f"w{n % 7}" for n in range(80)]
    a = [_trace(n, {"why": " ".join(words[: 20 + n % 50])}) for n in range(count)]
    b = [
        _trace(n, {"why": " ".join(words[: 20 + n % 50] + ["more"] * (n % 9))})
        for n in range(count)
    ]
    return a, b


def test_text_similarity_is_exact_up_to_the_sample_size():
    a, b = _texts(SIMILARITY_SAMPLE)
    why = _metric(_report(a, b), "field.why")
    exact = statistics.median(
        difflib.SequenceMatcher(
            None, json.loads(x["response_text"])["why"], json.loads(y["response_text"])["why"]
        ).ratio()
        for x, y in zip(a, b, strict=True)
    )

    assert why.detail["median_similarity"] == exact


def test_text_similarity_of_a_large_run_is_a_seeded_sample_close_to_the_median():
    a, b = _texts(3 * SIMILARITY_SAMPLE)
    first = _metric(_report(a, b), "field.why").detail["median_similarity"]
    exact = statistics.median(
        difflib.SequenceMatcher(
            None, json.loads(x["response_text"])["why"], json.loads(y["response_text"])["why"]
        ).ratio()
        for x, y in zip(a, b, strict=True)
    )

    assert _metric(_report(a, b), "field.why").detail["median_similarity"] == first
    assert first == pytest.approx(exact, abs=0.02)


def test_a_rule_named_all_is_skipped_and_rule_all_stays_every_rule_passed():
    def verdict(passed, named_all_passed):
        outcomes = [
            {"id": "accurate", "type": "llm_judge", "severity": "error", "passed": passed},
            {"id": "all", "type": "regex", "severity": "warn", "passed": named_all_passed},
        ]
        return {"overall_pass": passed, "outcomes": outcomes}

    a = [_trace(n, {"answer": "x", "expect": verdict(True, False)}) for n in range(30)]
    b = [_trace(n, {"answer": "x", "expect": verdict(n >= 10, True)}) for n in range(30)]
    report = _report(a, b)

    every = [metric for metric in report.metrics if metric.name == "rule.all"]
    assert len(every) == 1
    assert (every[0].a, every[0].b) == (1.0, 20 / 30)
    assert any(
        item["name"] == "rule all" and "another id" in item["reason"] for item in report.skipped
    )
    assert changed_records(compare(a, b), "rule.all").changed == 10
