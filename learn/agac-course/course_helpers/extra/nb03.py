"""Helpers of notebook 03: broken inputs, a help page to cut, a provider stop, store counts."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

import yaml

from course_helpers.diagrams import Edge, Node, flow
from course_helpers.show import table
from course_helpers.stub_model import StubError, schema_default
from course_helpers.workspace import write_files

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
STAGING = "agent_workflow/triage/agent_io/staging"


def _edit(project: Path, relative: str, old: str, new: str) -> None:
    path = project / relative
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{relative} does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"{relative}:\n  - {old.strip()}\n  + {new.strip()}")


def _tickets(project: Path) -> list[dict]:
    return json.loads((project / STAGING / "tickets.json").read_text(encoding="utf-8"))


def _write_tickets(project: Path, value) -> None:
    write_files(project, {f"{STAGING}/tickets.json": value})


# --- Section 1: inputs -----------------------------------------------------------------

def as_csv(project: Path) -> Path:
    """Replace tickets.json by tickets.csv with the same 24 tickets, and read CSV files."""
    tickets = _tickets(project)
    (project / STAGING / "tickets.json").unlink()
    with open(project / STAGING / "tickets.csv", "w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=list(tickets[0]))
        writer.writeheader()
        writer.writerows(tickets)
    _edit(project, WORKFLOW_FILE, "file_type: [json]", "file_type: [csv]")
    return project


def with_duplicate(project: Path, ticket: str) -> Path:
    """Add a second, identical copy of *ticket* at the end of tickets.json."""
    tickets = _tickets(project)
    tickets.append(dict(next(t for t in tickets if t["id"] == ticket)))
    _write_tickets(project, tickets)
    print(f"tickets.json: {ticket} added a second time at the end ({len(tickets)} tickets)")
    return project


def lone_object(project: Path) -> None:
    _write_tickets(project, _tickets(project)[0])
    print("tickets.json: one object { ... } (T-01) instead of a list [ ... ]")


def observe_missing_field(project: Path) -> None:
    _edit(project, WORKFLOW_FILE, "observe: [source.subject, source.body]",
          "observe: [source.subject, source.message]")


def drop_body(project: Path, ticket: str = "T-02") -> None:
    tickets = _tickets(project)
    del next(t for t in tickets if t["id"] == ticket)["body"]
    _write_tickets(project, tickets)
    print(f"tickets.json: {ticket} has no field 'body'")


# --- Section 2: a help page cut into chunks -------------------------------------------

HELP_PAGE = """\
# Support help page

## Billing

### Duplicate charges
If a customer was charged twice, check the invoice list first. Refund the second charge within two days. Tell the customer when the money will arrive.

### Plan changes
An upgrade starts at once. A downgrade starts at the next billing date. Never promise a discount that the plan page does not show.

## Technical

### The app crashes
Ask for the app version and the operating system. Ask the customer to send the crash log. Engineering answers within one working day.

### Sync problems
Ask the customer to sign out and sign in again. If the files still do not sync, collect the device names and the time of the last sync.
"""

HELP_WORKFLOW = """\
name: help
description: "Turn the support help page into short answer cards"
version: "0.1.0"

defaults:
  json_mode: true
  model_vendor: agac-provider
  model_name: mock
  data_source: {type: local, folder: ./staging, file_type: [md]}
  chunk_config: {split_method: chars, chunk_size: 200, chunk_overlap: 20}

actions:
  - name: card
    intent: "Write one answer card for each part of the help page"
    prompt: "Write a short answer card from this part of the help page: {{ source.content }}"
    schema: {title: string}
    context_scope:
      observe: [source.content]
