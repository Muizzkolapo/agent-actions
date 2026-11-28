"""A staged file deleted while its batch is out leaves no disposition behind (#1939).

Its records are forgotten before the batch is collected; the collect then wrote a
disposition for each, and the pass that deletes the file kept them. An action then
counted, and `agac retry` could name, records no staged file holds.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from tests._support.agac_cli import run_agac
from tests.integration.test_a_staged_input_change_and_fresh_while_a_batch_is_open import (
    WORKFLOW,
    _actions,
    _collect,
    _project,
    _run,
    _stage,
)


def _disposed(root, action: str, disposition: str = "%") -> set[str]:
    """The record ids *action* holds a disposition for, read from the sandbox store."""
    store = root / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.sandbox.db"
    with sqlite3.connect(store) as db:
        rows = db.execute(
            "SELECT record_id FROM record_disposition"
            " WHERE action_name = ? AND disposition LIKE ?",
            (action, disposition),
        ).fetchall()
    return {record_id for (record_id,) in rows}


def _records(root, action: str) -> set[str]:
    result = run_agac(
        root, "records", "-w", WORKFLOW, "--sandbox", "-A", action, "--field", "source_guid"
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return set(json.loads(result.stdout))


@pytest.mark.parametrize("shape", ["tag_after_a_tool", "tag_first"])
def test_no_action_keeps_a_disposition_for_a_record_of_the_deleted_file(tmp_path, shape):
    root = _project(tmp_path, shape)
    code, output = _run(root)
    assert code == 4, output
    (root / "agent_workflow" / WORKFLOW / "agent_io" / "staging" / "b.json").unlink()

    assert _collect(root)[-1] == 0

    for action in _actions(root):
        assert _disposed(root, action) == _records(root, action), action


def _with_a_guard(root):
    """tag filters a record whose n is 5."""
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(
        config.read_text().replace(
            "    prompt: $bat.Tag\n",
            "    prompt: $bat.Tag\n    guard: { condition: 'step1.n != 5', on_false: filter }\n",
        )
    )


def _staging(root):
    return root / "agent_workflow" / WORKFLOW / "agent_io" / "staging"


@pytest.mark.parametrize(
    "b_records",
    [[{"id": "b1", "n": 3}, {"id": "b2", "n": 5}], [{"id": "b2", "n": 5}]],
    ids=["one-filtered", "all-filtered"],
)
def test_a_record_the_guard_filtered_in_the_deleted_file_keeps_no_disposition(tmp_path, b_records):
    """A filtered record holds no row: its file's context map names it, or nothing does
    when every record of the file was filtered and no batch went (#1941)."""
    root = _project(tmp_path, "tag_after_a_tool")
    _with_a_guard(root)
    _stage(root, "b.json", b_records)
    code, output = _run(root)
    assert code == 4, output
    assert len(_disposed(root, "tag", "filtered")) == 1, "the premise: tag filtered b2"
    (_staging(root) / "b.json").unlink()

    assert _collect(root)[-1] == 0

    for action in _actions(root):
        assert _disposed(root, action) == _records(root, action), action


def test_a_filtered_record_that_moved_to_a_kept_file_keeps_its_disposition(tmp_path):
    """The kept file's guard filters it again, and no batch goes for it."""
    root = _project(tmp_path, "tag_after_a_tool")
    _with_a_guard(root)
    _stage(root, "b.json", [{"id": "b1", "n": 3}, {"id": "b2", "n": 5}])
    code, output = _run(root)
    assert code == 4, output
    filtered = _disposed(root, "tag", "filtered")
    assert len(filtered) == 1, "the premise: tag filtered b2"
    (_staging(root) / "b.json").unlink()
    _stage(root, "a.json", [{"id": "a1", "n": 1}, {"id": "a2", "n": 2}, {"id": "b2", "n": 5}])

    assert _collect(root)[-1] == 0

    assert _disposed(root, "tag", "filtered") == filtered
