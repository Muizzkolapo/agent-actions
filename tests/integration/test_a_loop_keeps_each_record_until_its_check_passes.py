"""A record leaves a loop when its `until` holds or when the limit ends it, and in no other way:
a check that gave no verdict runs the record again, and a guard that filters each record of an
iteration takes none of the records that left before it."""

import json

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = """\
name: w
description: x
actions:
  - name: page
    kind: tool
    impl: page
    intent: x
    schema: {id: integer}
    context_scope: {observe: [source.*]}
  - loop: round
    include: check_round
    max_iterations: 3
    inputs: {page: page}
    feedback: {prior: check}
    until: check.passed == true
    result: check
"""
BRANCH = """\
branch: check_round
description: x
inputs: {page: x, prior: x}
outputs: [check]
actions:
  - name: work
    kind: tool
    impl: work
    intent: x
    schema: {turn: integer}
    dependencies: [page]
    context_scope: {observe: [page.id, prior.*]}
  - name: check
    kind: tool
    impl: check
    intent: x
    schema:
      name: check
      fields:
        - {id: turn, type: integer, required: true}
        - {id: passed, type: boolean}
    dependencies: [work]
    context_scope: {observe: [work.turn, source.verdicts]}
"""
TOOLS = """\
from agent_actions import udf_tool


@udf_tool()
def page(data):
    return {"id": data["source"]["id"]}


@udf_tool()
def work(data):
    return {"turn": (data.get("prior") or {}).get("turn", 0) + 1}


@udf_tool()
def check(data):
    turn = data["work"]["turn"]
    passed = data["source"]["verdicts"][turn - 1]
    return {"turn": turn} if passed is None else {"turn": turn, "passed": passed}
"""
ROWS = [
    {"id": 1, "verdicts": [True]},
    {"id": 2, "verdicts": [None, True]},
    {"id": 3, "verdicts": [None, False, None]},
]


def _rounds(
    root,
    branch: str,
    project: str = "",
    tools: str = TOOLS,
    until: str = "check.passed == true",
) -> tuple[int, dict[int, dict], str]:
    files = {
        "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n" + project,
        "knowledge/kb/a.md": "# One\n\nAn article.\n",
        "agent_workflow/w/agent_config/w.yml": WORKFLOW.replace("check.passed == true", until),
        "agent_workflow/w/agent_io/staging/rows.json": json.dumps(ROWS),
        "branches/check_round.yml": branch,
        "tools/tools.py": tools,
        "schema/.keep": "",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    done = run_agac(root, "run", "-w", "w")
    listed = run_agac(root, "records", "-w", "w", "--action", "round").stdout
    contents = [record["content"] for record in json.loads(listed if listed[:1] == "[" else "[]")]
    rounds = {content["source"]["id"]: content["round"] for content in contents}
    return done.returncode, rounds, done.stdout + done.stderr


def test_a_check_that_gives_no_verdict_runs_the_record_again(tmp_path):
    code, rounds, said = _rounds(tmp_path, BRANCH)

    assert code == 0, said
    assert rounds == {
        1: {"turn": 1, "passed": True},
        2: {"turn": 2, "passed": True},
        3: {"turn": 3},
    }


def test_an_iteration_whose_records_a_guard_filters_takes_no_record_that_left_before(tmp_path):
    guard = '    guard: {condition: "work.turn == 1", on_false: filter}\n'
    code, rounds, said = _rounds(tmp_path, BRANCH + guard)

    assert code == 0, said
    assert rounds == {1: {"turn": 1, "passed": True}}


def test_the_join_of_a_loop_takes_no_judge_from_the_workflow(tmp_path):
    """The load refused the workflow: the join that it writes itself has no model to ask."""
    judge = "{id: ok, type: llm_judge, field: turn, params: {rule: A number}}"
    defaults = f"""\
description: x
defaults:
  model_vendor: agac-provider
  model_name: mock
  expect: {{repair: none, expectations: [{judge}]}}
"""
    files = {
        "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
        "agent_workflow/w/agent_config/w.yml": WORKFLOW.replace("description: x\n", defaults, 1),
        "agent_workflow/w/agent_io/staging/rows.json": json.dumps(ROWS),
        "branches/check_round.yml": BRANCH.replace(
            "    kind: tool\n    impl: work\n", "    prompt: $p.Count\n"
        ),
        "prompt_store/p.md": "{prompt Count}\nCount from {{ page.id }}.\n{end_prompt}\n",
        "tools/tools.py": TOOLS,
        "schema/.keep": "",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)

    done = run_agac(tmp_path, "expect", "list", "-w", "w", "--json")

    assert done.returncode == 0, done.stdout + done.stderr
    named = [entry["action"] for entry in json.loads(done.stdout)["actions"]]
    assert named == [f"round_iter{i}__work" for i in (1, 2, 3)]


def test_a_branch_that_searches_runs_again_a_record_with_no_verdict(tmp_path):
    """The search step of iteration 2 asked for the verdict that the check did not give."""
    searching = BRANCH.replace(
        "{observe: [page.id, prior.*]}",
        "{observe: [page.id, prior.*], retrieve: {help: {from: kb, query: page.id}}}",
    )
    kb = "knowledge: {kb: {sources: [knowledge/kb/*.md], index: [keyword]}}\n"

    code, rounds, said = _rounds(tmp_path, searching, kb)

    assert code == 0, said
    assert rounds == {
        1: {"turn": 1, "passed": True},
        2: {"turn": 2, "passed": True},
        3: {"turn": 3},
    }


@pytest.mark.parametrize("until", ["check.passed == true", "NOT (check.passed == false)"])
def test_a_check_that_its_guard_skips_runs_the_record_again(tmp_path, until):
    """It gave no verdict, so `until` does not hold: the record left the loop without one."""
    guarded = BRANCH.replace(
        "  - name: check\n",
        "  - name: check\n"
        "    guard: {condition: 'work.turn > 1 OR source.id == 1', on_false: skip}\n",
    ).replace("[page.id, prior.*]", "[page.id, prior.*, source.id]")
    tools = TOOLS.replace('(data.get("prior") or {}).get("turn", 0) + 1', "next_turn(data)")
    tools += """

def next_turn(data):
    from pathlib import Path

    seen = Path(__file__).with_name(f"seen_{data['source']['id']}")
    with seen.open("a") as log:
        log.write("x")
    return len(seen.read_text())
"""
    code, rounds, said = _rounds(tmp_path, guarded, tools=tools, until=until)

    assert code == 0, said
    assert rounds[1] == {"turn": 1, "passed": True}
    assert rounds[2] == {"turn": 2, "passed": True}
