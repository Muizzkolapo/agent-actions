"""Two commands that both read a database source for the first time make one whole snapshot."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

import agent_actions
from agent_actions.knowledge import chunks
from agent_actions.knowledge.chunks import scan
from agent_actions.knowledge.config import load_knowledge
from tests.unit.knowledge.conftest import make_project

# Its read of the query waits, half done, until the file `go_on` is there.
OTHER_COMMAND = """
import time
from pathlib import Path
from agent_actions.input.loaders import database_source
from agent_actions.knowledge.chunks import scan
from agent_actions.knowledge.config import load_knowledge

write = database_source._write_documents

def slowly(*given):
    total = write(*given)
    Path("half_done").touch()
    while not Path("go_on").exists():
        time.sleep(0.01)
    return total

database_source._write_documents = slowly
print(scan(Path("."), "kb", load_knowledge(Path("."))["kb"]).content_digest)
"""


@pytest.fixture
def root(tmp_path):
    root = make_project(tmp_path / "p", {}, {})
    with sqlite3.connect(root / "warehouse.db") as conn:
        conn.execute("CREATE TABLE kb (id TEXT, body TEXT)")
        conn.executemany("INSERT INTO kb VALUES (?, ?)", [(str(n), "refund") for n in range(50)])
    rows = {"connection": "warehouse", "sql": "SELECT id, body FROM kb"}
    config = {
        "project_name": "kb",
        "connections": {"warehouse": {"type": "sqlite", "path": "warehouse.db"}},
        "knowledge": {"kb": {"sources": [{**rows, "text": ["body"], "id": "id"}]}},
    }
    (root / "agent_actions.yml").write_text(yaml.safe_dump(config), encoding="utf-8")
    return root


def test_a_second_first_read_waits_for_the_first(root):
    engine = str(Path(agent_actions.__file__).parents[1])
    other = subprocess.Popen(
        [sys.executable, "-c", OTHER_COMMAND],
        cwd=root,
        env={**os.environ, "PYTHONPATH": engine},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 60
        while not (root / "half_done").exists():
            assert other.poll() is None and time.monotonic() < deadline, other.communicate()
            time.sleep(0.01)
        threading.Timer(0.5, (root / "go_on").touch).start()

        found = scan(root, "kb", load_knowledge(root)["kb"])

        digest, errors = other.communicate(timeout=60)
    finally:
        other.kill()
    assert other.returncode == 0, errors
    assert digest.strip() == found.content_digest
    assert len(found.tables[0].rows) == 50


def test_a_snapshot_in_a_folder_that_cannot_be_written_is_read(root, monkeypatch):
    base = load_knowledge(root)["kb"]
    first = scan(root, "kb", base)

    def read_only(path, mode="r", **kwargs):
        if "a" in mode:
            raise PermissionError(13, "Permission denied", str(path))
        return open(path, mode, **kwargs)

    monkeypatch.setattr(chunks, "open", read_only, raising=False)

    assert scan(root, "kb", base, connect=False).content_digest == first.content_digest
