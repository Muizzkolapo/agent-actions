"""A `where` number past SQLite's 64 bits is compared by its digits, as a smaller one is."""

import json

import pytest

from tests.unit.knowledge.conftest import find, make_project

MOST = 9223372036854775807


@pytest.mark.parametrize("asked", [MOST, MOST + 1, -MOST - 2, 10**30])
@pytest.mark.parametrize("written", [int, str])
@pytest.mark.parametrize("as_text", [False, True])
def test_the_record_with_the_same_number_is_found(tmp_path, asked, written, as_text):
    records = [{"q": f"refund {n}", "order": written(n)} for n in (asked, asked + 1, 7)]
    base = {"sources": [{"path": "knowledge/a.json", "text": "q", "metadata": ["order"]}]}
    root = make_project(tmp_path / "p", {"knowledge/a.json": json.dumps(records)}, {"kb": base})

    value = str(asked) if as_text else asked
    found = find(root, "kb", {"keyword": 1.0}, "refund", where={"order": value})["matches"]

    assert [m["text"] for m in found] == [f"refund {asked}"]
