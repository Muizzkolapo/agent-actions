"""Helpers of notebook 26: collect every decision record and interview box from the sources.

The tables are built when the notebook runs, so they always match the other notebooks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from course_helpers.paths import COURSE

_DECISION = re.compile(r"^#### 🧭 Decision (D\d+) · (.+)$", re.M)
_BOX_PART = re.compile(r"^> - \*\*(The problem|Why it happened|How agac solves it|The limits I must admit):\*\*\s*(.*)$")


@dataclass
class Decision:
    id: str
    question: str
    notebook: str
    choice: str = ""
    production: str = ""


@dataclass
class Box:
    notebook: str
    topic: str
    parts: dict[str, str] = field(default_factory=dict)


def _sources() -> list[tuple[str, str]]:
    return [(p.name[:2], p.read_text(encoding="utf-8"))
            for p in sorted((COURSE / "src").glob("[0-9][0-9]_*.md")) if p.name[:2] != "26"]


def _paragraph(text: str, label: str) -> str:
    """The text after **label** up to the next blank line, joined into one line."""
    match = re.search(r"\*\*" + re.escape(label) + r"\*\*\s*(.+?)(?:\n\s*\n|\n\+\+\+|\Z)", text, re.S)
    return " ".join(match.group(1).split()) if match else ""


def decisions() -> list[Decision]:
    """Every 🧭 Decision record, in the order D1, D2, …"""
    found = []
    for notebook, text in _sources():
        for match in _DECISION.finditer(text):
            block = text[match.end():].split("\n#### ", 1)[0].split("\n## ", 1)[0]
            found.append(Decision(match[1], match[2].strip(), notebook,
                                  _paragraph(block, "Choice:"), _paragraph(block, "In production:")))
    return sorted(found, key=lambda d: int(d.id[1:]))


def boxes() -> list[Box]:
    """Every 🎤 Say it in the interview box, with the heading of the section it closes."""
    found = []
    for notebook, text in _sources():
        heading = ""
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.startswith("## "):
                heading = line[3:].strip()
            if line.startswith("> **🎤 Say it in the interview**"):
                box, key = Box(notebook, heading), None
                for part in lines[i + 1:]:
                    if not part.startswith(">"):
                        break
                    match = _BOX_PART.match(part)
                    if match:
                        key = match[1]
                        box.parts[key] = match[2].strip()
                    elif key:
                        box.parts[key] += " " + part.lstrip("> ").strip()
                found.append(box)
    return found


def checked_values() -> dict[tuple[str, str], str]:
    """Every '✔ label: value' line that the built notebooks printed, as {(notebook, label): value}.

    These are numbers that a notebook measured and checked when it ran, so an answer that quotes
    them quotes a run, not a memory.
    """
    import json

    found: dict[tuple[str, str], str] = {}
    for path in sorted((COURSE / "notebooks").glob("[0-9][0-9]_*.ipynb")):
        if path.name.endswith(".FAILED.ipynb"):
            continue
        cells = json.loads(path.read_text(encoding="utf-8"))["cells"]
        for cell in cells:
            for output in cell.get("outputs", []):
                text = "".join(output.get("text", [])) if output.get("output_type") == "stream" else ""
                for match in re.finditer(r"^✔ (.+?): (.+)$", text, re.M):
                    label, number = match[1], 2
                    while (path.name[:2], label) in found:      # a before-and-after pair shares a label
                        label, number = f"{match[1]} ({number})", number + 1
                    found[(path.name[:2], label)] = match[2].strip().strip("'")
    return found
