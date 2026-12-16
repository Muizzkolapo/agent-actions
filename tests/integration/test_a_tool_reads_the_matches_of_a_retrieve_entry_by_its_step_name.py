"""A tool reads the matches of a ``context_scope.retrieve`` entry under its step name.

``write_reply`` is a tool action with the entry ``help`` (``from: summarize``), whose step is
``write_reply__help``. The tool is the ``use_matches`` example of the knowledge guide, read
from the guide itself, so the example that the docs show is the one that runs. A tool that
reads ``data["retrieve"]`` instead is warned before the run, and the warning names the key.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent_actions.config.project_paths import ProjectPathsFactory
from agent_actions.storage import get_storage_backend
from tests._support.agac_cli import run_agac

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs.agent-actions" / "docs" / "guides" / "knowledge.md"
SKILL = REPO / "agent_actions" / "skills" / "agac-agent-skills" / "references"
SKILL_REFERENCE = SKILL / "knowledge-retrieval.md"

WORKFLOW = "replies"

TICKETS = [
    {"id": "T-1", "text": "I was charged twice for my invoice."},
    {"id": "T-2", "text": "My invoice shows a double charge."},
    {"id": "T-3", "text": "The app crashes when I upload a photo."},
    {"id": "T-4", "text": "Uploading a photo makes the app crash."},
]

SUMMARIZE = """from typing import Any

from agent_actions import udf_tool


@udf_tool()
def summarize(data: dict[str, Any]) -> dict[str, Any]:
    source = data["source"]
    return {"ticket_id": source["id"], "summary": source["text"]}
"""

READS_RETRIEVE = """from agent_actions import udf_tool


@udf_tool()
def use_matches(data):
    found = data.get("retrieve") or {}
    return {"top": [m["id"] for m in found.get("matches", [])]}
"""

SUMMARY_SCHEMA = """name: summary
fields:
  - {id: ticket_id, type: string, required: true}
  - {id: summary, type: string, required: true}
"""

REPLY_SCHEMA = """name: reply
fields:
  - id: top
    type: array
    items: {type: string}
    required: true
"""

CONFIG = """name: replies
description: "A tool reads the matches of its retrieve entry"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  data_source: { type: local, folder: ./staging, file_type: [json] }
actions:
  - name: summarize
    kind: tool
    impl: summarize
    intent: "Summarize the ticket"
    schema: summary
    context_scope: { observe: [source.*] }
  - name: write_reply
    kind: tool
    impl: use_matches
    intent: "List the similar tickets"
    dependencies: [summarize]
    schema: reply
    context_scope:
      observe: [summarize.ticket_id]
      retrieve:
        help:
          from: summarize
          text: [summary]
          id: ticket_id
          query: [summarize.summary]
          top_k: 2
"""


def _example(path: Path) -> str:
    """The ``use_matches`` code block of a doc page."""
    blocks = re.findall(r"```python\n(.*?)```", path.read_text(encoding="utf-8"), re.S)
    found = [block for block in blocks if "def use_matches" in block]
    assert len(found) == 1, f"{path} must show one use_matches example"
    return found[0]


def _project(tmp_path: Path, tool: str) -> Path:
    root = tmp_path / "project"
    workflow = root / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_io" / "staging").mkdir(parents=True)
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "tools" / WORKFLOW).mkdir(parents=True)
    (root / "agent_actions.yml").write_text(
        "project_name: replies\ntool_path: [tools]\nschema_path: schema\n"
    )
    (root / "schema" / WORKFLOW / "summary.yml").write_text(SUMMARY_SCHEMA)
    (root / "schema" / WORKFLOW / "reply.yml").write_text(REPLY_SCHEMA)
    (root / "tools" / WORKFLOW / "summarize.py").write_text(SUMMARIZE)
    (root / "tools" / WORKFLOW / "use_matches.py").write_text(tool)
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(CONFIG)
    (workflow / "agent_io" / "staging" / "tickets.json").write_text(json.dumps(TICKETS))
    return root


def _run(root: Path) -> str:
    result = run_agac(root, "run", "-w", WORKFLOW, "-u", "tools")
    output = " ".join((result.stdout + result.stderr).split())
    assert result.returncode == 0, output
    return output


def _tops(root: Path) -> dict[str, list[str]]:
    """Each ticket's ``top``, as ``write_reply`` wrote it."""
    paths = ProjectPathsFactory.create_project_paths(
        WORKFLOW, WORKFLOW, auto_create=False, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=WORKFLOW)
    backend.initialize()
    try:
        return {
            row["content"]["source"]["id"]: row["content"]["write_reply"]["top"]
            for path in backend.list_target_files("write_reply")
            for row in backend.read_target("write_reply", path)
        }
    finally:
        backend.close()


@pytest.fixture(autouse=True)
def _no_record_limit(monkeypatch):
    monkeypatch.delenv("AGAC_RECORD_LIMIT", raising=False)


def test_the_guide_and_the_skill_show_the_same_example():
    assert _example(GUIDE) == _example(SKILL_REFERENCE)


def test_the_example_of_the_guide_reads_the_matches(tmp_path):
    example = _example(GUIDE)
    root = _project(tmp_path, f"from agent_actions import udf_tool\n\n\n{example}")

    output = _run(root)

    assert "bus namespaces" not in output
    tops = _tops(root)
    assert sorted(tops) == ["T-1", "T-2", "T-3", "T-4"]
    assert tops["T-1"][0] == "T-2"
    assert tops["T-3"][0] == "T-4"
    for ticket, ids in tops.items():
        assert ticket not in ids


def test_a_tool_that_reads_retrieve_is_told_the_key_before_the_run(tmp_path):
    root = _project(tmp_path, READS_RETRIEVE)

    output = _run(root)

    assert "Pre-flight: bus namespaces — 1 warning(s)" in output
    assert "use_matches: reads bus namespace 'retrieve' which is not an action name" in output
    assert "under its step name '<action>__<entry>'" in output
    assert "data['write_reply__help']['matches']" in output
    assert output.index("bus namespaces") < output.index("Step 1/")
    # The read finds nothing: this is the silent failure that the warning names.
    assert set(map(tuple, _tops(root).values())) == {()}
