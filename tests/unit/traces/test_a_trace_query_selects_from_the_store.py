"""The filters of ``agac traces`` read the right traces from a real SQLite store."""

import json

import pytest

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.query import (
    ALL_RUNS,
    ANSWERED,
    EMPTY,
    UNANSWERED,
    TraceQuery,
    answer_state,
    searchable_text,
)
from agent_actions.traces.store import TEXT_SEARCH, UnknownRunError, count_traces, read_traces

ACTION = "summarize"
OLD_RUN = "run-1a2b3c4d"
NEW_RUN = "run-5e6f7a8d"
OTHER_RUN = "run-9c0d1e2f"


def _answer(text):
    return json.dumps({"summary": text})


@pytest.fixture
def store(tmp_path):
    backend = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    backend.initialize()

    def write(record_id, guid, run_id, response, **extra):
        values = {
            "model_vendor": "openai",
            "model_name": "gpt-6-luna",
            "run_mode": "online",
            "attempt": 0,
            **extra,
        }
        action = values.pop("action", ACTION)
        prompt = values.pop("prompt", f"Summarise the page of {guid}.")
        backend.write_prompt_trace(
            action,
            record_id,
            prompt,
            response_text=response,
            source_guid=guid,
            run_id=run_id,
            **values,
        )

    write("t1a", "g1", OLD_RUN, _answer('The customer wrote "refund now".\nSecond line'))
    write("t2a", "g2", OLD_RUN, json.dumps([{}]))
    write("t1b", "g1", NEW_RUN, None, model_vendor="anthropic", model_name="claude-sonnet-5-5")
    write(
        "t1b",
        "g1",
        NEW_RUN,
        _answer("Repaired answer."),
        attempt=1,
        model_vendor="anthropic",
        model_name="claude-sonnet-5-5",
        run_mode="batch",
        prompt="Fix the answer. " * 10,
    )
    write("t9a", "g1", OTHER_RUN, _answer("Another action's answer."), action="classify")
    yield backend.trace_store()
    backend.close()


def _keys(store, **filters):
    """The traces of every run the query selects; the current view has its own tests."""
    query = TraceQuery(**{"action": ACTION, "run": ALL_RUNS, **filters})
    return [(t["record_id"], t["attempt"]) for t in read_traces(store, query)]


EVERY = [("t1a", 0), ("t2a", 0), ("t1b", 0), ("t1b", 1)]


def test_all_reads_every_run(store):
    assert _keys(store) == EVERY


@pytest.mark.parametrize("run", [NEW_RUN, "5e6f7a8d", f" {NEW_RUN} "])
def test_a_run_is_named_by_its_id_or_its_last_characters(store, run):
    assert _keys(store, run=run) == [("t1b", 0), ("t1b", 1)]


def test_a_run_of_another_action_is_known_and_matches_nothing(store):
    assert _keys(store, run=OTHER_RUN) == []


def test_an_unknown_run_lists_the_runs_newest_first(store):
    with pytest.raises(UnknownRunError, match="matches no run") as raised:
        _keys(store, run="nope")

    assert raised.value.runs == [OTHER_RUN, NEW_RUN, OLD_RUN]


def test_a_suffix_of_two_runs_names_only_those_runs(store):
    with pytest.raises(UnknownRunError) as raised:
        _keys(store, run="d")

    assert str(raised.value) == f"--run d names more than one run: {NEW_RUN}, {OLD_RUN}"


def test_a_record_is_found_by_its_source_guid_or_its_record_id(store):
    assert _keys(store, record="g1") == [("t1a", 0), ("t1b", 0), ("t1b", 1)]
    assert _keys(store, record="t1a") == [("t1a", 0)]


def test_an_action_and_a_record_are_matched_as_the_writer_stored_them(store):
    assert _keys(store, action=f" {ACTION}\r", record="t1a\r") == [("t1a", 0)]


