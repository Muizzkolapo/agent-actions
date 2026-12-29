"""`attempts == 1` does not hold for the value true, in any form of a condition; `flag == true`
still holds for the 1 that a database gives for a boolean."""

import pytest

from agent_actions.input.preprocessing.filtering.guard_filter import FilterItemRequest, GuardFilter


def _holds(condition: str, value) -> bool:
    result = GuardFilter().filter_item(FilterItemRequest(data={"v": value}, condition=condition))
    assert result.success, result.error
    return bool(result.matched)


@pytest.mark.parametrize(
    "condition",
    ["v == 1", "1 == v", "v >= 1", "v < 2", "v IN [1, 2]", "v BETWEEN 0 AND 1", "v != true"],
)
def test_true_is_not_the_number_one(condition):
    assert not _holds(condition, True)


@pytest.mark.parametrize("condition", ["v != 1", "v NOT IN [1, 2]", "v == true", "v IN [true]"])
def test_true_is_another_value_than_one(condition):
    assert _holds(condition, True)


@pytest.mark.parametrize(
    ("condition", "value"),
    [("v == 1", 1), ("v == 1", 1.0), ("v == true", 1), ("v == false", 0), ("v != true", 2)],
)
def test_a_number_compares_as_before(condition, value):
    assert _holds(condition, value)
