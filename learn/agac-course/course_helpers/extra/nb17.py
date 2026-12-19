"""Helpers of notebook 17: the help centre files, file edits, and reading searches."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from course_helpers.shell import agac

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
PROMPTS = "prompt_store/triage.md"

READ_TICKET = '''\
from agent_actions import udf_tool

# Canonical keywords: two tickets that say the same thing in other words share one.
KEYWORDS = {"billing": ("charge", "billed", "invoice", "refund", "payment", "card"),
            "login": ("password", "login", "two-factor", "sso", "codes"),
            "plan": ("seat", "plan", "upgrade", "discount", "subscription"),
            "bug": ("crash", "sync", "slow", "error", "missing", "export")}


@udf_tool()
def read_ticket(data):
    """The ticket's text and its keywords, for the search of similar tickets."""
    text = data["source"]["subject"] + ". " + data["source"]["body"]
    found = [k for k, words in KEYWORDS.items() if any(w in text.lower() for w in words)]
    return {"ticket_id": data["source"]["id"], "text": text, "keywords": found}
'''


def copy_help_center(work: Path, project: Path) -> Path:
    """Write the sandbox starter (`agac init`, offline) and copy its help centre into *project*."""
    agac("init", "starter", "--template", "sandbox", cwd=work, expect=0, show=False)
    shutil.copytree(work / "starter" / "knowledge" / "help_center", project / "knowledge" / "help_center")
    return work / "starter"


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


def search(project: Path, text: str, *methods: str, k: int = 2) -> dict:
    """`agac knowledge search help_center TEXT --json` as a dict, not printed."""
    args = ["knowledge", "search", "help_center", text, "-k", str(k), "--json"]
    for method in methods:
        args += ["--method", method]
    return json.loads(agac(*args, cwd=project, expect=0, show=False).out)


def words(text: str) -> int:
    return len(text.split())
