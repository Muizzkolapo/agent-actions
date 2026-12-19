"""Helpers of notebook 27: find a claim in the docs or the code by its words, keep the status
of each case for the summary table, and a few small project edits.

A claim is found by its words, not by a fixed line number, and its line number is checked:
when the docs change, the build stops and the notebook must be read again.
"""

from __future__ import annotations

import re
from pathlib import Path

import agent_actions

from course_helpers.checks import check
from course_helpers.paths import COURSE
from course_helpers.show import table

REPO = COURSE.parent.parent
DOCS = REPO / "docs.agent-actions" / "docs"
PACKAGE = Path(agent_actions.__file__).parent          # the installed agac v5.1.0
WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

_cases: dict[str, list[str]] = {}


def _resolve(path: str) -> Path:
    if path.startswith("docs/"):
        return DOCS / path.removeprefix("docs/")
    if path.startswith("agent_actions/"):
        return PACKAGE / path.removeprefix("agent_actions/")
    return REPO / path


def claim(path: str, words: str, line: int | None = None) -> None:
    """Print the line of *path* that holds *words*, with its number; check the number when given.

    *path* starts with `docs/` (the docs), `agent_actions/` (the installed code), or is a
    path in the repository.
    """
    for number, text in enumerate(_resolve(path).read_text(encoding="utf-8").splitlines(), 1):
        if words in text:
            shown = text.strip()
            if len(shown) > 160:
                start = max(0, shown.index(words) - 60)
                shown = ("…" if start else "") + shown[start:start + 160] + "…"
            print(f"{path}:{number}: {shown}")
            if line is not None:
                check(f"{path}: the line of the claim", number, line)
            return
    raise ValueError(f"{path} no longer holds {words!r}: read the case again")


def lines_with(word: str, folder: str = "") -> list[str]:
    """Every line of the installed code (under *folder*) that holds *word*, as file:line: text."""
    found = []
    for path in sorted((PACKAGE / folder).rglob("*.py")):
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if word in text:
                found.append(f"agent_actions/{path.relative_to(PACKAGE)}:{number}: {text.strip()}")
    return found


def record(case: str, title: str, where: str, still_true: bool, notebook: str) -> None:
    """Keep one case for the summary table, and print its status."""
    status = "still true" if still_true else "fixed"
    _cases[case] = [case, title, where, status, notebook]
    print(f"Case {case}: {status}")


def summary() -> None:
    rows = list(_cases.values())
    table(rows, headers=["case", "what", "docs path", "status in v5.1.0", "notebook"],
          title=f"The {len(rows)} cases, checked on agac v5.1.0",
          read="'still true' means the docs or the message still say what the code does not do.")


def answers(project: Path, sandbox: bool = True) -> dict:
    """{ticket: (category, urgency)} of the stored classify answers."""
    from course_helpers import store
    urgency = store.answers(project, "classify", "urgency", sandbox=sandbox)
    return {t: (c, urgency[t]) for t, c in store.answers(project, "classify", "category", sandbox=sandbox).items()}


def edit(project: Path, old: str, new: str, file: str = WORKFLOW_FILE) -> None:
    path = project / file
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{file} does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def use_local(project: Path, server) -> None:
    """Point the ticket project at a local StubModel server (endpoint `local`)."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    edit(project, "model_vendor: agac-provider", "model_vendor: local")


def refund_model(prompt: str, schema_properties: dict, model: str) -> dict:
    """A model that answers `refund`, outside the schema, for a ticket that asks for a refund."""
    return {"category": "refund" if "refund" in prompt.lower() else "billing", "urgency": "normal"}


def yaml_blocks(path: str) -> list[tuple[int, str]]:
    """The ```yaml blocks of a docs page, with the line where each starts."""
    lines = _resolve(path).read_text(encoding="utf-8").splitlines()
    blocks, i = [], 0
    while i < len(lines):
        if lines[i].strip() == "```yaml":
            end = i + 1
            while lines[end].strip() != "```":
                end += 1
            blocks.append((i + 2, "\n".join(lines[i + 1:end])))
            i = end
        i += 1
    return blocks


def tables_of(store_file: Path) -> list[str]:
    import sqlite3
    with sqlite3.connect(store_file) as db:
        return [row[0] for row in db.execute("select name from sqlite_master where type='table' "
                                             "and name not like 'sqlite_%' order by name")]


def mentions(word: str, path: str = "docs/") -> int:
    """How many docs files hold *word*."""
    root = _resolve(path)
    return sum(1 for p in root.rglob("*.md") if word in p.read_text(encoding="utf-8"))


def count_files(folder: Path) -> int:
    return len([p for p in folder.iterdir() if p.is_file()]) if folder.exists() else 0


def related_skills(skill: str) -> list[str]:
    text = (PACKAGE / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    part = text.split("## Related skills", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^- `([\w-]+)`", part, flags=re.MULTILINE)