def test_vendor_and_model_match_in_any_case(store):
    assert _keys(store, vendor="OpenAI") == [("t1a", 0), ("t2a", 0)]
    assert _keys(store, model="CLAUDE-SONNET-5-5") == [("t1b", 0), ("t1b", 1)]


def test_run_mode_is_matched(store):
    assert _keys(store, run_mode="batch") == [("t1b", 1)]


def test_lengths_bound_the_stored_answer_and_the_prompt(store):
    assert _keys(store, max_length=0) == [("t1b", 0)]
    assert _keys(store, min_length=40) == [("t1a", 0)]
    assert _keys(store, min_prompt_length=100) == [("t1b", 1)]
    assert _keys(store, max_prompt_length=10) == []


def test_empty_finds_answers_with_no_words_and_unanswered_finds_none_recorded(store):
    assert _keys(store, answer=EMPTY) == [("t2a", 0)]
    assert _keys(store, answer=UNANSWERED) == [("t1b", 0)]


@pytest.mark.parametrize(
    ("response", "state"),
    [
        (None, UNANSWERED),
        ("", EMPTY),
        ("[]", EMPTY),
        ('[{"summary": "  "}]', EMPTY),
        ('"plain"', ANSWERED),
        ("not json", ANSWERED),
        ('{"n": 0}', ANSWERED),
    ],
)
def test_an_answer_is_judged_on_its_decoded_words(response, state):
    assert answer_state({"response_text": response}) == state


def test_grep_reads_the_decoded_text_in_any_case(store):
    assert _keys(store, grep="REPAIRED") == [("t1b", 1)]
    assert _keys(store, grep='wrote "refund now".\nsecond') == [("t1a", 0)]


def test_grep_does_not_match_a_json_key(store):
    assert _keys(store, grep="summary", grep_in=("response",)) == []


def test_grep_in_limits_where_grep_looks(store):
    assert _keys(store, grep="page of g2", grep_in=("response",)) == []
    assert _keys(store, grep="page of g2", grep_in=("prompt",)) == [("t2a", 0)]


def test_searchable_text_keeps_plain_text_and_drops_json_keys():
    assert searchable_text("C:\\Users\\ann") == "C:\\Users\\ann"
    assert searchable_text('{"path": "C:\\\\Users\\\\ann", "n": 3}') == "C:\\Users\\ann\n3"


def test_a_store_that_searches_text_itself_is_not_filtered_again():
    class Indexed:
        capabilities = frozenset({TEXT_SEARCH})

        def traces(self, query):
            return iter([{"response_text": "no match here"}])

        def runs(self, action):
            return []

    found = list(read_traces(Indexed(), TraceQuery(grep="absent", answer=EMPTY, run=ALL_RUNS)))

    assert found == [{"response_text": "no match here"}]


def test_a_query_names_what_contradicts_it():
    query = TraceQuery(action=" ", min_length=5, max_length=2, grep_in=("title",), run="")

    assert query.problems() == [
        "-A/--action needs a value",
        "--run needs a run id, 'current' or 'all'",
        "--min-length 5 is above --max-length 2",
        "--grep-in takes prompt, context, response; got title",
    ]


def test_a_query_describes_every_filter_it_holds():
    query = TraceQuery(
        action=ACTION, vendor="openai", grep="x", grep_in=("response",), answer=EMPTY, run=NEW_RUN
    )

    assert query.has_filter()
    assert query.describe() == (
        f"--vendor openai --grep x --grep-in response --empty --run {NEW_RUN}"
    )
    assert not TraceQuery(action=ACTION).has_filter()


