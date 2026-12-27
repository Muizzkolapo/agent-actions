"""A record that a guard skipped reaches the action below, also when every other record of its
file failed. The file was not stored then, and the skipped record was gone without a word."""

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = """\
name: w
description: x
version: "1.0.0"
actions:
  - {name: read, kind: tool, impl: read, intent: "The record", schema: {size: number},
     context_scope: {observe: [source.size]}}
  - {name: check, kind: tool, impl: check, granularity: GRANULARITY, dependencies: [read],
     intent: "It refuses a record of size 0", schema: {size: number},
     guard: {condition: "read.size < 9", on_false: skip}, context_scope: {observe: [read.size]}}
  - {name: end, kind: tool, impl: read, dependencies: [check], intent: "The end",
     schema: {size: number}, context_scope: {observe: [source.size, "check.size?"]}}
"""
TOOLS = """\
from agent_actions import udf_tool
from agent_actions.config.schema import Granularity


@udf_tool()
def read(data):
    return {"size": data["source"]["size"]}


@udf_tool(granularity=Granularity.GRANULARITY)
def check(data):
    if isinstance(data, list):
        return [record for record in data if record["size"]]
    if not data["read"]["size"]:
        raise ValueError("size 0")
    return data["read"]
"""


@pytest.mark.parametrize("granularity", ["record", "file"])
def test_the_skipped_record_is_answered_below(tmp_path: Path, granularity: str):
    flow = tmp_path / "agent_workflow/w"
    for folder in (flow / "agent_config", flow / "agent_io/staging", tmp_path / "tools"):
        folder.mkdir(parents=True)
    (tmp_path / "agent_actions.yml").write_text("schema_path: schema\ntool_path: [tools]\n")
    (tmp_path / "tools/t.py").write_text(TOOLS.replace("GRANULARITY)", f"{granularity.upper()})"))
    (flow / "agent_config/w.yml").write_text(WORKFLOW.replace("GRANULARITY", granularity))
    for name, sizes in (("a", (0, 9)), ("b", (1, 2))):
        rows = [{"size": size} for size in sizes]
        (flow / f"agent_io/staging/{name}.json").write_text(json.dumps(rows))

    ran = run_agac(tmp_path, "run", "-w", "w")

    assert ran.returncode == 3, ran.stdout + ran.stderr
    read = json.loads(run_agac(tmp_path, "records", "-w", "w", "-A", "end").stdout)
    sizes = [r["content"]["end"]["size"] for r in read if r["_state"] == "processed"]
    assert sizes == [9, 1, 2]
