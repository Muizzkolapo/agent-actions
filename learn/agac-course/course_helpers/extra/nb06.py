"""Helpers of notebook 06: the tool files, workflow edits, a gold-label model, and two diagrams.

The tool code lives here as text, so a cell can write a file into the project and show it
with ``show_file``: what the notebook shows is the file that runs.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from course_helpers import running_example
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.paths import DATA
from course_helpers.stub_model import schema_default

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

ASSIGN_PROMPT = """
{prompt Assign}
Pick the team for this ticket and the hours the team has for its first reply.

Category: {{ classify.category }}
Plan: {{ source.tier }}
Teams by category: {{ seed.policy.teams }}
First reply within (hours), by plan: {{ seed.policy.first_reply_hours }}
{end_prompt}
"""

ASSIGNMENT_SCHEMA = """\
name: assignment
fields:
  - {id: team, type: string, enum: [Billing desk, Engineering support, Account services, none], required: true}
  - {id: reply_within_hours, type: integer, required: true}
"""

TOOLS = {
    "assign": '''\
from agent_actions import udf_tool


@udf_tool()
def assign_team(data: dict) -> dict:
    """The team and the first-reply deadline of one ticket, read from the policy."""
    policy = data["seed"]["policy"]
    category = data["classify"]["category"]
    tier = data["source"]["tier"]
    return {"team": policy["teams"][category],
            "reply_within_hours": policy["first_reply_hours"][tier]}
''',
    "assign_branch": '''\
from agent_actions import udf_tool


@udf_tool()
def assign_team(data: dict) -> dict:
    """The team and the first-reply deadline of one ticket, read from the policy."""
    policy = data["seed"]["policy"]
    category = data["classify"]["category"]
    out = {"reply_within_hours": policy["first_reply_hours"][data["source"]["tier"]]}
    if category != "spam":                     # spam goes to no team
        out["team"] = policy["teams"][category]
    return out
''',
    "assign_helper": '''\
from agent_actions import udf_tool


def _assignment(policy: dict, category: str, tier: str) -> dict:
    out = {"reply_within_hours": policy["first_reply_hours"][tier]}
    if category != "spam":                     # spam goes to no team
        out["team"] = policy["teams"][category]
    return out


@udf_tool()
def assign_team(data: dict) -> dict:
    """The team and the first-reply deadline of one ticket, read from the policy."""
    return _assignment(data["seed"]["policy"], data["classify"]["category"], data["source"]["tier"])
''',
    "queues_plain": '''\
from agent_actions import udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def team_load(data: list[dict]) -> list[dict]:
    """How many tickets each team has: one new row per team."""
    teams: dict[str, list[str]] = {}
    for item in data:                          # one item per record, observed fields as flat keys
        teams.setdefault(item["team"], []).append(item["id"])
    return [{"team": team, "tickets": len(ids), "ids": ", ".join(ids)}
            for team, ids in sorted(teams.items())]
''',
    "queues": '''\
from agent_actions import FileUDFResult, udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def team_load(data: list[dict]) -> FileUDFResult:
    """How many tickets each team has: one new row per team."""
    teams: dict[str, list[str]] = {}
    for item in data:                          # one item per record, observed fields as flat keys
        teams.setdefault(item["team"], []).append(item["id"])
    return FileUDFResult([{"source_index": None,          # no single input made this row
                           "data": {"team": team, "tickets": len(ids), "ids": ", ".join(ids)}}
                          for team, ids in sorted(teams.items())])


@udf_tool(granularity=Granularity.FILE)
def order_queue(data: list[dict]) -> FileUDFResult:
    """Number the tickets of each team: the shortest deadline first."""
    order = sorted(range(len(data)), key=lambda i: (data[i]["reply_within_hours"], data[i]["id"]))
    position: dict[str, int] = {}
    outputs = []
    for i in order:
        team = data[i]["team"]
        position[team] = position.get(team, 0) + 1
        outputs.append({"source_index": i, "data": {"queue_position": position[team]}})  # input i
    return FileUDFResult(outputs)
''',
    "export": '''\
import json
from pathlib import Path

from agent_actions import udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def export_queue(data: list[dict], output_dir: str) -> None:
    """Write the queue file that the support desk reads."""
    folder = Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    rows = sorted(data, key=lambda item: (item["team"], item["queue_position"]))
    (folder / "queue.json").write_text(json.dumps(rows, indent=1))
''',
    "export_safe": '''\
import json
from pathlib import Path

from agent_actions import is_sandbox_run, udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def export_queue(data: list[dict], output_dir: str) -> None:
    """Write the queue file that the support desk reads; a sandbox run writes beside it."""
    folder = Path(output_dir) / "sandbox" if is_sandbox_run() else Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    rows = sorted(data, key=lambda item: (item["team"], item["queue_position"]))
    (folder / "queue.json").write_text(json.dumps(rows, indent=1))
''',
}

# An action that reads the sink: preflight refuses it (a terminal action has no readers).
AFTER_EXPORT = """
  - name: after_export
    kind: tool
    impl: team_load
    granularity: file
    intent: "Read the sink's output"
    dependencies: [export_queue]
    schema: {team: string, tickets: integer, ids: string}
    context_scope:
      observe: [source.id, assign.team]
