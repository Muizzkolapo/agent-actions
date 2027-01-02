"""An action whose guard skips some records failed on each record that it asked.

What reads it never ran. The retry named only the failures, so the readers completed without
the skipped records: they had no row and no message anywhere, and no later run gave them any.
"""

import json

import pytest

from tests._support.agac_cli import run_agac

FLOW = """\
name: w
description: "Three tools"
version: "1.0.0"
actions:
  - name: a
    kind: tool
    impl: price
    intent: "Price it"
    guard: {condition: "source.n > 0", on_false: skip}
    schema: {price: integer}
    context_scope: {observe: [source.k, source.n]}
  - name: b
    kind: tool
    impl: name_it
    intent: "Name it"
    dependencies: [a]
    schema: {name: string}
    context_scope: {observe: [source.k, a.price]}
  - name: c
    kind: tool
    impl: tell
    intent: "Tell it"
    dependencies: [b]
    schema: {told: string}
    context_scope: {observe: [b.name]}
"""
TOOL = """\
from pathlib import Path

from agent_actions import udf_tool

@udf_tool()
def price(data):
    if not Path("repaired").exists():
        raise ValueError("no price list")
    return {"price": data["source"]["n"]}

@udf_tool()
def name_it(data):
    if Path("stop").exists():
        raise KeyboardInterrupt
    with Path("named").open("a") as named:
        print(data["source"]["k"], file=named)
    return {"name": data["source"]["k"]}

@udf_tool()
def tell(data):
    return {"told": data["b"]["name"]}
"""


@pytest.mark.parametrize("stopped", [False, True])
def test_the_retry_ends_as_a_run_without_the_fault(tmp_path, stopped):
    files = {
        "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
        "schema/.keep": "",
        "tools/tools.py": TOOL,
        "agent_workflow/w/agent_config/w.yml": FLOW,
        "agent_workflow/w/agent_io/staging/a.json": json.dumps(
            [{"k": "asked", "n": 1}, {"k": "skipped", "n": 0}]
        ),
        "agent_workflow/w/agent_io/staging/b.json": json.dumps([{"k": "another file", "n": 0}]),
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    first = run_agac(tmp_path, "run", "-w", "w")
    assert first.returncode == 1, first.stdout + first.stderr
    (tmp_path / "repaired").touch()

    if stopped:
        (tmp_path / "stop").touch()
        assert run_agac(tmp_path, "retry", "-w", "w").returncode == 130
        (tmp_path / "stop").unlink()
    done = run_agac(tmp_path, "retry", "-w", "w")

    said = " ".join((done.stdout + done.stderr).split())
    assert done.returncode == 0, said
    assert stopped or "2 record(s) that the failed action passed on" in said
    records = json.loads(run_agac(tmp_path, "records", "-w", "w").stdout)
    told = [r["content"]["c"]["told"] for r in records if r["_action"] == "c"]
    assert sorted(told) == ["another file", "asked", "skipped"]
    named = (tmp_path / "named").read_text().split("\n")[:-1]
    assert sorted(named) == ["another file", "asked", "skipped"], "one was answered twice"
