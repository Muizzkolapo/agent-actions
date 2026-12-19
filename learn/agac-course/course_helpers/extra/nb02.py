"""Helpers of notebook 02: read what `agac inspect action` shows, and edit one workflow line."""

from __future__ import annotations

import textwrap
from pathlib import Path

import yaml

from course_helpers.diagrams import Edge, Node, flow
from course_helpers.shell import agac

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"


def inspect_action(project: Path, action: str = "classify") -> str:
    """The text of `agac inspect action -w triage <action>`, not printed."""
    return agac("inspect", "action", "-w", "triage", action, cwd=project, show=False, expect=0).text


def model_shown(project: Path, action: str = "classify") -> str:
    """The model name that `agac inspect action` reports for *action*."""
    for line in inspect_action(project, action).splitlines():
        if line.strip().startswith("Model"):
            return line.split(None, 1)[1].strip()
    raise ValueError("agac inspect action printed no Model line")


def schema_sent(project: Path, action: str = "classify") -> dict:
    """The JSON schema agac sends with *action*, read from the Schema part of `agac inspect action`."""
    text = inspect_action(project, action)
    body = text.split("── Schema ")[1].split("\n", 1)[1]
    return yaml.safe_load(textwrap.dedent("\n".join(line.rstrip() for line in body.splitlines())))


def edit_workflow(project: Path, old: str, new: str) -> None:
    """Replace the text *old* by *new* in the workflow file, and print the change."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the workflow file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    for line in old.splitlines():
        print("  -", line)
    for line in new.splitlines():
        print("  +", line)


def project_diagram():
    nodes = [
        Node("proj", "agent_actions.yml\n(project file: folders, project defaults)", "data"),
        Node("wf", "agent_config/triage.yml\n(workflow: defaults,\nactions)", "data"),
        Node("prompt", "prompt_store/triage.md\n(prompt Classify)", "data"),
        Node("schema", "schema/triage/classify.yml\n(allowed answers)", "data"),
        Node("staging", "agent_io/staging/\ntickets.json (24)", "data"),
        Node("act", "classify\n(LLM action)", "llm"),
        Node("db", "agent_io/store/\ntriage.sandbox.db", "store"),
    ]
    edges = [Edge("proj", "wf", "folders"), Edge("wf", "act", "settings"), Edge("prompt", "act", "$triage.Classify"),
             Edge("schema", "act", "schema: classify"), Edge("staging", "act", "records"),
             Edge("act", "db", "one row per record")]
    return flow(nodes, edges, title="The files of the ticket project, and what each gives the action",
                layers={"proj": 0, "wf": 1, "prompt": 1, "schema": 1, "staging": 1, "act": 2, "db": 3},
                note="You write the grey files. agac writes the store (and its logs) when it runs.")
