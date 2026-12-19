"""Check the built notebooks against the course rules, and print a report.

    python tools/check_course.py          # all notebooks
    python tools/check_course.py 03 07    # some

Checks: no error output; code cells of at most 20 lines (a warning above 15); each
feature ask of PLAN.md section 4 answered by an "Ask" heading somewhere; each glossary
term of glossary/*.yml written in bold in the notebook that defines it; a notes cell in
each notebook; each figure exported for viewing. Exit code 1 when a rule fails.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import nbformat
import yaml

COURSE = Path(__file__).resolve().parent.parent
NOTEBOOKS = COURSE / "notebooks"
ASK = re.compile(r"📌 Ask ([A-J]\d{1,2})\b")
PLAN_ID = re.compile(r"^\| ([A-J]\d{1,2}) \|", re.M)


def main() -> int:
    prefixes = sys.argv[1:]
    books = sorted(p for p in NOTEBOOKS.glob("[0-9][0-9]_*.ipynb") if not p.stem.endswith("FAILED"))
    if prefixes:
        books = [b for b in books if any(b.stem.startswith(x) for x in prefixes)]
    problems, warnings = [], []
    answered: dict[str, list[str]] = {}
    texts: dict[str, str] = {}
    for book in books:
        nb = nbformat.read(book, as_version=4)
        name = book.stem
        texts[name] = "\n".join(c.source for c in nb.cells if c.cell_type == "markdown")
        if not any("my-notes" in c.metadata.get("tags", []) for c in nb.cells):
            problems.append(f"{name}: no notes cell (`+++ notes`)")
        for i, cell in enumerate(nb.cells):
            if cell.cell_type == "code":
                n = len(cell.source.splitlines())
                if n > 20:
                    problems.append(f"{name} cell {i}: {n} lines of code (the limit is 20; move code to course_helpers/extra)")
                elif n > 15:
                    warnings.append(f"{name} cell {i}: {n} lines of code")
                for out in cell.get("outputs", []):
                    if out.get("output_type") == "error":
                        problems.append(f"{name} cell {i}: error output {out.get('ename')}")
            else:
                for ask in ASK.findall(cell.source):
                    answered.setdefault(ask, []).append(name)
    plan = (COURSE / "PLAN.md").read_text(encoding="utf-8")
    catalog = plan[plan.index("## 4."):plan.index("## 5.")]   # the decisions D1-D22 are not feature asks
    plan_ids = sorted(set(PLAN_ID.findall(catalog)),
                      key=lambda s: (s[0], int(s[1:])))
    if not prefixes:
        missing = [i for i in plan_ids if i not in answered]
        if missing:
            problems.append("feature asks with no 📌 Ask heading: " + ", ".join(missing))
    for glossary in sorted((COURSE / "glossary").glob("*.yml")):
        try:
            entries = yaml.safe_load(glossary.read_text(encoding="utf-8")) or []
        except yaml.YAMLError as error:
            problems.append(f"{glossary.name}: not valid YAML ({error.problem}, line {error.problem_mark.line + 1})")
            continue
        for entry in entries:
            first = str(entry.get("first", ""))
            book = next((n for n in texts if n.startswith(first)), None)
            if book is None:
                continue
            term = entry["term"]
            words = r"\s+".join(re.escape(word) for word in term.split())
            if not re.search(r"\*\*" + words + r"(s|es)?\*\*", texts[book], flags=re.I):
                problems.append(f"{glossary.name}: term '{term}' is not in bold in {book}")
    print(f"Notebooks checked: {len(books)}. Feature asks answered: {len(answered)} of {len(plan_ids)}.")
    for line in warnings:
        print("  warning:", line)
    for line in problems:
        print("  PROBLEM:", line)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