"""

# Which project file each variant is written to.
_TOOL_FILE = {"assign": "assign", "assign_branch": "assign", "assign_helper": "assign",
              "queues_plain": "queues", "queues": "queues", "export": "export", "export_safe": "export"}


def write_tool(project: Path, variant: str) -> Path:
    """Write the tool *variant* to ``tools/triage/<file>.py``; return the path."""
    path = project / "tools" / "triage" / f"{_TOOL_FILE[variant]}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TOOLS[variant], encoding="utf-8")
    return path


def _blocks(text: str) -> tuple[str, list[str]]:
    head, _, body = text.partition("\nactions:\n")
    parts = re.split(r"\n(?=  - name: )", body.strip("\n"))
    return head, [p.strip("\n") for p in parts if p.strip()]


def set_action(project: Path, yaml_text: str) -> None:
    """Put the action in *yaml_text* into the workflow: replace the one with its name, else append."""
    path = project / WORKFLOW_FILE
    head, blocks = _blocks(path.read_text(encoding="utf-8"))
    new = "\n".join(line for line in yaml_text.strip("\n").splitlines())
    name = re.search(r"- name: (\w+)", new).group(1)
    names = [re.search(r"- name: (\w+)", b).group(1) for b in blocks]
    if name in names:
        blocks[names.index(name)] = new
    else:
        blocks.append(new)
    path.write_text(head + "\nactions:\n" + "\n\n".join(blocks) + "\n", encoding="utf-8")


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


def remove_action(project: Path, name: str) -> None:
    path = project / WORKFLOW_FILE
    head, blocks = _blocks(path.read_text(encoding="utf-8"))
    blocks = [b for b in blocks if re.search(r"- name: (\w+)", b).group(1) != name]
    path.write_text(head + "\nactions:\n" + "\n\n".join(blocks) + "\n", encoding="utf-8")


def add_assign_llm(project: Path) -> None:
    """The files the LLM version of `assign` needs: its prompt and its schema."""
    prompts = project / "prompt_store" / "triage.md"
    prompts.write_text(prompts.read_text(encoding="utf-8") + ASSIGN_PROMPT, encoding="utf-8")
    (project / "schema" / "triage" / "assignment.yml").write_text(ASSIGNMENT_SCHEMA, encoding="utf-8")


def policy() -> dict:
    return yaml.safe_load((DATA / "policy.yml").read_text(encoding="utf-8"))


def agreement(records: list[dict]) -> list[dict]:
    """For each stored record of `assign`: its values and the values the policy gives."""
    rules = policy()
    rows = []
    for r in records:
        c = r["content"]
        want_team = rules["teams"][c["classify"]["category"]]
        want_hours = rules["first_reply_hours"][c["source"]["tier"]]
        got = c.get("assign") or {}
        rows.append({"id": c["source"]["id"], "category": c["classify"]["category"], "tier": c["source"]["tier"],
                     "team": got.get("team"), "policy team": want_team,
                     "hours": got.get("reply_within_hours"), "policy hours": want_hours,
                     "team ok": got.get("team") == want_team, "hours ok": got.get("reply_within_hours") == want_hours})
    return sorted(rows, key=lambda row: row["id"])


_BY_SUBJECT = {t["subject"]: t["id"] for t in running_example.tickets()}


def gold_answer(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """A stand-in for a good model: the correct labels for `classify`, plain text elsewhere."""
    if "category" in schema_properties:
        subject = re.search(r"^Subject: (.*)$", prompt_text, flags=re.M).group(1).strip()
        return dict(running_example.gold()[_BY_SUBJECT[subject]])
    return schema_default(schema_properties)


def use_local_model(project: Path, server, model: str = "gold-model") -> None:
    """Point the workflow's real runs at *server*; a sandbox run still uses the mock."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"model_vendor: agac-provider.*", "model_vendor: local   # the endpoint in agent_actions.yml", text)
    path.write_text(text.replace("model_name: mock", f"model_name: {model}"), encoding="utf-8")


def queue_rows(project: Path, folder: str = "queue") -> dict[str, dict]:
    """``{ticket id: row}`` of the queue file the sink wrote."""
    rows = json.loads((project / folder / "queue.json").read_text(encoding="utf-8"))
    return {row["id"]: row for row in rows}


def tools_diagram():
    nodes = [
        Node("classify", "classify\n(LLM action)", "llm"),
        Node("mix", "category_mix\n(check tool)", "check"),
        Node("assign", "assign\n(record tool)", "tool"),
        Node("order", "order_queue\n(file tool)", "tool"),
        Node("load", "team_load\n(file tool)", "tool"),
        Node("export", "export_queue\n(sink: queue.json)", "tool"),
    ]
    edges = [Edge("classify", "mix"), Edge("mix", "assign", "passed"),
             Edge("assign", "order"), Edge("assign", "load"), Edge("order", "export")]
    return flow(nodes, edges, title="The tools this notebook adds after classify",
                note="summarize and draft_reply are unchanged and not drawn. Green boxes run Python code.")


def lineage_diagram():
    nodes = [
        Node("in", "24 records after assign\n(T-03 is one of them)", "data"),
        Node("order", "order_queue returns\nsource_index: i (T-03's place)", "tool"),
        Node("kept", "T-03: same source_guid,\nlineage of 3 steps", "data"),
        Node("load", "team_load returns\nsource_index: None", "tool"),
        Node("new", "4 new records: new source_guid,\nlineage of 1 step,\naggregated_by", "store"),
    ]
    edges = [Edge("in", "order"), Edge("order", "kept"), Edge("in", "load"), Edge("load", "new")]
    return flow(nodes, edges, title="What source_index does to a record's identity",
                note="An int names the input the output belongs to; None makes a new record.")
