"""Helpers of notebook 05: pinned categories, guards, an optional field, a router and a join."""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from course_helpers import running_example
from course_helpers.diagrams import Edge, Node, flow

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
SPAM = 'classify.category != "spam"'


def copy(project: Path, root: Path) -> Path:
    """A fresh copy of *project* at *root* (an older copy is removed first)."""
    shutil.rmtree(root, ignore_errors=True)
    return Path(shutil.copytree(project, root))


def pin_gold(project: Path) -> None:
    """A scenario that pins the answers of classify to the correct labels of the 24 tickets.

    ``match`` reads the fields that the action observes, so each entry matches the subject.
    """
    subjects = {t["id"]: t["subject"] for t in running_example.tickets()}
    entries = [{"match": {"source.subject": subjects[t]},
                "actions": {"classify": {"pin": {"category": g["category"], "urgency": g["urgency"]}}}}
               for t, g in running_example.gold().items()]
    text = yaml.safe_dump({"seed": 7, "records": entries}, sort_keys=False, width=200)
    (project / "sandbox.yml").write_text(text, encoding="utf-8")
    shown = yaml.safe_dump({"seed": 7, "records": entries[:2]}, sort_keys=False, width=200)
    print(f"sandbox.yml ({len(entries)} entries under records:, the first two shown):\n{shown}  ...")


def edit(project: Path, old: str, new: str, relative: str = WORKFLOW_FILE, show: bool = True) -> None:
    path = project / relative
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{relative} does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    if show:
        print(f"{relative}:")
        for line in old.strip("\n").splitlines():
            print("  -", line)
        for line in new.strip("\n").splitlines():
            print("  +", line)


def append(project: Path, text: str) -> None:
    path = project / WORKFLOW_FILE
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + text, encoding="utf-8")
    print(f"--- added to {WORKFLOW_FILE} ---{text.rstrip()}")


_DEPS = "    dependencies: [classify, summarize]\n"


def set_guard(project: Path, guard: str, show: bool = True) -> None:
    """Put *guard* (YAML lines of the action) on draft_reply, after its dependencies."""
    edit(project, _DEPS, _DEPS + guard, show=show)


GUARDS = {
    "on_false: filter (the default)": f"    guard:\n      condition: '{SPAM}'\n",
    "on_false: skip": f"    guard:\n      condition: '{SPAM}'\n      on_false: skip\n",
    "on_false: warn": f"    guard:\n      condition: '{SPAM}'\n      on_false: warn\n",
    "a bare string": f"    guard: '{SPAM}'\n",
}

UDF_FILE = '''from agent_actions import udf_tool


@udf_tool()
def worth_a_reply(data: dict) -> bool:
    """True when the ticket deserves a reply."""
    return data["classify"]["category"] != "spam"
'''

QUEUE_NOTE = '''
  - name: queue_note
    intent: "Write one line about each ticket for the team queue"
    dependencies: [draft_reply]
    prompt: "One line for the queue. Category: {{ classify.category }}. Reply: {{ draft_reply.reply }}"
    schema: {note: string}
    context_scope:
      observe: [classify.category, draft_reply.reply]
'''

MARK_SPAM = '''
  - name: mark_spam
    intent: "Say why a ticket is spam, for the team's records"
    dependencies: [classify]
    prompt: "Say in a few words why this ticket is spam: {{ source.subject }}"
    schema: {reason: string}
    context_scope:
      observe: [source.subject, classify.category]
'''

QUEUE_NOTE_AFTER_BOTH = '''
  - name: queue_note
    intent: "Write one line about each ticket for the team queue"
    dependencies: [draft_reply, mark_spam]
    prompt: "One line for the queue. Category: {{ classify.category }}"
    schema: {note: string}
    context_scope:
      observe: [classify.category, "draft_reply.reply?", "mark_spam.reason?"]
'''

ROUTER = '''
  - route: by_spam
    on: classify.category
    cases:
      spam: [mark_spam]
    default: [draft_reply]
'''

JOIN_AND_NOTE = '''
  - join: outcome
    of: [draft_reply, mark_spam]

  - name: queue_note
    intent: "Write one line about each ticket for the team queue"
    dependencies: [outcome]
    prompt: "One line for the queue. Category: {{ classify.category }}"
    schema: {note: string}
    context_scope:
      observe: [classify.category, "outcome.reply?", "outcome.reason?"]
'''


def add_router(project: Path) -> None:
    edit(project, "\n  - name: draft_reply", ROUTER + "\n  - name: draft_reply", show=False)
    print(f"--- added before draft_reply ---{ROUTER.rstrip()}")


def record_of(records: list[dict], ticket: str) -> dict:
    return next(r for r in records if r["content"]["source"]["id"] == ticket)


def counts(dispositions: dict, action: str, keys=("success", "filtered", "guard_skipped", "failed",
                                                   "sent_elsewhere", "records")) -> list:
    return [dispositions.get(action, {}).get(k, 0) for k in keys]


def parallel_guards_diagram():
    nodes = [Node("c", "classify", "llm"),
             Node("gd", "guard: not spam\n(filter)", "gate"), Node("gm", "guard: spam\n(filter)", "gate"),
             Node("d", "draft_reply\n21 records", "llm"), Node("m", "mark_spam\n3 records", "llm"),
             Node("q", "queue_note\n0 records", "bad")]
    edges = [Edge("c", "gd"), Edge("c", "gm"), Edge("gd", "d"), Edge("gm", "m"), Edge("d", "q"), Edge("m", "q")]
    return flow(nodes, edges, title="Before: two guards and a fan-in",
                note="Each record is filtered on one side, so no record is complete where the two sides meet.")


def router_diagram():
    nodes = [Node("c", "classify", "llm"), Node("r", "by_spam\n(router)", "gate"),
             Node("d", "draft_reply\n21 records", "llm"), Node("m", "mark_spam\n3 records", "llm"),
             Node("j", "outcome\n(join)", "gate"), Node("q", "queue_note\n24 records", "good")]
    edges = [Edge("c", "r"), Edge("r", "d", "default"), Edge("r", "m", "spam"), Edge("d", "j"), Edge("m", "j"),
             Edge("j", "q")]
    return flow(nodes, edges, title="After: a router and a join",
                note="Each record enters one branch; the join brings every record back under one name.")
