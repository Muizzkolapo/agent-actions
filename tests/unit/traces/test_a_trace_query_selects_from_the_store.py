"""The filters of ``agac traces`` read the right traces from a real SQLite store."""

import pytest

from agent_actions.storage.backends.sqlite.trace_store import SQLiteTraceStore
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.query import ALL_RUNS, TraceQuery
from agent_actions.traces.store import TEXT_SEARCH, UnknownRunError, read_traces

ACTION = "summarize"
OLD_RUN = "run-1a2b3c4d"
NEW_RUN = "run-5e6f7a8d"


@pytest.fixture
def store(tmp_path):
    backend = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    backend.initialize()

    def write(record_id, guid, run_id, response, *, attempt=0, vendor="openai", action=ACTION):
        backend.write_prompt_trace(
            action,
            record_id,
            f"Summarise the page of {guid}.",
            response_text=response,
            model_vendor=vendor,
            model_name="gpt-6-luna",
            run_mode="online",
            attempt=attempt,
            source_guid=guid,
            run_id=run_id,
        )

    write("t1a", "g1", OLD_RUN, "First answer, Alpha.")
    write("t2a", "g2", OLD_RUN, "")
    write("t1b", "g1", NEW_RUN, "", vendor="anthropic")
    write("t1b", "g1", NEW_RUN, "Repaired answer.", attempt=1, vendor="anthropic")
    write("t9a", "g1", OLD_RUN, "Another action's answer.", action="classify")
    yield SQLiteTraceStore(backend)
    backend.close()


def _keys(store, **filters):
    query = TraceQuery(**{"action": ACTION, **filters})
    return [(t["record_id"], t["attempt"]) for t in read_traces(store, query)]


def test_current_keeps_every_attempt_of_the_newest_run_of_each_record(store):
    assert _keys(store) == [("t2a", 0), ("t1b", 0), ("t1b", 1)]


def test_current_is_decided_for_each_action_on_its_own(store):
    found = list(read_traces(store, TraceQuery(record="g1")))

    assert [(t["action_name"], t["record_id"]) for t in found] == [
        ("summarize", "t1b"),
        ("summarize", "t1b"),
        ("classify", "t9a"),
    ]


def test_all_runs_keeps_the_older_traces(store):
    assert _keys(store, run=ALL_RUNS) == [("t1a", 0), ("t2a", 0), ("t1b", 0), ("t1b", 1)]


@pytest.mark.parametrize("run", [OLD_RUN, "1a2b3c4d"])
def test_a_run_is_named_by_its_id_or_its_last_characters(store, run):
    assert _keys(store, run=run) == [("t1a", 0), ("t2a", 0)]


def test_an_unknown_run_lists_the_runs_newest_first(store):
    with pytest.raises(UnknownRunError, match="matches no run") as raised:
        _keys(store, run="nope")

    assert raised.value.runs == [NEW_RUN, OLD_RUN]
    assert f"{NEW_RUN}, {OLD_RUN}" in str(raised.value)


def test_a_suffix_of_two_runs_is_refused(store):
    with pytest.raises(UnknownRunError, match="names more than one run"):
        _keys(store, run="d")


def test_a_record_is_found_by_its_source_guid_or_its_record_id(store):
    assert _keys(store, record="g1", run=ALL_RUNS) == [("t1a", 0), ("t1b", 0), ("t1b", 1)]
    assert _keys(store, record="t1a", run=ALL_RUNS) == [("t1a", 0)]


def test_vendor_and_model_match_in_any_case(store):
    assert _keys(store, vendor="OpenAI") == [("t2a", 0)]
    assert _keys(store, model="GPT-6-LUNA", run=ALL_RUNS) == _keys(store, run=ALL_RUNS)


def test_max_length_zero_finds_the_empty_answers(store):
    assert _keys(store, max_length=0) == [("t2a", 0), ("t1b", 0)]


def test_lengths_bound_the_answer_and_the_prompt(store):
    assert _keys(store, min_length=16) == [("t1b", 1)]
    assert _keys(store, min_prompt_length=1, max_prompt_length=10) == []


def test_run_mode_is_matched(store):
    assert _keys(store, run_mode="batch") == []
    assert len(_keys(store, run_mode="online")) == 3


def test_grep_looks_in_the_text_in_any_case(store):
    assert _keys(store, grep="REPAIRED") == [("t1b", 1)]
    assert _keys(store, grep="page of g2", grep_in=("response",)) == []
    assert _keys(store, grep="page of g2", grep_in=("prompt",)) == [("t2a", 0)]


def test_a_store_that_searches_text_itself_is_not_filtered_again():
    class Indexed:
        capabilities = frozenset({TEXT_SEARCH})

        def traces(self, query):
            return iter([{"response_text": "no match here"}])

        def runs(self, action):
            return []

    found = list(read_traces(Indexed(), TraceQuery(grep="absent")))

    assert found == [{"response_text": "no match here"}]


def test_a_query_names_what_contradicts_it():
    query = TraceQuery(min_length=5, max_length=2, grep_in=("title",))

    assert query.problems() == [
        "--min-length 5 is above --max-length 2",
        "--grep-in takes prompt, context, response; got title",
    ]


def test_a_query_describes_its_filters_as_options():
    query = TraceQuery(action=ACTION, vendor="openai", max_length=0, run=ALL_RUNS)

    assert query.has_filter()
    assert query.describe() == "--vendor openai --max-length 0 --run all"
    assert not TraceQuery(action=ACTION).has_filter()
