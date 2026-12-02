"""The check tools agac ships measure one field across the records of a file.

A FILE tool sees every record, so authors wrote the same check (do the explanations all open
the same way, is the answer always in one position, do lengths vary widely) as their own
tool in each project. `agac.check_distinct`, `agac.check_distribution` and
`agac.check_length_spread` ship with agac and take their settings from `args:`.
"""

from __future__ import annotations

import logging

import pytest

from agent_actions.errors import ConfigurationError
from agent_actions.utils.udf_management.checks import (
    CHECK_TOOLS,
    CheckFailedError,
    args_problem,
    check_distinct,
    check_distribution,
    check_length_spread,
    unobserved_field,
)
from agent_actions.utils.udf_management.registry import (
    Granularity,
    clear_registry,
    get_udf,
    get_udf_metadata,
)

OPENERS = [
    {"explanation": "However, the sky is blue."},
    {"explanation": "however,   grass is green."},
    {"explanation": "Water is wet."},
]


def _outputs(result):
    return [(o["source_index"], o["data"]) for o in result.outputs]


def test_each_record_keeps_its_position_and_gets_the_measured_value():
    result = check_distinct(OPENERS, field="write.explanation", first_words=1, min_ratio=0.5)

    assert _outputs(result) == [
        (i, {"passed": True, "value": 0.6667, "limit": 0.5}) for i in range(3)
    ]


def test_a_value_outside_the_limit_fails_the_file_and_names_what_it_measured():
    with pytest.raises(CheckFailedError) as caught:
        check_distinct(OPENERS, field="write.explanation", first_words=1, min_ratio=0.9)

    assert str(caught.value) == (
        "agac.check_distinct on write.explanation over 3 record(s): 2 distinct value(s), "
        "ratio 0.67 (min_ratio 0.9); outside the limit"
    )


def test_warn_writes_passed_false_and_logs_a_warning(caplog):
    with caplog.at_level(logging.WARNING):
        result = check_distinct(
            OPENERS, field="write.explanation", first_words=1, min_ratio=0.9, on_fail="warn"
        )

    assert {o["data"]["passed"] for o in result.outputs} == {False}
    assert "outside the limit (on_fail: warn)" in caplog.text


def test_whole_values_compare_without_case_or_extra_spaces():
    data = [{"t": "Same  text"}, {"t": "same text"}, {"t": "Other"}, {"t": {"a": 1}}]

    result = check_distinct(data, field="a.t", min_ratio=0)

    assert result.outputs[0]["data"]["value"] == 0.75


def test_a_whole_number_and_the_same_float_are_one_value():
    data = [{"n": 1}, {"n": 1.0}, {"n": 2}]

    result = check_distribution(data, field="a.n", max_share=1)

    assert result.outputs[0]["data"]["value"] == 0.6667


def test_the_most_common_value_is_measured_against_its_limit():
    data = [{"answer": "C"}, {"answer": "C"}, {"answer": "A"}, {"answer": "B"}]

    passed = check_distribution(data, field="quiz.answer", max_share=0.5)
    with pytest.raises(CheckFailedError, match="the most common value 'C' is 0.50"):
        check_distribution(data, field="quiz.answer", max_share=0.4)

    assert passed.outputs[0]["data"] == {"passed": True, "value": 0.5, "limit": 0.5}


def test_the_longest_value_is_measured_against_the_shortest():
    data = [{"s": "one two"}, {"s": "one two three four five six"}, {"s": ""}]

    by_words = check_length_spread(data, field="a.s", max_ratio=6)
    by_chars = check_length_spread(
        [{"s": "ab"}, {"s": "abcd"}], field="a.s", max_ratio=2, unit="chars"
    )
    with pytest.raises(CheckFailedError, match="lengths 0 to 6 words, ratio 6.00"):
        check_length_spread(data, field="a.s", max_ratio=5)

    assert by_words.outputs[0]["data"]["value"] == 6.0
    assert by_chars.outputs[0]["data"]["value"] == 2.0


def test_a_file_with_no_records_passes():
    assert check_distinct([], field="a.x", min_ratio=1).outputs == []
    assert check_distribution([], field="a.x", max_share=0).outputs == []
    assert check_length_spread([], field="a.x", max_ratio=1).outputs == []


def test_a_record_without_the_field_is_a_configuration_error_naming_what_it_holds():
    data = [{"title": "a"}, {"explanation": "x"}]

    with pytest.raises(ConfigurationError, match="record 1 holds no 'write.title'.*explanation"):
        check_distinct(data, field="write.title", min_ratio=0)


@pytest.mark.parametrize(
    ("tool", "args", "problem"),
    [
        (
            "agac.check_distinct",
            {"field": "a.b", "min_ratio": 1.5},
            "'min_ratio' must be between 0 and 1, not 1.5",
        ),
        (
            "agac.check_distinct",
            {"field": "a.b", "min_ratio": True},
            "'min_ratio' must be a number, not True",
        ),
        (
            "agac.check_distinct",
            {"field": "a.b", "min_ratio": 0.5, "first_words": 1.5},
            "'first_words' must be a whole number, not 1.5",
        ),
        (
            "agac.check_distinct",
            {"field": "a.b", "min_ratio": 0.5, "on_fail": "stop"},
            "'on_fail' must be 'fail' or 'warn', not 'stop'",
        ),
        (
            "agac.check_distinct",
            {"field": "explanation", "min_ratio": 0.5},
            "'field' must be a field reference such as 'write.summary', not 'explanation'",
        ),
        (
            "agac.check_distinct",
            {"field": "", "min_ratio": 0.5},
            "'field' must be a field reference such as 'write.summary', not ''",
        ),
        (
            "agac.check_distribution",
            {"field": "a.b", "max_share": -0.1},
            "'max_share' must be between 0 and 1, not -0.1",
        ),
        (
            "agac.check_length_spread",
            {"field": "a.b", "max_ratio": 0.5},
            "'max_ratio' must be at least 1, not 0.5",
        ),
        (
            "agac.check_length_spread",
            {"field": "a.b", "max_ratio": 2, "unit": "lines"},
            "'unit' must be 'words' or 'chars', not 'lines'",
        ),
    ],
)
def test_a_value_a_check_cannot_use_is_named(tool, args, problem):
    assert args_problem(tool, args) == problem
    with pytest.raises(ConfigurationError, match="The check tool"):
        CHECK_TOOLS[tool]([], **args)


@pytest.mark.parametrize(
    ("field", "observe", "unobserved"),
    [
        ("write.summary", ["write.summary"], False),
        ("write.summary", ["write.*"], False),
        ("write.summary", ["write.title"], True),
        ("write.summary", ["write.summary?"], False),
        ("write.summary", ["write_1.summary", "write_2.summary"], True),
        ("write.summary", None, False),
    ],
)
def test_a_field_the_check_action_does_not_observe_is_found(field, observe, unobserved):
    assert unobserved_field(field, observe) is unobserved


def test_the_checks_are_registered_as_file_tools_and_survive_a_registry_clear():
    clear_registry()

    for name, function in CHECK_TOOLS.items():
        assert get_udf(name) is function
        assert get_udf_metadata(name)["granularity"] is Granularity.FILE
