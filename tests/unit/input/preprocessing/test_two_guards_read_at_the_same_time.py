"""Two actions of one level read their guards at the same time, each for the first time.

pyparsing prepares a grammar at its first parse and puts new lists into it while it does.
A second thread that parsed with the half-prepared grammar refused a valid condition, and
the action then ran on every record, also on those that its guard turns away.
"""

import threading

import pyparsing.core
import pytest

from agent_actions.errors import GuardNotAppliedError, is_action_fatal
from agent_actions.input.preprocessing.filtering.evaluator import GuardEvaluator
from agent_actions.input.preprocessing.filtering.guard_filter import GuardFilter

FIRST_TWO = 'source.page == "page 0" or source.page == "page 1"'
LAST_TWO = 'source.page == "page 2" or source.page == "page 3"'


@pytest.fixture
def evaluator():
    guard_filter = GuardFilter()
    yield GuardEvaluator(guard_filter)
    guard_filter.shutdown()


def _runs(evaluator, condition, page):
    guard = {"clause": condition, "behavior": "filter"}
    return evaluator.evaluate({"source": {"page": page}}, guard).should_execute


def test_a_guard_read_while_another_prepares_the_grammar_still_turns_its_record_away(
    evaluator, monkeypatch
):
    """The second guard stops inside its parse until the first has prepared the grammar."""
    first_prepares, second_reads, prepared = (threading.Event() for _ in range(3))
    body = evaluator._filter.parser._grammar.expr
    prepare, match = body.streamline, pyparsing.core.Regex.parseImpl

    def prepare_while_the_second_reads():
        first_prepares.set()
        second_reads.wait(1)
        try:
            return prepare()
        finally:
            prepared.set()

    def match_after_the_grammar_is_prepared(self, *args, **kwargs):
        if first_prepares.is_set() and not prepared.is_set():
            second_reads.set()
            prepared.wait(5)
        return match(self, *args, **kwargs)

    monkeypatch.setattr(body, "streamline", prepare_while_the_second_reads)
    monkeypatch.setattr(pyparsing.core.Regex, "parseImpl", match_after_the_grammar_is_prepared)

    first = threading.Thread(target=_runs, args=(evaluator, LAST_TWO, "page 2"))
    first.start()
    assert first_prepares.wait(5), "the first guard prepared nothing"
    runs = _runs(evaluator, FIRST_TWO, "page 2")
    first.join()

    assert runs is False
    assert _runs(evaluator, FIRST_TWO, "page 0") is True


def test_a_condition_that_cannot_be_read_stops_the_action_and_passes_no_record(evaluator):
    with pytest.raises(GuardNotAppliedError, match="could not be read") as stopped:
        _runs(evaluator, "source.page == == 1", "page 0")

    assert is_action_fatal(stopped.value)