"""

HELP_FILE = "agent_workflow/help/agent_config/help.yml"


def help_project(root: Path) -> Path:
    """A small project whose input is one Markdown file, the team's help page."""
    write_files(root, {
        "agent_actions.yml": "project_name: help_cards\nschema_path: schema\n",
        "agent_workflow/help/agent_io/staging/help.md": HELP_PAGE,
        HELP_FILE: HELP_WORKFLOW,
    })
    for folder in ("schema/help", "tools", "templates", "prompt_store"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    return root


def set_chunks(project: Path, new: str) -> None:
    path = project / HELP_FILE
    old = next(line for line in path.read_text(encoding="utf-8").splitlines() if "chunk_config" in line)
    _edit(project, HELP_FILE, old, f"  chunk_config: {new}")


# --- Section 3: a provider stop, the store and the status file -------------------------

_MARKERS = {"classify": "Read this support ticket", "summarize": "Say in one sentence",
            "draft_reply": "Write the first reply"}


class QuotaStopAtT13:
    """Answers that fit each schema, and one provider stop.

    The first request of ``classify`` for T-13 gets HTTP 402 with the code
    ``insufficient_quota``: what a provider answers when the account's money is used up.
    """

    def __init__(self, subject: str = "Refund for unused seats") -> None:
        self.subject, self.stopped = subject, False

    def __call__(self, prompt_text: str, schema_properties: dict, model: str) -> dict:
        if "category" in schema_properties and self.subject in prompt_text and not self.stopped:
            self.stopped = True
            raise StubError(402, "You exceeded your current quota.", code="insufficient_quota")
        return schema_default(schema_properties)


def requests_by_action(calls: list[tuple[str, str]]) -> dict[str, int]:
    """How many requests the local server got for each action, told apart by the prompt text."""
    counts = {name: 0 for name in _MARKERS}
    for _, text in calls:
        for name, marker in _MARKERS.items():
            if marker in text:
                counts[name] += 1
    return counts


def use_local_model(project: Path, server, model: str = "fake-model") -> None:
    """Point the workflow at *server* instead of the sandbox mock, and print each changed line."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    print("agent_actions.yml, added: endpoints: {local: {url: http://127.0.0.1:<port>/v1, auth: none}}")
    _edit(project, WORKFLOW_FILE, "model_vendor: agac-provider", "model_vendor: local")
    _edit(project, WORKFLOW_FILE, "model_name: mock", f"model_name: {model}")


def store_file(project: Path, sandbox: bool = False) -> Path:
    name = "triage.sandbox.db" if sandbox else "triage.db"
    return project / "agent_workflow/triage/agent_io/store" / name


def store_tables(project: Path, sandbox: bool = False, title: str = "What the store holds") -> dict:
    """Count the rows of each store table, per action. A count reads no compressed column."""
    db = sqlite3.connect(store_file(project, sandbox))
    counts: dict[str, dict[str, int]] = {}
    try:
        counts["source_data"] = {"(input)": db.execute("select count(*) from source_data").fetchone()[0]}
        counts["target_data"] = dict(db.execute(
            "select action_name, sum(record_count) from target_data group by 1").fetchall())
        counts["checkpoint_output"] = dict(db.execute(
            "select action_name, count(*) from checkpoint_output group by 1").fetchall())
        counts["record_disposition"] = dict(db.execute(
            "select action_name, count(*) from record_disposition where record_id != '__node__' "
            "group by 1").fetchall())
    finally:
        db.close()
    what = {"source_data": "the staged input records",
            "target_data": "the records each action stored (written when its file is done)",
            "checkpoint_output": "each answer, as soon as it arrives",
            "record_disposition": "the outcome of each record at each action"}
    rows = [[name, what[name], ", ".join(f"{a}: {n}" for a, n in sorted(per.items())) or "(empty)"]
            for name, per in counts.items()]
    table(rows, headers=["table", "holds", "rows (records) per action"], title=title,
          read="Each line is one table of the SQLite store; the last column counts its rows for each action.")
    return counts


def raw_column(project: Path, action: str) -> tuple[str, bytes]:
    """The SQLite type and the first bytes of one stored file of *action*, read with sqlite3."""
    db = sqlite3.connect(store_file(project))
    try:
        kind, start = db.execute(
            "select typeof(data), substr(data, 1, 12) from target_data where action_name = ?",
            (action,)).fetchone()
    finally:
        db.close()
    return kind, start


def status_file(project: Path, sandbox: bool = False) -> dict:
    io = project / "agent_workflow/triage/agent_io"
    path = io / "sandbox" / ".agent_status.json" if sandbox else io / ".agent_status.json"
    return json.loads(path.read_text(encoding="utf-8"))


def actions_table(project: Path) -> None:
    config = yaml.safe_load((project / WORKFLOW_FILE).read_text(encoding="utf-8"))
    rows = [[a["name"], ", ".join(a.get("dependencies", [])) or "(the input only)",
             ", ".join(a["context_scope"].get("observe", []))] for a in config["actions"]]
    table(rows, headers=["action", "dependencies (actions it reads)", "observe (fields its prompt sees)"],
          title="The three actions of the ticket project",
          read="classify and summarize read only the ticket; draft_reply reads the answers of both.")


def resume_diagram():
    nodes = [
        Node("answer", "an answer arrives\nfor one record", "llm"),
        Node("ckpt", "checkpoint_output\n(one row per record)", "store"),
        Node("disp", "record_disposition\n(success)", "store"),
        Node("target", "target_data\n(the action's records)", "store"),
        Node("status", ".agent_status.json\nclassify: interrupted", "data"),
        Node("gate", "next run: success\nis carried, the\nrest is sent", "good"),
    ]
    edges = [Edge("answer", "ckpt", "at once"), Edge("answer", "disp", "at once"),
             Edge("ckpt", "target", "file done"), Edge("disp", "gate"), Edge("status", "gate", "reset to pending"),
             Edge("ckpt", "gate", "carried rows")]
    return flow(nodes, edges, title="How a stopped action goes on",
                layers={"answer": 0, "ckpt": 1, "disp": 1, "status": 1, "target": 2, "gate": 2},
                note="Checkpoint rows are deleted when the file is written to target_data.")


# --- Sections 4 and 5: dispositions, history, lineage ----------------------------------

def record_of(records: list[dict], ticket: str) -> dict:
    return next(r for r in records if r["content"]["source"]["id"] == ticket)


def history(record: dict) -> list[list]:
    return [[h["action"], h["from"] or "(none)", h["to"], h["reason"]] for h in record["_state_history"]]


def show_history(record: dict, title: str) -> None:
    table(history(record), headers=["action", "from", "to", "reason"], title=title,
          read="One line per change of the record's state, oldest first.")


def lineage_diagram():
    nodes = [
        Node("in", "staged ticket\n(source_guid)", "data"),
        Node("c", "classify\n(1st dependency)", "llm"),
        Node("s", "summarize", "llm"),
        Node("d", "draft_reply", "llm"),
    ]
    edges = [Edge("in", "c"), Edge("in", "s"), Edge("c", "d", "answer, history, parent id"), Edge("s", "d", "answer, lineage entry")]
    return flow(nodes, edges, title="What the draft_reply record takes from each parent",
                note="lineage lists the node ids of all three actions; _state_history comes from classify only.")
