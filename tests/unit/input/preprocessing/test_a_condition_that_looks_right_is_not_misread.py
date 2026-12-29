"""Conditions that gave another result than they say, found by `tests/property`."""

import itertools
import re
import time

import pytest

from agent_actions.input.preprocessing.filtering.guard_filter import FilterItemRequest, GuardFilter
from agent_actions.input.preprocessing.parsing.operators import _sql_like
from agent_actions.input.preprocessing.parsing.parser import WhereClauseParser


@pytest.fixture
def matches():
    judge = GuardFilter()
    yield lambda condition, x: judge.filter_item(FilterItemRequest({"a": {"x": x}}, condition))
    judge.shutdown()


@pytest.mark.parametrize("condition", ["1 < a.x < 5", "a.x == 9 == true", "a.x > 5 != a.y"])
def test_a_second_comparison_in_a_row_is_refused(condition):
    """`1 < a.x < 5` compared `true` with 5, so it held for every number."""
    read = WhereClauseParser().parse(condition)
    assert not read.success and "1 < x AND x < 5" in read.error.message
    assert WhereClauseParser().parse("(a.x == 9) == true").success


@pytest.mark.parametrize(
    ("condition", "held"),
    [
        ('a.x CONTAINS "important"', ["unimportant"]),
        ("a.x CONTAINS 1", [10]),
        ('a.x CONTAINS ", "', ["a", "b"]),
        ('a.x NOT CONTAINS "a\\nb"', ["a\nb"]),
    ],
)
def test_a_list_contains_its_items_and_not_a_part_of_one(matches, condition, held):
    assert matches(condition, held).matched is False


@pytest.mark.parametrize("word", ["in", "IN", "In"])
def test_an_operator_word_is_read_in_any_case(matches, word):
    assert matches(f"a.x {word} [9]", 9).matched is True
    assert matches(f"a.x {word} [8]", 9).matched is False


def test_nested_parentheses_are_read_at_once_or_refused():
    """Each level tripled the time (30 seconds for 10), and 14 were a RecursionError."""
    clause = "a.x == 1"
    for level in range(9):
        clause = f"(a.y == {level} {'and' if level % 2 else 'or'} {clause})"
    start = time.monotonic()
    assert WhereClauseParser().parse(clause).success
    assert time.monotonic() - start < 5
    deep = WhereClauseParser().parse("(" * 60 + "a.x == 1" + ")" * 60)
    assert deep.error is not None and "parentheses go too deep" in deep.error.message


def test_like_finds_a_part_of_an_item_of_a_list(matches):
    assert matches('a.x LIKE "%important%"', ["new", "Unimportant"]).matched is True
    assert matches('a.x LIKE "%important%"', ["new"]).matched is False


def test_the_longest_condition_is_judged(matches):
    """From about 990 parts, each inside the next, the judge ended in a RecursionError."""
    clause = " OR ".join([*["a.x==1"] * 998, "a.x==2"])
    assert matches(clause, 2).matched is True
    assert matches(clause, 3).matched is False


def test_the_first_record_does_not_pay_for_reading_the_condition(monkeypatch):
    judge = GuardFilter()
    parse = judge.parser.parse
    monkeypatch.setattr(judge.parser, "parse", lambda clause: (time.sleep(0.5), parse(clause))[1])
    result = judge.filter_item(FilterItemRequest({"a": {"x": 1}}, "a.x == 1", timeout=0.2))
    judge.shutdown()
    assert result.success and result.matched, result.error


def test_like_with_several_parts_reads_a_long_text_once():
    text = "The invoice was sent and the total is below.\n" * 5000
    started = time.monotonic()
    assert not _sql_like(text, "%invoice%total%refund%")
    assert _sql_like(text, "the%invoice%total%below.")
    assert time.monotonic() - started < 5


def test_like_agrees_with_one_regex_of_the_whole_pattern():
    for size in range(5):
        for text in map("".join, itertools.product("aB\n", repeat=size)):
            for pattern in map("".join, itertools.product("ab%_", repeat=3)):
                whole = pattern.replace("%", ".*").replace("_", ".")
                regex = re.compile(rf"(?:{whole})\n?", re.IGNORECASE | re.DOTALL)
                assert _sql_like(text, pattern) == bool(regex.fullmatch(text)), (text, pattern)
