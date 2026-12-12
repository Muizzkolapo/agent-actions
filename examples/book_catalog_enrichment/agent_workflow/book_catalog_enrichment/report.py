"""Write the entry table of book_catalog_enrichment, and score it against the golden records.

Run it from the project root after a run:

    python agent_workflow/book_catalog_enrichment/report.py              # a real run
    python agent_workflow/book_catalog_enrichment/report.py --sandbox    # a sandbox run

It reads the records with `agac records` and writes to output/:

    entries.csv  one row per book: class, quote, topics, note, similar books, status,
                 reasons, the HITL verdict, and three empty columns for the person who
                 decides
    eval.md      each book against the class that a library gave it (golden_check)
"""

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

WORKFLOW = "book_catalog_enrichment"
OUT = Path("output")


def json_list(stdout: str) -> list:
    """The JSON list that `agac records` prints last; log lines may come before it."""
    lines = stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line in ("[", "[]")]
    return json.loads("\n".join(lines[starts[-1] :])) if starts else []


def records(action: str, sandbox: bool) -> dict[str, dict]:
    """The content of each record of one action, by book id."""
    cmd = ["agac", "records", "-w", WORKFLOW, "-A", action] + (["--sandbox"] if sandbox else [])
    try:
        run = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit("agac not found: activate the environment where agent-actions is installed")
    if run.returncode != 0:
        print(f"{' '.join(cmd)} failed:\n{run.stderr.strip()}", file=sys.stderr)
        return {}
    rows = json_list(run.stdout)
    out = {}
    for row in rows:
        content = row.get("content") or {}
        book_id = (content.get("assemble_entry") or {}).get("book_id")
        if book_id:
            out[book_id] = content
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", action="store_true", help="read the sandbox run")
    args = parser.parse_args()

    checked = records("golden_check", args.sandbox)
    if not checked:
        sandbox = " --sandbox" if args.sandbox else ""
        sys.exit(f"No entry found. Run: agac run -w {WORKFLOW}{sandbox} --wait")
    approved = records("approve_entry", args.sandbox)

    OUT.mkdir(exist_ok=True)
    rows = []
    lines = ["| Book | Status | Class | Library class | Similar books |", "|---|---|---|---|---|"]
    matches = 0
    for book_id, content in sorted(checked.items()):
        entry = content["assemble_entry"]
        check = content["golden_check"]
        similar = "; ".join(s["title"] for s in entry["similar"])
        rows.append(
            {
                "book_id": book_id,
                "title": entry["title"],
                "lcc_class": entry["lcc_class"],
                "evidence": entry["evidence"],
                "topics": "; ".join(entry["topics"]),
                "note": entry["note"],
                "similar": similar,
                "status": entry["status"],
                "reasons": "; ".join(entry["reasons"]),
                "approval": (approved.get(book_id, {}).get("approve_entry") or {}).get(
                    "hitl_status", ""
                ),
                "decision": "",
                "decided_by": "",
                "override_reason": "",
            }
        )
        matches += bool(check["matches_golden"])
        lines.append(
            f"| {entry['title'][:40]} | {entry['status']} | {entry['lcc_class'] or '-'} "
            f"| {check['golden_number'] or '-'} | {similar or '-'} |"
        )
    with open(OUT / "entries.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    ready = sum(r["status"] == "ready" for r in rows)
    (OUT / "eval.md").write_text(
        "# book_catalog_enrichment against the golden records\n\n"
        f"1. {matches} of {len(rows)} books get the main class that a library gave them.\n"
        f"2. Status: {ready} ready, {len(rows) - ready} needs_person.\n\n"
        "The golden record is the LCC number of the Open Library record\n"
        "(seed_data/golden_books.json). A person approves each entry in the HITL step.\n\n"
        + "\n".join(lines)
        + "\n",
        encoding="utf-8",
    )
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {OUT}/entries.csv and eval.md: {matches} of {len(rows)} match the golden "
        f"class, {ready} ready"
    )


if __name__ == "__main__":
    main()
