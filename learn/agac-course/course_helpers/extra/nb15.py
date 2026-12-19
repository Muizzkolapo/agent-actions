"""Helpers of notebook 15: the reply_round branch, a stand-in writer, file edits, two diagrams."""

from __future__ import annotations

import re
from pathlib import Path

from course_helpers import running_example
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.workspace import write_files

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
BRANCH_FILE = "branches/reply_round.yml"
RENDERED = "artefact/rendered_workflows/triage.yml"

BRANCH = """\
# One round: draft a reply, then check it. A branch file is plain YAML: no Jinja here.
branch: reply_round
description: Draft the first reply to the ticket, then check its length
inputs:
  classify: the category and the urgency of the ticket
  summarize: what the customer needs
outputs: [check_reply]
actions:
  - name: draft_reply
    intent: Draft the first reply to the customer
    prompt: $triage.Draft_Reply
    schema: reply
    model_vendor: local          # the stand-in writer of this notebook
    model_name: writer
    dependencies: [classify, summarize]
    context_scope:
      observe: [classify.category, classify.urgency, summarize.summary, source.id, source.tier]

  - name: check_reply
    kind: tool
    impl: check_reply
    intent: Check that the reply keeps to the word limit of the policy
    schema: reply_check
    dependencies: [draft_reply]
    context_scope:
      observe: [draft_reply.reply, seed.policy]
"""

DRAFT_PROMPT = """\
{prompt Draft_Reply}
Write the first reply to support ticket {{ source.id }}.

Category: {{ classify.category }} (urgency: {{ classify.urgency }})
What the customer needs: {{ summarize.summary }}
Plan: {{ source.tier }}

Rules: {{ seed.policy.reply_rules.tone }} At most {{ seed.policy.reply_rules.max_words }} words.
{end_prompt}
"""

FEEDBACK = """\
{% if prior %}
The last reply failed its check: {{ prior.reasons }}
Write a better one.
{% endif %}
"""

CHECK_TOOL = '''\
from agent_actions import udf_tool


@udf_tool()
def check_reply(data):
    """The reply keeps to the word limit of the team's policy (seed_data/policy.yml)."""
    reply = (data.get("draft_reply") or {}).get("reply") or ""
    limit = data["seed"]["policy"]["reply_rules"]["max_words"]
    words = len(reply.split())
    reasons = "" if words <= limit else f"the reply has {words} words; the limit is {limit}"
    return {"passed": words <= limit, "words": words, "reasons": reasons}
'''

CHECK_SCHEMA = """\
name: reply_check
fields:
  - {id: passed, type: boolean, required: true}
  - {id: words, type: integer, required: true}
  - {id: reasons, type: string, required: true}
"""

# The stand-in writer: a first reply of 40 words, 140 on the enterprise plan, 300 for T-10.
# When the prompt says the last reply failed with N words, it writes N // 2 words.
FIRST_WORDS = {"enterprise": 140}
LONGEST = {"T-10": 300}


def writer(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """The stand-in writer's reply: words of filler, then the ticket id."""
    ticket = re.search(r"support ticket (T-\d+)", prompt_text)
    plan = re.search(r"^Plan: (\w+)", prompt_text, flags=re.MULTILINE)
    ticket = ticket.group(1) if ticket else "T-00"
    failed = re.search(r"the reply has (\d+) words", prompt_text)
    if failed:
        words = int(failed.group(1)) // 2
    else:
        words = LONGEST.get(ticket) or FIRST_WORDS.get(plan.group(1) if plan else "", 40)
    return {"reply": " ".join(["word"] * (words - 1) + [ticket])}


def reply_project(root: Path, server) -> Path:
    """The data_flow project without draft_reply, with the branch file, its tool and the endpoint."""
    project = running_example.stage("data_flow", root)
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    workflow = project / WORKFLOW_FILE
    text = workflow.read_text(encoding="utf-8")
    workflow.write_text(text[: text.index("  - name: draft_reply")], encoding="utf-8")
    prompts = project / "prompt_store" / "triage.md"
    old = prompts.read_text(encoding="utf-8")
    prompts.write_text(old[: old.index("{prompt Draft_Reply}")] + DRAFT_PROMPT, encoding="utf-8")
    write_files(project, {BRANCH_FILE: BRANCH, "tools/check_reply.py": CHECK_TOOL,
                          "schema/triage/reply_check.yml": CHECK_SCHEMA})
    return project


def append_to_workflow(project: Path, text: str) -> None:
    """Add *text* at the end of the actions list, and print it."""
    path = project / WORKFLOW_FILE
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + text, encoding="utf-8")
    print("added to triage.yml:\n" + text.rstrip())


def edit(project: Path, relative: str, old: str, new: str) -> None:
    """Replace *old* by *new* in one project file, and print the change."""
    path = project / relative
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{relative} does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(relative + ":")
    for line in old.splitlines():
        print("  -", line)
    for line in new.splitlines():
        print("  +", line)


def rendered_actions(project: Path) -> list[str]:
    """The action names in the rendered workflow, in order."""
    text = (project / RENDERED).read_text(encoding="utf-8")
    return re.findall(r"^- name: (\S+)", text, flags=re.MULTILINE)


def checks(project: Path, action: str, env: dict | None = None) -> dict:
    """{ticket id: (passed, words)} of one check action, read with `agac records`."""
    from course_helpers.shell import agac
    import json

    out = agac("records", "-w", "triage", "-A", action, cwd=project, show=False, expect=0, env=env).out
    return {r["content"]["source"]["id"]: (r["content"][action]["passed"], r["content"][action]["words"])
            for r in json.loads(out) if r["content"].get(action)}


def loop_diagram():
    nodes = [
        Node("in", "classify,\nsummarize\n(24 records)", "data"),
        Node("r1", "round 1:\ndraft + check\n(…_iter1__…)", "llm"),
        Node("g2", "guard of\nround 2:\nNOT passed", "gate"),
        Node("r2", "round 2:\ndraft + check\n(…_iter2__…)", "llm"),
        Node("pick", "reply_loop:\nthe last check", "tool"),
    ]
    edges = [Edge("in", "r1"), Edge("r1", "g2", "24"), Edge("g2", "r2", "6 failed"), Edge("r2", "pick")]
    return flow(nodes, edges, title="A loop of 2 rounds, as the load unrolls it",
                note="The 18 records that passed round 1 are sent elsewhere: reply_loop takes their check of round 1.")
