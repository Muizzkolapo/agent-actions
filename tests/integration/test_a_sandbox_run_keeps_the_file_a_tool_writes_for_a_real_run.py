"""A tool that writes its own file checks ``is_sandbox_run()``, so a sandbox run keeps the
file of a real run.

agac keeps its own output apart in a sandbox run, not a file that a tool writes itself. The
tool is the ``write_report`` example of the tools reference, read from the page itself, so
the example that the docs show is the one that runs.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

REPO = Path(__file__).resolve().parents[2]
TOOLS_PAGE = REPO / "docs.agent-actions" / "docs" / "reference" / "tools" / "index.md"

WORKFLOW = "reports"

SCORE = """from agent_actions import udf_tool


@udf_tool()
def score(data):
    return {"value": data["source"]["id"]}
"""

CONFIG = """name: reports
description: "A tool writes its own report file"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  data_source: { type: local, folder: ./staging, file_type: [json] }
actions:
  - name: score
    kind: tool
    impl: score
    intent: "Score the record"
    schema: { value: string }
    context_scope: { observe: [source.*] }
  - name: write_report
    kind: tool
    impl: write_report
    intent: "Write the report file"
    dependencies: [score]
    schema: { written: string }
    context_scope: { observe: [score.value] }
"""


def _example() -> str:
    blocks = re.findall(r"```python\n(.*?)```", TOOLS_PAGE.read_text(encoding="utf-8"), re.S)
    found = [block for block in blocks if "def write_report" in block]
    assert len(found) == 1, f"{TOOLS_PAGE} must show one write_report example"
    return found[0]


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    workflow = root / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_io" / "staging").mkdir(parents=True)
    (root / "tools" / WORKFLOW).mkdir(parents=True)
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "agent_actions.yml").write_text(
        "project_name: reports\ntool_path: [tools]\nschema_path: schema\n"
    )
    (root / "tools" / WORKFLOW / "score.py").write_text(SCORE)
    (root / "tools" / WORKFLOW / "write_report.py").write_text(_example())
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(CONFIG)
    (workflow / "agent_io" / "staging" / "items.json").write_text(json.dumps([{"id": "A-1"}]))
    return root


def _run(root: Path, *extra: str) -> str:
    result = run_agac(root, "run", "-w", WORKFLOW, "-u", "tools", *extra)
    output = " ".join((result.stdout + result.stderr).split())
    assert result.returncode == 0, output
    return output


@pytest.fixture(autouse=True)
def _no_record_limit(monkeypatch):
    monkeypatch.delenv("AGAC_RECORD_LIMIT", raising=False)


def test_a_sandbox_run_writes_its_own_file_and_keeps_the_real_one(tmp_path):
    root = _project(tmp_path)
    real = root / "out" / "result.json"
    sandbox = root / "out" / "sandbox" / "result.json"

    _run(root)
    assert json.loads(real.read_text()) == {"value": "A-1"}
    assert not sandbox.exists()
    # Mark the real file, so a sandbox write to it would show.
    real.write_text('{"value": "real run"}')

    _run(root, "--sandbox")

    assert real.read_text() == '{"value": "real run"}'
    assert json.loads(sandbox.read_text()) == {"value": "A-1"}
