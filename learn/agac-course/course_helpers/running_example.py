"""The running example: a support-ticket triage project, written at a named stage.

A notebook that builds on an earlier one starts with ``stage(name, root)``: it writes
the project as the earlier notebook left it, so each notebook runs on its own. The
notebook then shows and makes its own changes in plain view.

Stages (the notebook that ends at each):
  first_action  notebook 02: one LLM action, ``classify``
  data_flow     notebook 04: ``classify`` -> ``summarize`` -> ``draft_reply``, with seed data
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from course_helpers.paths import DATA
from course_helpers.workspace import write_files

WORKFLOW = "triage"
STAGES = ("first_action", "data_flow")


def tickets() -> list[dict]:
    """The 24 tickets of the running example."""
    return json.loads((DATA / "tickets.json").read_text(encoding="utf-8"))


def gold() -> dict[str, dict]:
    """The correct category and urgency of each ticket, written by a person."""
    return json.loads((DATA / "tickets_gold.json").read_text(encoding="utf-8"))


PROJECT_FILE = """\
project_name: support_triage
schema_path: schema
seed_data_path: seed_data
"""

CLASSIFY_SCHEMA = """\
name: classify
fields:
  - {id: category, type: string, enum: [billing, technical, account, spam], required: true}
  - {id: urgency, type: string, enum: [low, normal, high], required: true}
"""

CLASSIFY_PROMPT = """\
{prompt Classify}
Read this support ticket and sort it.

Subject: {{ source.subject }}
Message: {{ source.body }}

Give the category (billing, technical, account or spam) and the urgency (low, normal
or high). A ticket that blocks the customer's work is high.
{end_prompt}
"""

WORKFLOW_HEAD = """\
name: triage
description: "Sort support tickets and draft first replies"
version: "0.1.0"

defaults:
  json_mode: true
  model_vendor: agac-provider   # the offline mock; a real vendor and model go here
  model_name: mock
  data_source:
    type: local
    folder: ./staging
    file_type: [json]
"""

CLASSIFY_ACTION = """\
  - name: classify
    intent: "Give each ticket a category and an urgency"
    prompt: $triage.Classify
    schema: classify
    context_scope:
      observe: [source.subject, source.body]
"""


def _files(name: str) -> dict[str, str | list]:
    io = f"agent_workflow/{WORKFLOW}"
    files: dict[str, str | list] = {
        "agent_actions.yml": PROJECT_FILE,
        f"{io}/agent_io/staging/tickets.json": tickets(),
        "schema/triage/classify.yml": CLASSIFY_SCHEMA,
    }
    if name == "first_action":
        files[f"{io}/agent_config/{WORKFLOW}.yml"] = WORKFLOW_HEAD + "\nactions:\n" + CLASSIFY_ACTION
        files["prompt_store/triage.md"] = CLASSIFY_PROMPT
        return files
    if name == "data_flow":
        files[f"{io}/agent_config/{WORKFLOW}.yml"] = (
            WORKFLOW_HEAD
            + "  context_scope:\n    seed:\n      policy: $file:policy.yml   # the team's rules, the same for every record\n"
            + "\nactions:\n"
            + CLASSIFY_ACTION
            + """
  - name: summarize
    intent: "Say in one sentence what the customer needs"
    prompt: $triage.Summarize
    schema: summary
    context_scope:
      observe: [source.body]

  - name: draft_reply
    intent: "Draft the first reply to the customer"
    dependencies: [classify, summarize]
    prompt: $triage.Draft_Reply
    schema: reply
    context_scope:
      observe: [classify.category, classify.urgency, summarize.summary, source.tier]
      passthrough: [source.id]
"""
        )
        files["schema/triage/summary.yml"] = (
            "name: summary\nfields:\n  - {id: summary, type: string, required: true}\n"
        )
        files["schema/triage/reply.yml"] = "name: reply\nfields:\n  - {id: reply, type: string, required: true}\n"
        files["prompt_store/triage.md"] = CLASSIFY_PROMPT + """
{prompt Summarize}
Say in one sentence what this customer needs.

Message: {{ source.body }}
{end_prompt}

{prompt Draft_Reply}
Write the first reply to a support ticket.

Category: {{ classify.category }} (urgency: {{ classify.urgency }})
What the customer needs: {{ summarize.summary }}
Plan: {{ source.tier }}

Rules: {{ seed.policy.reply_rules.tone }} At most {{ seed.policy.reply_rules.max_words }} words.
{end_prompt}
"""
        files["seed_data/policy.yml"] = (DATA / "policy.yml").read_text(encoding="utf-8")
        return files
    raise ValueError(f"unknown stage {name!r}; the stages are {', '.join(STAGES)}")


def stage(name: str, root: Path) -> Path:
    """Write the project at stage *name* into *root* (emptied first); return *root*."""
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    write_files(root, _files(name))
    # Empty tools/ and templates/ folders: agac looks for tool code and Jinja templates
    # there; a missing tools/ prints a line on every command, a missing templates/ stops
    # `agac schema` (agac run works without it).
    (root / "tools").mkdir(exist_ok=True)
    (root / "templates").mkdir(exist_ok=True)
    return root
