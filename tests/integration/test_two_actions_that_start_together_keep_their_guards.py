"""Two actions of one level start together, and each takes only the records of its guard.

The run is made to meet the moment that a busy machine meets by chance: one action reads
its guard while the other still prepares the grammar that both read with.
"""

from tests._support.agac_cli import run_agac
from tests.integration.test_a_reader_with_a_batch_out_follows_an_upstream_edit import _statuses
from tests.integration.test_a_record_sent_elsewhere_is_not_dead_below import (
    FIRST,
    FIRST_TWO,
    LAST_TWO,
    PAGES,
    RUN_MODES,
    _action,
    _count,
    _make,
)
from tests.integration.test_retry_selection_under_batch import WORKFLOW

READ_TOGETHER = """
import threading
import pyparsing.core
from agent_actions.input.preprocessing.filtering import guard_filter

prepares, reads, prepared = (threading.Event() for _ in range(3))
make, match = guard_filter.GuardFilter.__init__, pyparsing.core.Regex.parseImpl

def make_with_a_slow_grammar(self, *args, **kwargs):
    make(self, *args, **kwargs)
    body = self.parser._grammar.expr
    prepare = body.streamline
    def slow():
        if prepares.is_set():
            return prepare()
        prepares.set()
        reads.wait(3)
        try:
            return prepare()
        finally:
            prepared.set()
    body.streamline = slow

def match_after(self, *args, **kwargs):
    if prepares.is_set() and not prepared.is_set():
        reads.set()
        prepared.wait(5)
    return match(self, *args, **kwargs)

guard_filter.GuardFilter.__init__ = make_with_a_slow_grammar
pyparsing.core.Regex.parseImpl = match_after
"""


@RUN_MODES
def test_each_of_two_actions_of_a_level_runs_on_the_records_of_its_guard(tmp_path, run_mode):
    root = _make(
        tmp_path,
        run_mode,
        _action("first"),
        _action("a", guard=FIRST_TWO, dependencies=("first",), observe=FIRST),
        _action("b", guard=LAST_TWO, dependencies=("first",), observe=FIRST),
    )
    (tmp_path / "sitecustomize.py").write_text(READ_TOGETHER)
    together = {"PYTHONPATH": str(tmp_path)}

    transcript, more = "", ("--fresh",)
    for _ in range(4):
        done = run_agac(root, "run", "-w", WORKFLOW, *more, env=together)
        transcript, more = transcript + done.stdout + done.stderr, ()
        if "run again" not in done.stdout + done.stderr:
            break

    assert set(_statuses(root).values()) == {"completed"}, transcript
    assert [_count(root, name) for name in ("first", "a", "b")] == [PAGES, 2, 2], transcript
