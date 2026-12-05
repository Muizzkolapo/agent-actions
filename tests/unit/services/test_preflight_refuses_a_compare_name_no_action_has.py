"""Pre-flight refuses a ``compare:`` name that is a metric of no action carrying it."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_actions.errors.preflight import PreFlightValidationError
from agent_actions.services.preflight_service import PreflightService

SCHEMA = {"name": "s", "fields": [{"id": "score", "type": "number"}]}


def _check(tmp_path, actions):
    PreflightService("wf", actions, tmp_path, "wf.yml")._check_compare_names()


def _action(compare, schema=SCHEMA):
    return {"schema": schema, "compare": compare}


@pytest.mark.parametrize(
    "compare",
    [
        {"metrics": [{"name": "score", "direction": "higher_is_better"}]},
        {"metrics": [{"name": "field.score"}, {"name": "answer.length"}]},
        {"exclude": ["answer.parse_error", "score"]},
    ],
)
def test_a_metric_of_the_action_passes(tmp_path, compare):
    _check(tmp_path, {"judge": _action(compare)})


def test_a_name_no_action_has_is_refused_with_the_metrics_it_has(tmp_path):
    with pytest.raises(PreFlightValidationError) as refused:
        _check(tmp_path, {"judge": _action({"metrics": [{"name": "scroe"}]})})

    assert (
        "compare.metrics names 'scroe', which is no metric of 'judge'. The metrics of "
        "'judge': answer.empty, answer.length, answer.parse_error, field.score"
    ) in str(refused.value)


def test_a_name_from_the_defaults_needs_to_fit_only_one_action(tmp_path):
    shared = {"metrics": [{"name": "score", "direction": "higher_is_better"}]}
    other = {"name": "o", "fields": [{"id": "tone", "type": "string"}]}

    _check(tmp_path, {"judge": _action(shared), "write": _action(shared, other)})


def test_any_field_passes_for_an_action_with_no_schema(tmp_path):
    _check(tmp_path, {"judge": _action({"metrics": [{"name": "anything"}]}, schema=None)})


def test_a_kind_on_a_metric_that_is_not_a_field_is_refused(tmp_path):
    with pytest.raises(PreFlightValidationError, match="gives 'answer.length' a kind"):
        _check(
            tmp_path, {"judge": _action({"metrics": [{"name": "answer.length", "kind": "label"}]})}
        )


def test_a_rule_of_the_actions_expect_block_passes_and_an_unknown_rule_does_not(tmp_path):
    expect = {
        "repair": "none",
        "expectations": [{"id": "has_score", "type": "not_null", "field": "score"}],
    }
    action = {
        **_action({"metrics": [{"name": "rule.has_score"}, {"name": "rule.all"}]}),
        "expect": expect,
    }

    _check(tmp_path, {"judge": action})
    action["compare"] = {"metrics": [{"name": "rule.missing"}]}
    with pytest.raises(PreFlightValidationError, match="names 'rule.missing'"):
        _check(tmp_path, {"judge": action})


def test_a_direction_on_a_label_is_refused(tmp_path):
    enum = {"name": "s", "fields": [{"id": "severity", "type": "string", "enum": ["low", "high"]}]}
    directed = {"metrics": [{"name": "severity", "direction": "lower_is_better"}]}

    with pytest.raises(PreFlightValidationError, match="gives the label 'severity' a direction"):
        _check(tmp_path, {"judge": _action(directed, enum)})
    declared = {"metrics": [{"name": "score", "kind": "label", "direction": "higher_is_better"}]}
    with pytest.raises(PreFlightValidationError, match="gives the label 'score' a direction"):
        _check(tmp_path, {"judge": _action(declared)})
    _check(
        tmp_path,
        {"judge": _action({"metrics": [{"name": "severity", "direction": "none"}]}, enum)},
    )


def test_a_registered_compare_metric_passes_and_an_unknown_one_does_not(tmp_path, monkeypatch):
    from agent_actions.traces import user_metrics

    monkeypatch.setattr(user_metrics, "_REGISTRY", {})
    user_metrics.compare_metric(kind="number", description="Words")(lambda record: 1)
    known = next(iter(user_metrics.registered()))

    here = [str(Path(__file__).parent)]
    _check(tmp_path, {"judge": {**_action({"metrics": [{"name": known}]}), "tool_path": here}})
    with pytest.raises(PreFlightValidationError, match="names 'metric.nope'"):
        _check(
            tmp_path,
            {"judge": {**_action({"metrics": [{"name": "metric.nope"}]}), "tool_path": here}},
        )
    # A metric of another workflow's tools is not this action's.
    elsewhere = {**_action({"metrics": [{"name": known}]}), "tool_path": [str(tmp_path)]}
    with pytest.raises(PreFlightValidationError, match=f"names '{known}'"):
        _check(tmp_path, {"judge": elsewhere})


def test_a_direction_on_a_label_metric_of_the_tools_is_refused(tmp_path, monkeypatch):
    from agent_actions.traces import user_metrics

    monkeypatch.setattr(user_metrics, "_REGISTRY", {})
    user_metrics.compare_metric(kind="label", description="Tier", name="tier")(lambda r: "a")
    directed = {"metrics": [{"name": "metric.tier", "direction": "higher_is_better"}]}
    action = {**_action(directed), "tool_path": [str(Path(__file__).parent)]}

    with pytest.raises(PreFlightValidationError, match="gives the label 'metric.tier'"):
        _check(tmp_path, {"judge": action})