def test_the_backend_reader_goes_through_the_store_and_keeps_to_the_record_id(tmp_path):
    backend = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    backend.initialize()
    backend.write_prompt_trace(ACTION, "t1", "First.", source_guid="g1", run_id=OLD_RUN)
    backend.write_prompt_trace(ACTION, "t2", "Second.", source_guid="t1", run_id=OLD_RUN)
    backend.write_prompt_trace(ACTION, "t1", "Again.", attempt=1, source_guid="g1", run_id=NEW_RUN)

    try:
        found = backend.get_prompt_traces(ACTION, " t1 ")
        every = backend.get_prompt_traces(ACTION)
    finally:
        backend.close()

    assert [(t["compiled_prompt"], t["attempt"]) for t in found] == [("First.", 0), ("Again.", 1)]
    assert [t["record_id"] for t in every] == ["t1", "t2", "t1"]


@pytest.mark.parametrize(
    "filters",
    [
        {"record": "g1"},
        {"record": "t1a"},
        {"vendor": "OPENAI"},
        {"model": "claude-sonnet-5-5"},
        {"run_mode": "batch"},
        {"max_length": 0},
        {"min_length": 16},
        {"min_prompt_length": 100},
        {"max_prompt_length": 30},
        {"grep": "repaired"},
        {"grep": "page of g2", "grep_in": ("prompt",)},
        {"answer": EMPTY},
        {"answer": UNANSWERED},
        {"vendor": "anthropic", "answer": UNANSWERED},
    ],
)
def test_the_python_filters_for_saved_runs_agree_with_the_store(store, filters):
    every = list(read_traces(store, TraceQuery(action=ACTION, run=ALL_RUNS)))
    query = TraceQuery(action=ACTION, run=ALL_RUNS, **filters)

    in_python = [(t["record_id"], t["attempt"]) for t in every if query.matches(t)]

    assert in_python == _keys(store, **filters)


def test_grep_finds_a_key_of_a_prompt_that_reads_as_json():
    trace = {"compiled_prompt": '{"refund_policy": "thirty days"}', "response_text": None}

    assert TraceQuery(grep="refund_policy", grep_in=("prompt",), run=ALL_RUNS).matches_content(
        trace
    )


def test_the_described_filters_quote_a_value_with_spaces():
    query = TraceQuery(action="a", grep="refund now", run="my label")

    assert query.describe() == "--grep 'refund now' --run 'my label'"


@pytest.mark.parametrize(
    "filters",
    [
        {},
        {"run": "current"},
        {"run": NEW_RUN},
        {"action": None, "vendor": "OpenAI"},
        {"min_prompt_length": 100},
        {"answer": EMPTY},
        {"answer": UNANSWERED},
        {"answer": UNANSWERED, "run": "current"},
        {"grep": "REFUND", "grep_in": ("response",)},
        {"grep": "page of g2", "grep_in": ("prompt",)},
        {"grep": "nothing like this"},
        {"grep": "repaired", "answer": EMPTY},
    ],
)
def test_count_agrees_with_the_traces_it_counts(store, filters):
    query = TraceQuery(**{"action": ACTION, "run": ALL_RUNS, **filters})

    assert count_traces(store, query) == len(list(read_traces(store, query)))


def test_count_reads_only_the_text_its_filters_need(store, monkeypatch):
    backend = store._backend
    inflated = []
    monkeypatch.setattr(backend, "decompress_trace_text", lambda value: inflated.append(value))

    for query in (
        TraceQuery(action=ACTION, run=ALL_RUNS),
        TraceQuery(action=ACTION),
        TraceQuery(action=ACTION, run=ALL_RUNS, answer=UNANSWERED),
    ):
        count_traces(store, query)
    assert inflated == []

    count_traces(store, TraceQuery(action=ACTION, run=ALL_RUNS, answer=EMPTY))
    assert len(inflated) == len(EVERY)  # the response column of each trace, nothing else


def test_a_store_that_cannot_count_is_counted_through_its_traces():
    class Plain:
        capabilities = frozenset()

        def traces(self, query):
            return iter([{"response_text": None}, {"response_text": "[]"}])

    assert count_traces(Plain(), TraceQuery(answer=EMPTY, run=ALL_RUNS)) == 1
