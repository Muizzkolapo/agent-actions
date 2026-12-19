"""Read what a run stored, as Python values, through agac's own JSON output.

Each function runs one read command (``agac records``, ``dispositions --json``,
``usage --json``, ``status --json``) without printing it. A notebook shows the command
itself the first time it uses it, then reads values with these functions.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from course_helpers.shell import agac


def _read(project: Path, *args: str, sandbox: bool) -> Any:
    result = agac(*args, *(["--sandbox"] if sandbox else []), cwd=project, show=False, expect=0)
    return json.loads(result.out)


def records(project: Path, action: str, workflow: str = "triage", sandbox: bool = True) -> list[dict]:
    """Every record *action* stored (``agac records -w <workflow> -A <action>``)."""
    return _read(project, "records", "-w", workflow, "-A", action, sandbox=sandbox)


def answers(project: Path, action: str, field: str, workflow: str = "triage", sandbox: bool = True,
            key: str = "id") -> dict[str, Any]:
    """``{ticket id: value of <action>.<field>}`` for each stored record of *action*."""
    out = {}
    for record in records(project, action, workflow, sandbox):
        content = record.get("content", {})
        out[content.get("source", {}).get(key, record.get("source_guid"))] = content.get(action, {}).get(field)
    return out


def dispositions(project: Path, workflow: str = "triage", sandbox: bool = True) -> dict[str, dict]:
    """``{action: {disposition: count, ...}}`` (``agac dispositions --json``)."""
    data = _read(project, "dispositions", "-w", workflow, "--json", sandbox=sandbox)
    return {a["name"]: {**a["counts"], "total": a["total"], "records": a["records"],
                        "sent_elsewhere": a.get("sent_elsewhere", 0)} for a in data["actions"]}


def usage(project: Path, workflow: str = "triage", sandbox: bool = True) -> dict:
    """The ``agac usage --json`` report: calls and tokens per action and kind."""
    return _read(project, "usage", "-w", workflow, "--json", sandbox=sandbox)


def status(project: Path, workflow: str = "triage", sandbox: bool = True) -> dict:
    """The ``agac status --json`` report: each action's status."""
    return _read(project, "status", "-w", workflow, "--json", sandbox=sandbox)
