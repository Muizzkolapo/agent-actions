"""A project adds a metric to ``--stats`` with ``@compare_metric``; agac pairs and tests it."""

import json
import os

import pytest

from agent_actions.traces import user_metrics
from agent_actions.traces.diff import compare
from agent_actions.traces.report import (
    CompareSettings,
    MetricSettings,
    build_report,
    changed_records,
)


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


def test_a_label_takes_no_direction_and_a_name_is_one_word():
    with pytest.raises(ValueError, match="kind label takes no direction"):
        user_metrics.compare_metric(kind="label", description="T", direction="higher_is_better")
    for name in ("metric.cites", "two words", ""):
        with pytest.raises(ValueError, match="must be a word"):
            user_metrics.compare_metric(kind="number", description="X", name=name)


def test_two_functions_on_different_lines_under_one_name_are_refused():
    user_metrics.compare_metric(kind="number", description="A", name="score")(lambda r: 1)

    with pytest.raises(user_metrics.DuplicateMetricError, match="'score' is defined twice"):
        user_metrics.compare_metric(kind="number", description="B", name="score")(lambda r: 2)


def test_a_metric_is_its_tools_folders_and_a_broken_file_takes_its_metrics_back(tmp_path):
    @user_metrics.compare_metric(kind="number", description="Here")
    def here(record):
        return 1

    from pathlib import Path

    assert "metric.here" in user_metrics.defined_under([Path(__file__).parent])
    assert user_metrics.defined_under([tmp_path]) == {}
    user_metrics.forget_file(Path(__file__))
    assert user_metrics.registered() == {}


def test_a_metric_that_changes_its_record_changes_no_other_metrics_record():
    @user_metrics.compare_metric(kind="number", description="Takes the reply")
    def takes(record):
        return len(record["answer"].pop("reply"))

    @user_metrics.compare_metric(kind="number", description="Reads the reply")
    def reads(record):
        return len(record["answer"]["reply"])

    report = _report(*_runs(), "metric.takes", "metric.reads")

    assert _metric(report, "metric.reads").effect == _metric(report, "metric.takes").effect


def test_a_deeply_nested_context_does_not_stop_the_report():
    deep = "[" * 5000 + "]" * 5000
    a, b = _runs()
    for trace in a + b:
        trace["llm_context"] = deep

    @user_metrics.compare_metric(kind="boolean", description="Context is text")
    def is_text(record):
        return isinstance(record["context"], str)

    report = _report(a, b, "metric.is_text")

    assert _metric(report, "metric.is_text").a == 1.0


def test_a_metric_knows_its_file_changed_after_it_registered(tmp_path):
    tool = tmp_path / "metrics.py"
    tool.write_text(
        "from agent_actions.traces.user_metrics import compare_metric\n"
        "@compare_metric(kind='number', description='Words.')\n"
        "def words(record):\n    return 1\n"
    )
    exec(compile(tool.read_text(), str(tool), "exec"), {})
    metric = user_metrics.registered()["metric.words"]
    assert not metric.edited()

    os.utime(tool, ns=(metric.mtime_ns + 10**9, metric.mtime_ns + 10**9))

    assert metric.edited()


def test_the_records_of_a_metric_open_when_a_context_is_too_deep_to_copy():
    a, b = _runs()
    for trace in a + b:
        trace["llm_context"] = "[" * 600 + "]" * 600

    @user_metrics.compare_metric(kind="number", description="Length of the reply")
    def reply_length(record):
        return len(record["answer"]["reply"])

    assert _metric(_report(a, b, "metric.reply_length"), "metric.reply_length").pairs == 30
    chosen = {"metric.reply_length": user_metrics.registered()["metric.reply_length"]}
    moved = changed_records(
        compare(a, b), "metric.reply_length", CompareSettings(user_metrics=chosen)
    )
    assert moved.changed == 20
