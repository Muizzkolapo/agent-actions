"""Helpers of notebook 00: the system diagram, and tables read from PLAN.md, src/ and glossary/.

The tables are computed when the notebook runs, so they always match the files.
"""

from __future__ import annotations

import re

import yaml

from course_helpers.diagrams import Edge, Node, flow
from course_helpers.paths import COURSE

ASK = re.compile(r"📌 Ask ([A-J]\d{1,2})\b")


def _plan() -> str:
    return (COURSE / "PLAN.md").read_text(encoding="utf-8")


def catalog() -> list[dict]:
    """The feature asks of PLAN.md section 4: id, feature, level, offline, planned notebook."""
    plan = _plan()
    rows = []
    for line in plan[plan.index("## 4."):plan.index("## 5.")].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
        if len(cells) == 5 and re.fullmatch(r"[A-J]\d{1,2}", cells[0]):
            rows.append(dict(zip(("id", "feature", "level", "offline", "planned"), cells)))
    return rows


def notebooks() -> list[list[str]]:
    """The notebook table of PLAN.md section 6: [part, number, title, teaches, decisions]."""
    plan = _plan()
    part_name, rows = "", []
    for line in plan[plan.index("## 6."):plan.index("## 7.")].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 4 or cells[0] in ("NB", "---"):
            continue
        if cells[0].startswith("**Part"):
            part_name = cells[0].strip("*")
        elif re.fullmatch(r"\d\d", cells[0]):
            rows.append([part_name, *cells])
    return rows


def answered() -> dict[str, list[str]]:
    """Which built source (src/NN_*.md) answers each feature ask with a '📌 Ask' heading."""
    found: dict[str, list[str]] = {}
    for source in sorted((COURSE / "src").glob("[0-9][0-9]_*.md")):
        for ask in ASK.findall(source.read_text(encoding="utf-8")):
            found.setdefault(ask, [])
            if source.name[:2] not in found[ask]:
                found[ask].append(source.name[:2])
    return found


def glossary() -> list[list[str]]:
    """Every glossary term, sorted: [term, definition, notebook]."""
    rows = []
    for path in sorted((COURSE / "glossary").glob("*.yml")):
        for entry in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            rows.append([entry["term"], entry["definition"], str(entry.get("first", path.stem))])
    return sorted(rows, key=lambda r: r[0].lower())


def system_diagram():
    nodes = [
        Node("files", "Your files: project file, workflow YAML, prompts, schemas, input records", "data"),
        Node("check", "agac checks the whole workflow before the first call", "check"),
        Node("llm", "LLM action: a model (or the mock in the sandbox)", "llm"),
        Node("tool", "tool action: your Python code", "tool"),
        Node("hitl", "human review action: a person decides", "hitl"),
        Node("rules", "checks on each answer: schema, rules, judges", "check"),
        Node("store", "store (SQLite): records, outcomes, traces", "store"),
        Node("read", "read and repair: records, dispositions, retry, traces, dashboard", "good"),
    ]
    edges = [Edge("files", "check"), Edge("check", "llm", "graph order"), Edge("check", "tool"),
             Edge("check", "hitl"), Edge("llm", "rules"), Edge("tool", "rules"), Edge("hitl", "rules"),
             Edge("rules", "store", "each record"), Edge("store", "read")]
    return flow(nodes, edges, title="agac in one picture",
                note="A refused workflow stops at the check (exit code 1, no model call). "
                     "agac retry sends failed records through the same path again.")
