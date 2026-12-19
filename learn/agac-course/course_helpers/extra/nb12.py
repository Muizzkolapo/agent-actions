"""Helpers of notebook 12: the ticket project as a test subject, a tool that calls a service,
and a second workflow in the same project."""

from __future__ import annotations

import json
from pathlib import Path

from course_helpers import running_example
from course_helpers.extra.nb10 import edit_workflow  # noqa: F401
from course_helpers.workspace import write_files

SPAM = ["T-04", "T-11", "T-19"]   # the spam tickets, from running_example.gold()

GUARD_AND_RULE = """    dependencies: [classify, summarize]
    guard: {condition: 'classify.category != "spam"', on_false: filter}   # no reply to spam
    expect:
      repair: auto
      expectations:
        - {id: reply_length, type: word_count_between, field: reply, params: {min: 3, max: 90}}
"""


def test_project(root: Path) -> Path:
    """The project of notebook 04 with a retry block, and a guard and a rule on draft_reply."""
    running_example.stage("data_flow", root)
    edit_workflow(root, "  model_name: mock\n", "  model_name: mock\n  retry: {max_attempts: 2}\n")
    edit_workflow(root, "    dependencies: [classify, summarize]\n", GUARD_AND_RULE)
    return root


def subject(ticket: str) -> str:
    return next(t["subject"] for t in running_example.tickets() if t["id"] == ticket)


CRM_TOOL = '''\
import json
import urllib.request

from agent_actions import udf_tool

CRM_URL = "http://127.0.0.1:9/customers"   # the team's CRM; a test machine cannot reach it


@udf_tool
def crm_lookup(data, *args):
    """Ask the CRM who owns the customer's account."""
    ticket_id = data["source"]["id"]
    with urllib.request.urlopen(f"{CRM_URL}/{ticket_id}", timeout=2) as reply:
        return json.load(reply)
'''

CRM_ACTION = """
  - name: crm_lookup
    kind: tool
    impl: crm_lookup
    intent: "Find the owner of the customer's account in the CRM"
    schema: crm
    context_scope:
      observe: [source.id]
"""


def add_crm_tool(project: Path) -> None:
    """Add the tool action crm_lookup, its code and its output schema; print the action."""
    write_files(project, {
        "tools/triage/crm.py": CRM_TOOL,
        "schema/triage/crm.yml": "name: crm\nfields:\n  - {id: account_owner, type: string, required: true}\n"
                                 "  - {id: open_tickets, type: integer, required: true}\n",
    })
    workflow = project / "agent_workflow/triage/agent_config/triage.yml"
    workflow.write_text(workflow.read_text(encoding="utf-8") + CRM_ACTION, encoding="utf-8")
    print("tools/triage/crm.py calls", "http://127.0.0.1:9/customers/<ticket id>")
    print("triage.yml, added:" + CRM_ACTION)


DIGEST = """\
name: digest
description: "One line per ticket for the weekly report"
version: "0.1.0"
defaults:
  json_mode: true
  model_vendor: agac-provider
  model_name: mock
  data_source: {type: local, folder: ./staging, file_type: [json]}
actions:
  - name: one_line
    intent: "Say in one line what each ticket is about"
    prompt: "Say in one line what this ticket is about: {{ source.subject }}"
    schema: {line: string}
    context_scope:
      observe: [source.subject]
"""


def add_digest_workflow(project: Path) -> None:
    """A second workflow, digest, that reads the same 24 tickets."""
    write_files(project, {
        "agent_workflow/digest/agent_config/digest.yml": DIGEST,
        "agent_workflow/digest/agent_io/staging/tickets.json": running_example.tickets(),
    })


def categories(project: Path) -> dict[str, str]:
    """``{ticket: category}`` that classify stored in the sandbox."""
    from course_helpers import store

    return store.answers(project, "classify", "category")


def scenario_line(result) -> str:
    """The ``SANDBOX scenario ...`` line of a run."""
    return next(line for line in result.text.splitlines() if line.startswith("SANDBOX scenario"))


def counts(project: Path, action: str) -> dict:
    """The non-zero disposition counts of *action* in the sandbox store."""
    from course_helpers import store

    row = store.dispositions(project)[action]
    return {k: v for k, v in row.items() if v and k not in ("total", "records")}



def check_report(result) -> None:
    """Print the command and the report of ``agac sandbox check`` (its rows and its verdict).

    The run's progress lines go to the error stream; the report is on standard output.
    """
    out = result.out.splitlines()
    start = next((i for i, line in enumerate(out) if line.startswith("Sandbox check of")), len(out))
    print(f"$ {result.command}")
    print("\n".join(out[start:]).strip())
    print(f"[exit code {result.code}]")
