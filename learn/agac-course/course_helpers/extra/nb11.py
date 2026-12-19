"""Helpers of notebook 11: edit one prompt, count the calls of each action, split the input."""

from __future__ import annotations

import json
from pathlib import Path

from course_helpers import store
from course_helpers.extra.nb10 import calls_per_action, edit_workflow  # noqa: F401
from course_helpers.running_example import tickets

PROMPTS = "prompt_store/triage.md"
STAGING = "agent_workflow/triage/agent_io/staging"


def edit_prompt(project: Path, old: str, new: str) -> None:
    """Replace the text *old* by *new* in prompt_store/triage.md, and print the change."""
    path = project / PROMPTS
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the prompt file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"prompt_store/triage.md:\n  - {old}\n  + {new}")


def new_calls(project: Path, before: dict[str, int]) -> dict[str, int]:
    """The calls of each action since *before* (an earlier ``calls_per_action``)."""
    now = calls_per_action(project)
    return {action: now.get(action, 0) - before.get(action, 0) for action in now}


def reply_of(project: Path, ticket: str) -> str:
    """The stored reply of *ticket* at draft_reply (the mock's fake text)."""
    return store.answers(project, "draft_reply", "reply")[ticket]


def split_staging(project: Path, files: int) -> list[str]:
    """Replace tickets.json by *files* files of the same 24 tickets, in order; return their names."""
    folder = project / STAGING
    (folder / "tickets.json").unlink()
    every = tickets()
    size = len(every) // files
    names = []
    for i in range(files):
        name = f"tickets_{i + 1}.json"
        (folder / name).write_text(json.dumps(every[i * size:(i + 1) * size], indent=2), encoding="utf-8")
        names.append(name)
    return names


def records_stored(project: Path, action: str = "classify") -> int:
    """How many records *action* holds in the sandbox store (the Records column of dispositions)."""
    return store.dispositions(project)[action]["records"]
