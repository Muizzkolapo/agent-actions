"""Helpers of notebook 16: stand-in models, file edits, and reading prompt_debug output."""

from __future__ import annotations

import re
from pathlib import Path

from course_helpers import running_example

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
PROMPTS = "prompt_store/triage.md"

_GOLD = running_example.gold()
_BY_SUBJECT = {t["subject"]: t["id"] for t in running_example.tickets()}


def ticket_of(prompt_text: str) -> str | None:
    found = re.search(r"^Subject: (.*)$", prompt_text, flags=re.MULTILINE)
    return _BY_SUBJECT.get(found.group(1).strip()) if found else None


def text_model(prompt_text: str, schema_properties: dict, model: str) -> str:
    """A stand-in for a small model that answers in plain words, never in JSON.

    It gives the correct category, but writes "Billing." for T-01 and T-06.
    """
    ticket = ticket_of(prompt_text)
    if ticket in ("T-01", "T-06"):
        return "Billing."
    return _GOLD.get(ticket, {"category": "account"})["category"]


def gold_classifier(prompt_text: str, schema_properties: dict, model: str) -> dict:
    """A stand-in classifier that gives the correct category and urgency of each ticket."""
    return dict(_GOLD.get(ticket_of(prompt_text), {"category": "account", "urgency": "normal"}))


def edit(project: Path, relative: str, old: str, new: str, quiet: bool = False) -> None:
    """Replace *old* by *new* in one project file, and print the change."""
    path = project / relative
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{relative} does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    if quiet:
        return
    print(relative + ":")
    for line in old.splitlines():
        print("  -", line)
    for line in new.splitlines():
        print("  +", line)


def debug_prompts(output: str) -> list[str]:
    """The prompts that `prompt_debug: true` printed, in the order of the run."""
    text = re.sub(r"^\d\d:\d\d:\d\d \| ", "", output, flags=re.MULTILINE)
    return [block.split("[Context Data Preview]")[0].strip().split("=" * 50)[-1].strip()
            for block in text.split("DEBUG MODE: Prompt being sent to the agent")[1:]]


def show_prompt(output: str, index: int = 0) -> None:
    """Print one prompt that `prompt_debug: true` printed."""
    prompts = debug_prompts(output)
    print(f"--- the prompt of record {index + 1} of {len(prompts)} ---")
    print(prompts[index])


def use_server(project: Path, server, vendor_line: str) -> None:
    """Replace the model lines of the workflow's defaults by *vendor_line* (the server's url filled in)."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    old = "  model_vendor: agac-provider   # the offline mock; a real vendor and model go here\n  model_name: mock\n"
    path.write_text(text.replace(old, vendor_line.format(url=server.url)), encoding="utf-8")
