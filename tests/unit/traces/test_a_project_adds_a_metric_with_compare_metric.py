"""A project adds a metric to ``--stats`` with ``@compare_metric``; agac pairs and tests it."""

import json

import pytest

from agent_actions.traces import user_metrics
from agent_actions.traces.diff import compare
from agent_actions.traces.report import CompareSettings, MetricSettings, build_report


@pytest.fixture(autouse=True)
def _empty_registry(monkeypatch):
    monkeypatch.setattr(user_metrics, "_REGISTRY", {})


def _trace(n, answer, context=None):
    return {
        "record_id": f"r{n}",
        "source_guid": f"g{n}",
        "attempt": 0,
        "response_text": json.dumps(answer),
        "llm_context": json.dumps(context) if context is not None else None,
    }


def _runs(count=30):
    a = [_trace(n, {"reply": "Thanks."}, {"ticket": {"tier": "gold"}}) for n in range(count)]
    b = [
        _trace(n, {"reply": "Thanks [1]." if n < 20 else "Thanks."}, {"ticket": {"tier": "gold"}})
        for n in range(count)
    ]
    return a, b


def _report(a, b, *names, **settings):
    defined = user_metrics.registered()
    chosen = {name: defined[name] for name in names}
    pairs = compare(a, b)
    return build_report(
        "t",
        ("a", None),
        ("b", None),
        pairs,
        settings=CompareSettings(user_metrics=chosen, **settings),
    )


def _metric(report, name):
    return next(metric for metric in report.metrics if metric.name == name)


def test_a_user_metric_is_scored_on_each_side_and_tested():
    @user_metrics.compare_metric(
        kind="number", description="Citations in the reply", direction="higher_is_better"
    )
    def citations(record):
        return record["answer"]["reply"].count("[")

    report = _report(*_runs(), "metric.citations")

    metric = _metric(report, "metric.citations")
    assert (metric.kind, metric.description, metric.effect) == (
        "number",
        "Citations in the reply",
        20 / 30,
    )
    assert (metric.direction, metric.change) == ("higher_is_better", "better")


def test_a_user_metric_reads_the_context():
    @user_metrics.compare_metric(kind="label", description="Ticket tier")
    def tier(record):
        return record["context"]["ticket"]["tier"]

    assert _metric(_report(*_runs(), "metric.tier"), "metric.tier").a == "gold"


def test_a_pair_where_the_metric_raises_is_left_out_and_counted():
    @user_metrics.compare_metric(kind="boolean", description="Cites")
    def cites(record):
        if record["answer"]["reply"] == "Thanks.":
            raise KeyError("no citation")
        return True

    report = _report(*_runs(), "metric.cites")

    assert report.skipped == [
        {"name": "metric.cites", "reason": "it raised in 30 pairs, first: KeyError: 'no citation'"}
    ]


def test_values_that_do_not_fit_the_kind_are_refused_and_a_setting_wins():
    @user_metrics.compare_metric(kind="number", description="Wrong", direction="higher_is_better")
    def wrong(record):
        return "text"

    @user_metrics.compare_metric(kind="number", description="Length", direction="higher_is_better")
    def length(record):
        return len(record["answer"]["reply"])

    report = _report(
        *_runs(),
        "metric.wrong",
        "metric.length",
        metrics={"metric.length": MetricSettings(direction="lower_is_better")},
    )

    assert {
        "name": "metric.wrong",
        "reason": "it is a number metric, but returned values that are not",
    } in report.skipped
    assert _metric(report, "metric.length").change == "worse"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"kind": "ranking", "description": "x"}, "kind must be one of"),
        ({"kind": "number", "description": " "}, "needs a description"),
        ({"kind": "number", "description": "x", "direction": "up"}, "direction must be one of"),
    ],
)
def test_a_wrong_declaration_is_refused(arguments, message):
    with pytest.raises(ValueError, match=message):
        user_metrics.compare_metric(**arguments)


def test_the_same_function_twice_is_harmless_and_another_under_its_name_raises():
    def words(record):
        return 1

    user_metrics.compare_metric(kind="number", description="Words")(words)
    user_metrics.compare_metric(kind="number", description="Words")(words)

    def other(record):
        return 2

    with pytest.raises(ValueError, match="compare_metric 'words' is defined twice"):
        user_metrics.compare_metric(kind="number", description="Other", name="words")(other)
