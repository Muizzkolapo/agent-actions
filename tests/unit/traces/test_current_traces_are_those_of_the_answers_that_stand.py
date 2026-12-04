"""The current view keeps the traces of the answers that stand, and of the records still open.

Each case is one the plain "newest run of each source_guid" rule gets wrong.
"""

import json

import pytest

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.query import ALL_RUNS, TraceQuery

ACTION = "judge"
RUN_A = "run_wf_aaaaaaaa"
RUN_B = "run_wf_bbbbbbbb"


@pytest.fixture
def backend(tmp_path):
    b = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    b.initialize()
    b.save_metadata("execution_order", json.dumps([ACTION]))
    b.save_metadata("dependency_graph", json.dumps({ACTION: []}))
    yield b
    b.close()


def _trace(b, record_id, guid, run_id, response="answer", attempt=0, action=ACTION, vendor=None):
    b.write_prompt_trace(
        action,
        record_id,
        f"prompt of {record_id} attempt {attempt}",
        response_text=None if response is None else json.dumps({"a": response}),
        attempt=attempt,
        source_guid=guid,
        run_id=run_id,
        model_vendor=vendor,
    )


def _stored(b, *rows):
    b.write_target(
        ACTION,
        "f.json",
        [
            {
                "source_guid": guid,
                "target_id": target_id,
                "parent_target_id": parent,
                "_state": "processed",
                "_schema_version": 1,
                "content": {ACTION: {"a": "x"}},
            }
            for guid, target_id, parent in rows
        ],
        force_full=True,
    )


def _current(b, action=ACTION):
    return [
        (t["record_id"], t["attempt"], t["run_id"])
        for t in b.trace_store().traces(TraceQuery(action=action))
    ]


def test_every_round_of_a_batch_repair_is_current_though_a_later_run_wrote_it(backend):
    _trace(backend, "t1", "g1", RUN_A, response=None)
    _trace(backend, "t1", "g1", RUN_B, attempt=1)
    _stored(backend, ("g1", "t1", None))

    assert _current(backend) == [("t1", 0, RUN_A), ("t1", 1, RUN_B)]


def test_a_later_prompt_that_got_no_answer_does_not_hide_the_answer_that_stands(backend):
    _trace(backend, "t1", "g1", RUN_A)
    _trace(backend, "t1-again", "g1", RUN_B, response=None)
    _stored(backend, ("g1", "t1", None))

    assert _current(backend) == [("t1", 0, RUN_A)]
    assert len(list(backend.trace_store().traces(TraceQuery(action=ACTION, run=ALL_RUNS)))) == 2


def test_the_records_a_re_split_replaced_are_not_current(backend):
    _trace(backend, "old-child", "x-old", RUN_A)
    _trace(backend, "new-child", "x-new", RUN_B)
    _stored(backend, ("x-new", "new-child", "input-1"))

    assert _current(backend) == [("new-child", 0, RUN_B)]


def test_an_expanded_record_finds_its_trace_by_its_parent(backend):
    _trace(backend, "input-1", "g1", RUN_A)
    _stored(backend, ("c1", "child-1", "input-1"), ("c2", "child-2", "input-1"))

    assert _current(backend) == [("input-1", 0, RUN_A)]


def test_a_failed_record_of_an_older_run_stays_current_while_the_store_tracks_it(backend):
    _trace(backend, "t1", "g1", RUN_A, response=None)
    _trace(backend, "t2", "g2", RUN_B)
    _stored(backend, ("g2", "t2", None))
    backend.set_disposition(ACTION, "g1", "failed", reason="refused")

    assert _current(backend) == [("t1", 0, RUN_A), ("t2", 0, RUN_B)]


def test_an_unstored_record_of_the_newest_run_is_current_with_only_its_newest_preparation(
    backend,
):
    _trace(backend, "t1", "g1", RUN_A, response=None)
    _trace(backend, "t1-again", "g1", RUN_B, response=None)

    assert _current(backend) == [("t1-again", 0, RUN_B)]


def test_current_is_decided_for_each_action_without_dash_a(backend):
    _trace(backend, "t1", "g1", RUN_A)
    _trace(backend, "t9", "g1", RUN_B, action="other")
    _stored(backend, ("g1", "t1", None))

    found = list(backend.trace_store().traces(TraceQuery(record="g1")))

    assert [(t["action_name"], t["record_id"]) for t in found] == [(ACTION, "t1"), ("other", "t9")]


