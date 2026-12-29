"""A record that its branch split into several: each part goes on."""

import json

from tests._support.agac_cli import run_agac

WORKFLOW = """\
name: w
description: x
actions:
  - route: way
    on: source.kind
    cases: {long: [cut]}
    default: [whole]
  - {name: cut, kind: tool, impl: cut, intent: x, schema: {text: string},
     context_scope: {observe: [source.*]}}
  - {name: shout, kind: tool, impl: shout, intent: x, schema: {text: string},
     dependencies: [cut], context_scope: {observe: [cut.text]}}
  - {name: whole, kind: tool, impl: whole, intent: x, schema: {text: string},
     context_scope: {observe: [source.*]}}
  - join: pages
    of: [shout, whole]
  - {name: last, kind: tool, impl: last, intent: x, schema: {text: string},
     dependencies: [pages], context_scope: {observe: [pages.text]}}
"""
TOOLS = """\
from agent_actions import udf_tool


@udf_tool()
def cut(data):
    return [{"text": part} for part in data["source"]["text"].split()]


@udf_tool()
def shout(data):
    return {"text": data["cut"]["text"] + "!"}


@udf_tool()
def whole(data):
    return {"text": data["source"]["text"]}


@udf_tool()
def last(data):
    return {"text": data["pages"]["text"]}
"""


def test_each_part_of_a_record_that_a_branch_split_is_joined(tmp_path):
    rows = [{"kind": "long", "text": "a b"}, {"kind": "short", "text": "c d"}]
    for name, text in {
        "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
        "agent_workflow/w/agent_config/w.yml": WORKFLOW,
        "agent_workflow/w/agent_io/staging/rows.json": json.dumps(rows),
        "tools/tools.py": TOOLS,
        "schema/.keep": "",
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)

    done = run_agac(tmp_path, "run", "-w", "w")
    assert done.returncode == 0, done.stdout + done.stderr

    stored = json.loads(run_agac(tmp_path, "records", "-w", "w", "--action", "last").stdout)
    assert sorted(r["content"]["last"]["text"] for r in stored) == ["a!", "b!", "c d"]
