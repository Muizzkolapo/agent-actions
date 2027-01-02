"""The join of a router keeps the records of the other branches when a guard filters each
record of one branch. A branch that fails stops the join."""

import json

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = """\
name: w
description: x
actions:
  - route: way
    on: source.kind
    cases: {a: [draft]}
    default: [rest]
  - name: draft
    kind: tool
    impl: write
    intent: x
    schema: {text: string}
    context_scope: {observe: [source.*]}
  - name: polish
    kind: tool
    impl: write
    intent: x
    schema: {text: string}
    dependencies: [draft]
    guard: {condition: "source.id != 2", on_false: ON_FALSE}
    context_scope: {observe: [source.*, draft.*]}
  - name: rest
    kind: tool
    impl: write
    intent: x
    schema: {text: string}
    context_scope: {observe: [source.*]}
  - join: pages
    of: [polish, rest]
"""
TOOLS = """\
from agent_actions import udf_tool


@udf_tool()
def write(data):
    if data["source"].get("broken"):
        raise ValueError("broken")
    return {"text": f"text {data['source']['id']}"}
"""


def _run(root, on_false: str, rows: list[dict]):
    files = {
        "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
        "agent_workflow/w/agent_config/w.yml": WORKFLOW.replace("ON_FALSE", on_false),
        "agent_workflow/w/agent_io/staging/rows.json": json.dumps(rows),
        "tools/tools.py": TOOLS,
        "schema/.keep": "",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    done = run_agac(root, "run", "-w", "w")
    listed = run_agac(root, "records", "-w", "w", "--action", "pages")
    records = json.loads(listed.stdout) if listed.stdout.startswith("[") else []
    pages = [record["content"].get("pages") for record in records]
    return done.returncode, sorted(page["text"] for page in pages if page), done


ROWS = [{"id": 2, "kind": "a"}, {"id": 3, "kind": "b"}, {"id": 4, "kind": "b"}]


@pytest.mark.parametrize("more", [[], [{"id": 1, "kind": "a"}]])
def test_a_branch_whose_records_a_guard_filters_leaves_the_others_in_the_join(tmp_path, more):
    code, pages, said = _run(tmp_path, "filter", [*ROWS, *more])

    assert code == 0, said.stdout + said.stderr
    assert pages == [f"text {row['id']}" for row in [*more, *ROWS[1:]]]


def test_a_branch_that_fails_stops_the_join(tmp_path):
    code, pages, said = _run(tmp_path, "filter", [{**ROWS[0], "broken": True}, *ROWS[1:]])

    assert (code, pages) == (1, []), said.stdout + said.stderr


def test_a_record_that_the_last_action_of_its_branch_skips_fails_at_the_join(tmp_path):
    code, pages, said = _run(tmp_path, "skip", ROWS)

    assert (code, pages) == (3, ["text 3", "text 4"])
    assert "none of polish, rest holds an output of the record" in " ".join(
        (said.stdout + said.stderr).split()
    )