def test_the_vs_code_preview_lists_the_current_traces_newest_first(backend):
    _trace(backend, "t1", "g1", RUN_A)
    _trace(backend, "t1-again", "g1", RUN_B, response=None)
    _trace(backend, "t2", "g2", RUN_B)
    _stored(backend, ("g1", "t1", None), ("g2", "t2", None))

    page = backend.preview_prompt_traces(ACTION, limit=1)

    assert page["total_count"] == 2
    assert [t["record_id"] for t in page["records"]] == ["t2"]
    assert [
        t["record_id"] for t in backend.preview_prompt_traces(ACTION, offset=1)["records"]
    ] == ["t1"]


def test_a_new_preparation_of_a_record_id_keeps_the_older_run_as_history(backend):
    _trace(backend, "t1", "g1", RUN_A, response=None)
    _trace(backend, "t1", "g1", RUN_A, attempt=1)
    _trace(backend, "t1", "g1", RUN_B, response=None)
    _stored(backend, ("g1", "t1", None))

    backend.update_prompt_trace_response(ACTION, "t1", json.dumps({"a": "new"}))

    every = backend.get_prompt_traces(ACTION)
    assert [(t["record_id"], t["attempt"], t["run_id"]) for t in every] == [
        (f"t1~{RUN_A}", 0, RUN_A),
        (f"t1~{RUN_A}", 1, RUN_A),
        ("t1", 0, RUN_B),
    ]
    assert every[2]["response_text"] == json.dumps({"a": "new"})
    assert every[1]["response_text"] == json.dumps({"a": "answer"})
    assert _current(backend) == [("t1", 0, RUN_B)]


def test_a_later_repair_round_of_the_same_preparation_is_not_renamed(backend):
    _trace(backend, "t1", "g1", RUN_A, response=None)
    _trace(backend, "t1", "g1", RUN_B, attempt=1)

    assert [t["record_id"] for t in backend.get_prompt_traces(ACTION)] == ["t1", "t1"]


def test_a_failed_rename_still_writes_the_new_trace(backend):
    # A row already holds the name the rename would give, as after a restored backup.
    _trace(backend, "t1-copy", "g1", RUN_A)
    backend.connection.execute(
        "UPDATE prompt_trace SET record_id = ? WHERE record_id = 't1-copy'", (f"t1~{RUN_A}",)
    )
    _trace(backend, "t1", "g1", RUN_A)

    _trace(backend, "t1", "g1", RUN_B, response=None)

    assert [(t["record_id"], t["run_id"]) for t in backend.get_prompt_traces(ACTION)] == [
        (f"t1~{RUN_A}", RUN_A),
        ("t1", RUN_B),
    ]


def test_a_preview_page_ends_on_each_record_s_last_attempt(backend):
    _trace(backend, "t1", "g1", RUN_A, response=None)
    _trace(backend, "t1", "g1", RUN_A, attempt=1)
    _stored(backend, ("g1", "t1", None))

    page = backend.preview_prompt_traces(ACTION)

    assert [t["attempt"] for t in page["records"]] == [0, 1]


def test_the_summary_counts_only_the_current_traces(backend):
    backend.write_prompt_trace(ACTION, "t1", "x" * 2000, source_guid="g1", run_id=RUN_A)
    backend.write_prompt_trace(ACTION, "t1", "y" * 500, source_guid="g1", run_id=RUN_B)
    _stored(backend, ("g1", "t1", None))

    summary = backend.get_prompt_trace_summary(ACTION)

    assert summary["trace_count"] == 1
    assert summary["avg_prompt_length"] == 500
    assert summary["compiled_prompt"] == "y" * 500


def test_an_unreadable_output_file_counts_as_not_stored(backend, monkeypatch, caplog):
    from agent_actions.errors.processing import SerializationError

    _trace(backend, "t1", "g1", RUN_A)
    _trace(backend, "t2", "g2", RUN_B)
    _stored(backend, ("g1", "t1", None))

    def unreadable(action, path):
        raise SerializationError("bad row")

    monkeypatch.setattr(backend, "_read_target_raw", unreadable)

    assert _current(backend) == [("t2", 0, RUN_B)]
    assert "Cannot read judge/f.json" in caplog.text


def test_current_is_worked_out_only_for_actions_with_a_matching_row(backend, monkeypatch):
    _trace(backend, "t1", "g1", RUN_A)
    _trace(backend, "t9", "g9", RUN_A, action="other", vendor="anthropic")
    store = backend.trace_store()
    worked_out = []
    real = store._work_out_current_ids
    monkeypatch.setattr(
        store, "_work_out_current_ids", lambda action: worked_out.append(action) or real(action)
    )

    list(store.traces(TraceQuery(vendor="anthropic")))
    list(store.traces(TraceQuery(vendor="anthropic")))

    assert worked_out == ["other"]
