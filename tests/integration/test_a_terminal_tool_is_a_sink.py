"""A tool action marked `terminal: true` is a sink: its side effect is its output.

A tool whose real output is a file or a call to another system had to declare a schema it
never filled, and its run reported the missing output as an empty answer or as records the
tool did not return. Each run is an ``agac run``; each tool writes what it was called with to a
file beside the project, which the test reads.
"""

import json
import shutil
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

SOURCE = Path(__file__).parent / "fixtures" / "expectation_authors"
WORKFLOW = "sink"

TAG = """  - name: tag
    kind: tool
    impl: sink_tag
    intent: "Tag each page"
    schema: { t: string }
    context_scope: { observe: [source.page_id] }
"""

FILE_EXPORT = """  - name: export
    kind: tool
    impl: sink_export
    granularity: File
    terminal: true
    dependencies: [tag]
    intent: "Export the tagged pages"
    args: { label: batch-7 }
    context_scope: { observe: [tag.t] }
"""

RECORD_NOTIFY = """  - name: notify
    kind: tool
    impl: sink_notify
    terminal: true
    dependencies: [tag]
    intent: "Notify once per page"
    context_scope: { observe: [tag.t] }
"""

TOOLS = """import json
from pathlib import Path
from typing import Any

from agent_actions import udf_tool
from agent_actions.config.types import Granularity

SEEN = Path(__file__).resolve().parents[2] / "seen.jsonl"


def _saw(tool: str, **kwargs: Any) -> None:
    with SEEN.open("a") as handle:
        handle.write(json.dumps({"tool": tool, **kwargs}) + "\\n")


@udf_tool()
def sink_tag(data: dict[str, Any]) -> dict[str, Any]:
    return {"t": "tag-" + data["source"]["page_id"]}


@udf_tool(granularity=Granularity.FILE)
def sink_export(data: list[dict[str, Any]], label: str) -> None:
    _saw("sink_export", label=label, rows=sorted(row["t"] for row in data))


@udf_tool()
def sink_notify(data: dict[str, Any]) -> None:
    _saw("sink_notify", t=data["tag"]["t"])
"""

NOISE = ("did not return", "Empty object", "empty result", "empty output", "tombstone")


def _project(tmp_path, actions):
    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    directory = root / "agent_workflow" / WORKFLOW
    (directory / "agent_config").mkdir(parents=True)
    (directory / "agent_io" / "staging").mkdir(parents=True)
    (directory / "agent_config" / f"{WORKFLOW}.yml").write_text(
        f"""name: {WORKFLOW}
description: "a workflow that ends in a sink"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
actions:
{actions}"""
    )
    (directory / "agent_io" / "staging" / "pages.json").write_text(
        json.dumps(
            [{"page_id": "p0", "page_content": "a"}, {"page_id": "p1", "page_content": "b"}]
        )
    )
    (root / "tools" / WORKFLOW).mkdir(parents=True)
    (root / "tools" / WORKFLOW / "tools.py").write_text(TOOLS)
    return root


def _run(root):
    result = run_agac(root, "run", "-w", WORKFLOW, "--fresh")
    return result.returncode, " ".join((result.stdout + result.stderr).split())


def _seen(root):
    path = root / "seen.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture(autouse=True)
def _no_record_limit(monkeypatch):
    monkeypatch.delenv("AGAC_RECORD_LIMIT", raising=False)


def test_a_file_tool_marked_terminal_runs_with_no_schema_and_no_warning(tmp_path):
    root = _project(tmp_path, TAG + FILE_EXPORT)

    code, output = _run(root)

    assert code == 0, output
    assert _seen(root) == [
        {"tool": "sink_export", "label": "batch-7", "rows": ["tag-p0", "tag-p1"]}
    ]
    assert [word for word in NOISE if word in output] == [], output


def test_a_record_tool_marked_terminal_runs_once_per_record_with_no_warning(tmp_path):
    root = _project(tmp_path, TAG + RECORD_NOTIFY)

    code, output = _run(root)

    assert code == 0, output
    assert sorted(s["t"] for s in _seen(root)) == ["tag-p0", "tag-p1"]
    assert [word for word in NOISE if word in output] == [], output


def test_an_action_that_depends_on_a_terminal_action_is_refused_before_the_run(tmp_path):
    after = """  - name: after
    kind: tool
    impl: sink_tag
    dependencies: [export]
    intent: "Read the export"
    schema: { t: string }
    context_scope: { observe: [source.page_id] }
"""
    root = _project(tmp_path, TAG + FILE_EXPORT + after)

    code, output = _run(root)

    assert code != 0
    assert "Action 'after' depends on 'export', which is terminal" in output
    assert _seen(root) == []


def test_a_terminal_action_that_declares_a_schema_is_refused_at_load(tmp_path):
    root = _project(
        tmp_path,
        TAG
        + FILE_EXPORT.replace(
            "    terminal: true\n", "    terminal: true\n    schema: { o: string }\n"
        ),
    )

    code, output = _run(root)

    assert code != 0
    assert "Action 'export' is terminal, so it stores no output: remove its 'schema'" in output
    assert _seen(root) == []


def test_terminal_on_an_action_that_is_not_a_tool_is_refused_at_load(tmp_path):
    llm = """  - name: write
    model_vendor: agac-provider
    model_name: mock
    prompt: Say hi
    terminal: true
    intent: "Write"
    schema: { o: string }
    context_scope: { observe: [source.page_id] }
"""
    root = _project(tmp_path, llm)

    code, output = _run(root)

    assert code != 0
    assert "Action 'write' sets 'terminal', which only a tool action takes" in output
