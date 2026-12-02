"""Each row a read hands back is its own copy, sharing no nested value with another row.

Two stored rows under one identity are rebuilt from the same upstream content, and the
read copied the whole result in one pass, which keeps shared containers shared. A caller
that edited one row's upstream namespace changed the other row too. The framework gives
each row its own identity today, so no run reached this, but the read promises writable
rows and kept the promise only for rows that share nothing.
"""

from __future__ import annotations

import json

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend


def _row(content):
    return {"source_guid": "G0", "_state": "processed", "_schema_version": 1, "content": content}


def _backend(tmp_path):
    backend = SQLiteBackend(str(tmp_path / "agent_io" / "t.db"), "probe")
    backend.initialize()
    backend.save_metadata("execution_order", json.dumps(["a1", "b1"]))
    backend.save_metadata("dependency_graph", json.dumps({"a1": [], "b1": ["a1"]}))
    backend.write_target(
        "a1", "f.json", [_row({"source": {"t": 1}, "a1": {"v": 1}})], is_first_action=True
    )
    backend.write_target(
        "b1",
        "f.json",
        [
            _row({"source": {"t": 1}, "a1": {"v": 1}, "b1": {"n": 1}}),
            _row({"source": {"t": 1}, "a1": {"v": 1}, "b1": {"n": 2}}),
        ],
    )
    return backend


def test_editing_one_rows_upstream_value_leaves_the_other_row_as_stored(tmp_path):
    rows = _backend(tmp_path).read_target("b1", "f.json")

    rows[0]["content"]["a1"]["v"] = 99

    assert rows[1]["content"]["a1"] == {"v": 1}
    assert [row["content"]["b1"] for row in rows] == [{"n": 1}, {"n": 2}]


def test_a_read_for_rewrite_hands_back_rows_that_share_nothing_too(tmp_path):
    rows = _backend(tmp_path).read_target_for_rewrite("b1", "f.json")

    rows[0]["content"]["source"]["t"] = 99

    assert rows[1]["content"]["source"] == {"t": 1}
