"""Helpers of notebook 04: grow the ticket project from one action to the data_flow stage.

Each ``add_*`` function writes one part of the stage ``data_flow`` (taken from
``running_example``) and prints the text it adds, so the notebook shows every change.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from course_helpers import running_example
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.shell import agac
from course_helpers.workspace import write_files

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
PROMPTS = "prompt_store/triage.md"

_STAGE = running_example._files("data_flow")
_STAGE_WORKFLOW = _STAGE[WORKFLOW_FILE]
SUMMARIZE_ACTION = "\n" + _STAGE_WORKFLOW[_STAGE_WORKFLOW.index("  - name: summarize"):
                                          _STAGE_WORKFLOW.index("  - name: draft_reply")].rstrip() + "\n"
DRAFT_ACTION = "\n" + _STAGE_WORKFLOW[_STAGE_WORKFLOW.index("  - name: draft_reply"):]
SEED_LINES = _STAGE_WORKFLOW[_STAGE_WORKFLOW.index("  context_scope:\n    seed:"):_STAGE_WORKFLOW.index("\nactions:")]
_STAGE_PROMPTS = _STAGE[PROMPTS]
SUMMARIZE_PROMPT = _STAGE_PROMPTS[_STAGE_PROMPTS.index("\n{prompt Summarize}"):_STAGE_PROMPTS.index("\n{prompt Draft_Reply}")]
RULES_LINE = "\nRules: {{ seed.policy.reply_rules.tone }} At most {{ seed.policy.reply_rules.max_words }} words.\n"
DRAFT_PROMPT = _STAGE_PROMPTS[_STAGE_PROMPTS.index("\n{prompt Draft_Reply}"):].replace(RULES_LINE, "")


def _append(project: Path, relative: str, text: str, show: str = "yaml") -> None:
    path = project / relative
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + text, encoding="utf-8")
    print(f"--- added to {relative} ---{text.rstrip()}")


def edit(project: Path, old: str, new: str, relative: str = WORKFLOW_FILE) -> None:
    """Replace *old* by *new* in one file, and print the change."""
    path = project / relative
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{relative} does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"{relative}:")
    for line in old.strip("\n").splitlines():
        print("  -", line)
    for line in new.strip("\n").splitlines():
        print("  +", line)


def add_summarize(project: Path) -> None:
    write_files(project, {"schema/triage/summary.yml": _STAGE["schema/triage/summary.yml"]})
    _append(project, PROMPTS, SUMMARIZE_PROMPT)
    _append(project, WORKFLOW_FILE, SUMMARIZE_ACTION)


def add_draft_reply(project: Path) -> None:
    """Add draft_reply as the stage has it, but without its dependencies line."""
    write_files(project, {"schema/triage/reply.yml": _STAGE["schema/triage/reply.yml"]})
    _append(project, PROMPTS, DRAFT_PROMPT)
    _append(project, WORKFLOW_FILE, DRAFT_ACTION.replace("    dependencies: [classify, summarize]\n", ""))


def add_seed(project: Path) -> None:
    write_files(project, {"seed_data/policy.yml": _STAGE["seed_data/policy.yml"]})
    edit(project, "    file_type: [json]\n", "    file_type: [json]\n" + SEED_LINES)
    edit(project, "Plan: {{ source.tier }}\n{end_prompt}", "Plan: {{ source.tier }}\n" + RULES_LINE + "{end_prompt}",
         relative=PROMPTS)


def differences_from_stage(project: Path) -> list[str]:
    """The files of the data_flow stage whose text differs in *project* (an empty list: none)."""
    return [name for name, text in _STAGE.items()
            if isinstance(text, str) and (project / name).read_text(encoding="utf-8") != text]


def calls(project: Path) -> int:
    from course_helpers import store
    return store.usage(project)["total"]["calls"]


def run_seconds(result) -> float:
    """The run time agac prints on its last line (``✓ 3.5s — 3 completed``)."""
    return float(re.findall(r"[✓✗] (\d+\.\d+)s — ", result.text)[-1])


def traces(project: Path, action: str) -> list[dict]:
    result = agac("traces", "-w", "triage", "--sandbox", "-A", action, "--json", cwd=project,
                  show=False, expect=0)
    return json.loads(result.out)


def context_of(project: Path, action: str, source_guid: str) -> str:
    """The context block one record of *action* was sent with (``agac traces``)."""
    return next(t["llm_context"] for t in traces(project, action) if t["source_guid"] == source_guid)


def characters_sent(project: Path, action: str) -> int:
    """Characters of the prompts and context blocks of every request of *action*."""
    return sum(len(t["compiled_prompt"] or "") + len(t["llm_context"] or "") for t in traces(project, action))


def write_sla_files(project: Path) -> None:
    files = {f"seed_data/sla_{tier}.md": f"Promise a first answer within {hours} hours ({tier} plan).\n"
             for tier, hours in [("free", 24), ("pro", 8), ("enterprise", 2)]}
    write_files(project, files)
    for name, text in files.items():
        print(f"{name}: {text.strip()}")


def set_tier(project: Path, ticket: str, tier: str) -> None:
    path = project / "agent_workflow/triage/agent_io/staging/tickets.json"
    tickets = json.loads(path.read_text(encoding="utf-8"))
    for position, t in enumerate(tickets):
        if t["id"] == ticket:
            print(f"tickets.json: {ticket} (position {position} when counted from 0) gets tier '{tier}'")
            t["tier"] = tier
    path.write_text(json.dumps(tickets, indent=2) + "\n", encoding="utf-8")


def levels_diagram():
    nodes = [
        Node("in", "staging/tickets.json\n(24 records)", "data"),
        Node("c", "classify\nlevel 0", "llm"),
        Node("s", "summarize\nlevel 0", "llm"),
        Node("d", "draft_reply\nlevel 1", "llm"),
    ]
    edges = [Edge("in", "c"), Edge("in", "s"), Edge("c", "d", "category, urgency"), Edge("s", "d", "summary")]
    return flow(nodes, edges, title="The ticket workflow as a graph",
                note="An arrow between two actions is a dependency: draft_reply waits for both actions of level 0.")


def wrong_reference(project: Path, bad: str, good: str | None) -> None:
    """Put *bad* into the Draft_Reply prompt: in place of *good*, or on a line of its own."""
    path = project / PROMPTS
    text = path.read_text(encoding="utf-8")
    text = text.replace(good, bad, 1) if good else text.replace(
        "Plan: {{ source.tier }}\n", "Plan: {{ source.tier }}\nChannel: " + bad + "\n", 1)
    path.write_text(text, encoding="utf-8")


def first_hint(result) -> str:
    """The first ``Hint:`` of a refusal, or ``(none)``."""
    found = result.find(r"Hint: (.*?)(?= \[X\]| ={5,}| Total:|$)")
    return found[0] if found else "(none)"


def set_observe(project: Path, new: str) -> None:
    """Replace the observe line of draft_reply (and a drop line after it, if any) by *new*."""
    path = project / WORKFLOW_FILE
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("      observe: [classify.category"))
    end = start + 1 + (lines[start + 1].startswith("      drop:"))
    path.write_text("".join(lines[:start]) + new + "".join(lines[end:]), encoding="utf-8")
    print("draft_reply, context_scope:\n" + new.rstrip())


def set_context_block(project: Path, setting: str) -> None:
    path = project / WORKFLOW_FILE
    text = re.sub(r"\n    context_block: \w+", "", path.read_text(encoding="utf-8"))
    text = text.replace("      passthrough: [source.id]\n", f"      passthrough: [source.id]\n    context_block: {setting}\n")
    path.write_text(text, encoding="utf-8")


def record_of(records: list[dict], ticket: str) -> dict:
    return next(r for r in records if r["content"]["source"]["id"] == ticket)
