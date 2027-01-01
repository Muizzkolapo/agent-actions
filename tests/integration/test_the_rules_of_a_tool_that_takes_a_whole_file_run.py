"""The rules of a tool that takes a whole file judge each row that it returns.

They did nothing: the run and the report said all is good, with not one row judged.
A review stores what a person decides, so rules on it are refused, and those of the
workflow's defaults stay with the other actions.
"""

import json

import pytest

from agent_actions.cli.exit_codes import EXIT_SUCCESS
from tests._support.agac_cli import run_agac

RULE = "{id: small, type: accepted_values, field: n, params: {values: [1, 3]}}"
TOOLS = """\
from agent_actions import FileUDFResult, udf_tool
from agent_actions.config.schema import Granularity

@udf_tool()
def one(data):
    return {"n": data["source"]["n"]}

@udf_tool(granularity=Granularity.FILE)
def whole(records):
    return FileUDFResult(
        outputs=[{"source_index": i, "data": {"n": r["n"]}} for i, r in enumerate(records)]
        + [{"source_index": [0, 1], "data": {"n": 3}}]
    )
"""


def _flow(actions: str, defaults: str = "{}") -> str:
    return f"""\
name: w
description: "Rules on an action that takes a whole file"
version: "1.0.0"
defaults: {defaults}
actions:
  - name: one
    kind: tool
    impl: one
    intent: "Read a number"
    schema: {{n: integer}}
    context_scope: {{observe: [source.n]}}
{actions}"""


FILE_TOOL = f"""\
  - name: whole
    kind: tool
    impl: whole
    granularity: file
    dependencies: [one]
    intent: "Take all numbers"
    schema: {{n: integer}}
    context_scope: {{observe: [one.n]}}
    expect: {{repair: none, expectations: [{RULE}]}}
"""
REVIEW = """\
  - name: review
    kind: hitl
    dependencies: [one]
    intent: "Ask a person"
    hitl: {port: 3001, instructions: "Is it right?"}
    context_scope: {observe: [one.n]}
"""


@pytest.fixture
def project(tmp_path):
    def make(flow: str):
        for name, text in {
            "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
            "tools/t.py": TOOLS,
            "agent_workflow/w/agent_config/w.yml": flow,
            "agent_workflow/w/agent_io/staging/a.json": json.dumps([{"n": 1}, {"n": 2}]),
        }.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return tmp_path

    return make


def test_each_row_of_a_file_tool_carries_its_verdict(project):
    root = project(_flow(FILE_TOOL))

    run = run_agac(root, "run", "-w", "w")
    records = run_agac(root, "records", "-w", "w", "-A", "whole")
    report = run_agac(root, "expect", "report", "-w", "w", "--fail-under", "100")

    assert run.returncode == EXIT_SUCCESS, run.stdout + run.stderr
    assert "1 failed its checks" in run.stdout + run.stderr
    rows = [row["content"]["whole"] for row in json.loads(records.stdout)]
    assert sorted((row["n"], row["expect"]["overall_pass"]) for row in rows) == [
        (1, True),
        (2, False),
        (3, True),
    ]
    assert report.returncode != EXIT_SUCCESS, "one of the rows does not pass"


def test_a_review_takes_no_rules_of_its_own(project):
    root = project(_flow(REVIEW + f"    expect: {{repair: none, expectations: [{RULE}]}}\n"))

    done = run_agac(root, "run", "-w", "w")

    said = " ".join((done.stdout + done.stderr).split())
    assert done.returncode != EXIT_SUCCESS
    assert "Action 'review' stores what a person decides, and no rule judges that" in said


def test_a_rule_of_the_workflow_does_not_reach_a_review(project):
    rule = "{expect: {repair: none, expectations: [{type: not_null, field: n}]}}"
    root = project(_flow(REVIEW, rule))

    done = run_agac(root, "expect", "list", "-w", "w", "--json")

    assert done.returncode == EXIT_SUCCESS, done.stdout + done.stderr
    assert [entry["action"] for entry in json.loads(done.stdout)["actions"]] == ["one"]


JUDGE = "{id: polite, type: llm_judge, field: n, params: {rule: Small}}"


@pytest.mark.parametrize("rules", [f"[{RULE}, {JUDGE}]", f"[{JUDGE}]"], ids=["two", "the judge"])
@pytest.mark.parametrize("form", ["a list", "a suite"])
def test_a_tool_inherits_the_rules_that_need_no_model(project, form, rules):
    block = f"expectations: {rules}" if form == "a list" else "suite: quality"
    tool = FILE_TOOL[: FILE_TOOL.index("    expect:")]
    root = project(_flow(tool, f"{{expect: {{repair: none, {block}}}}}"))
    (root / "schema").mkdir()
    (root / "schema" / "quality.yml").write_text(f"expectations: {rules}\n")

    run = run_agac(root, "run", "-w", "w")
    records = run_agac(root, "records", "-w", "w", "-A", "whole")

    assert run.returncode == EXIT_SUCCESS, run.stdout + run.stderr
    verdicts = [
        [
            outcome["id"]
            for outcome in row["content"]["whole"].get("expect", {}).get("outcomes", [])
        ]
        for row in json.loads(records.stdout)
    ]
    assert verdicts == [["small"] if RULE in rules else []] * 3


def test_a_judge_that_the_tool_declares_itself_is_refused(project):
    root = project(_flow(FILE_TOOL.replace(RULE, JUDGE)))

    done = run_agac(root, "run", "-w", "w")

    assert done.returncode != EXIT_SUCCESS
    said = " ".join((done.stdout + done.stderr).split())
    assert "polite: an llm_judge rule asks with the model of its action" in said
