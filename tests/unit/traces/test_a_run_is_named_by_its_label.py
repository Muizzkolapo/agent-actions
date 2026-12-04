"""A run can carry a label people read; agac takes it wherever it takes a run id."""

import pytest

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.query import ALL_RUNS, TraceQuery
from agent_actions.traces.store import UnknownRunError, read_traces, resolve_run

OLD = "run_wf_1a2b3c4d"
NEW = "run_wf_5e6f7a8b"


@pytest.fixture
def backend(tmp_path):
    b = SQLiteBackend(str(tmp_path / "wf.db"), workflow_name="wf")
    b.initialize()
    for run_id in (OLD, NEW):
        b.write_prompt_trace("summarize", f"t-{run_id}", "prompt", run_id=run_id)
    yield b
    b.close()


def test_a_store_written_before_labels_gets_its_table_when_a_run_begins(backend):
    backend.connection.execute("DROP TABLE run_label")
    backend.connection.execute("DROP INDEX idx_trace_action_run")
    assert backend.run_labels() == {}

    backend.begin_run(NEW, "shorter-prompt")
    backend.begin_run(OLD)

    assert backend.run_labels() == {NEW: "shorter-prompt"}
    indexes = {row[1] for row in backend.connection.execute("PRAGMA index_list(prompt_trace)")}
    assert "idx_trace_action_run" in indexes


def test_runs_list_their_labels_newest_first(backend):
    backend.begin_run(OLD, "baseline")

    runs = backend.trace_store().runs(None)

    assert [(info.run_id, info.label, info.traces) for info in runs] == [
        (NEW, None, 1),
        (OLD, "baseline", 1),
    ]
    assert runs[1].name() == f"{OLD} (baseline)"


def test_a_label_reads_as_its_run(backend):
    backend.begin_run(OLD, "baseline")
    store = backend.trace_store()

    assert resolve_run(store, " baseline ").run_id == OLD
    found = list(read_traces(store, TraceQuery(action="summarize", run="baseline")))
    assert [t["run_id"] for t in found] == [OLD]


def test_a_label_names_every_run_that_carries_it(backend):
    # Each pass of `agac run --label try --wait` is a run with the label.
    backend.begin_run(OLD, "try")
    backend.begin_run(NEW, "try")

    resolved = resolve_run(backend.trace_store(), "try")
    found = list(read_traces(backend.trace_store(), TraceQuery(action="summarize", run="try")))

    assert resolved.run_ids == (NEW, OLD)
    assert resolved.note == f"--run try names 2 runs; reading all of them: {NEW}, {OLD}"
    assert [t["run_id"] for t in found] == [OLD, NEW]


def test_an_unknown_run_lists_the_runs_by_name(backend):
    backend.begin_run(OLD, "baseline")

    with pytest.raises(UnknownRunError) as raised:
        resolve_run(backend.trace_store(), "nope")

    assert str(raised.value).endswith(f"newest first: {NEW}, {OLD} (baseline)")


def test_an_exact_id_wins_over_a_label_that_equals_it(backend):
    backend.begin_run(OLD, NEW)

    assert resolve_run(backend.trace_store(), NEW).run_id == NEW
    assert len(list(read_traces(backend.trace_store(), TraceQuery(run=ALL_RUNS)))) == 2


def test_a_store_error_other_than_a_missing_table_is_not_hidden(backend, monkeypatch):
    import sqlite3

    class Locked:
        def execute(self, *args):
            raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(type(backend), "connection", property(lambda self: Locked()))

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        backend.run_labels()
