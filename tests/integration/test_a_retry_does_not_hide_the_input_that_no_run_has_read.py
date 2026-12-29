"""A retry of a first run that failed leaves the rest of the input to the next run.

The completion of the retry was stamped with the limits and the staged input of the retry
itself. So the records that `--record-limit` held back, and the rows staged after the
failure, looked answered: each later run said "already complete" without them.
"""

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

FLOW = """\
name: w
description: "Two tools"
version: "1.0.0"
actions:
  - name: copy
    kind: tool
    impl: copy
    intent: "Copy a number"
    schema: {n: integer}
    context_scope: {observe: [source.n]}
  - name: after
    kind: tool
    impl: after
    dependencies: [copy]
    intent: "Read the copy"
    schema: {n: integer}
    context_scope: {observe: [copy.n]}
"""
TOOL = """\
import os

from agent_actions import udf_tool

@udf_tool()
def copy(data):
    if data["source"]["n"] == 1 and os.path.exists("DOWN"):
        raise ValueError("the service is down")
    return {"n": data["source"]["n"]}

@udf_tool()
def after(data):
    return {"n": data["copy"]["n"]}
"""
ONE, REST = {"a.json": [1]}, {"b.json": [2, 3]}
# The walk goes on past a file that failed, so `--file-limit` was right before.
CASES = {
    "--record-limit": (["--record-limit", "1"], {"a.json": [1, 2, 3]}, {}),
    "--file-limit": (["--file-limit", "1"], {**ONE, **REST}, {}),
    "a row added": ([], ONE, {"a.json": [1, 2, 3]}),
    "a file added": ([], ONE, REST),
}


@pytest.mark.parametrize(("limit", "first", "later"), CASES.values(), ids=CASES)
def test_the_next_run_answers_what_the_failed_run_never_read(
    tmp_path: Path, limit: list[str], first: dict[str, list[int]], later: dict[str, list[int]]
) -> None:
    staging = "agent_workflow/w/agent_io/staging"

    def stage(files: dict[str, list[int]]) -> None:
        for name, numbers in files.items():
            write(f"{staging}/{name}", json.dumps([{"n": n} for n in numbers]))

    def write(name: str, text: str) -> None:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)

    write("agent_actions.yml", "schema_path: schema\ntool_path: [tools]\n")
    write("agent_workflow/w/agent_config/w.yml", FLOW)
    write("tools/tools.py", TOOL)
    write("schema/.keep", "")
    write("DOWN", "")
    stage(first)

    assert run_agac(tmp_path, "run", "-w", "w", *limit).returncode != 0
    (tmp_path / "DOWN").unlink()
    stage(later)
    assert run_agac(tmp_path, "retry", "-w", "w").returncode == 0
    last = run_agac(tmp_path, "run", "-w", "w")
    assert last.returncode == 0, last.stdout + last.stderr

    for action in ("copy", "after"):
        records = run_agac(tmp_path, "records", "-w", "w", "-A", action)
        assert sorted(r["content"][action]["n"] for r in json.loads(records.stdout)) == [1, 2, 3]
