"""Write the triage table of support_resolution, and score it against the golden records.

Run it from the example folder after a run:

    python agent_workflow/support_resolution/report.py              # a real run
    python agent_workflow/support_resolution/report.py --sandbox    # a sandbox run

It reads the records with `agac records` and writes to output/:

    triage.csv   one row per ticket: the labels, the team, the status, the reasons, the
                 summary, the reply, the HITL verdict, and three empty columns for the
                 person who decides
    eval.md      each ticket against its golden record (the golden_check action), with the
                 match rate of each field
"""

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

WORKFLOW = "support_resolution"
OUT = Path("output")
GOLDEN = Path("agent_workflow/support_resolution/seed_data/golden_tickets.json")
FIELDS = ("issue_type", "severity", "product_area", "assigned_team")


def json_list(stdout: str) -> list:
    """The JSON list that `agac records` prints last; log lines may come before it."""
    lines = stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line in ("[", "[]")]
    return json.loads("\n".join(lines[starts[-1] :])) if starts else []


def records(action: str, sandbox: bool) -> dict[str, dict]:
    """The content of each record of one action, by ticket id."""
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
        ticket_id = (content.get("source") or {}).get("id") or (
            content.get("format_output") or {}
        ).get("ticket_id")
        if ticket_id:
            out[ticket_id] = content
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", action="store_true", help="read the sandbox run")
    args = parser.parse_args()

    triaged = records("format_output", args.sandbox)
    if not triaged:
        sandbox = " --sandbox" if args.sandbox else ""
        sys.exit(f"No triage found. Run: agac run -w {WORKFLOW}{sandbox} --wait")
    reviewed = records("review_triage", args.sandbox)
    checked = records("golden_check", args.sandbox)
    golden = {g["ticket_id"]: g for g in json.loads(GOLDEN.read_text(encoding="utf-8"))}

    OUT.mkdir(exist_ok=True)
    rows = []
    for ticket_id, content in sorted(triaged.items()):
        t = content["format_output"]
        rows.append(
            {
                "ticket_id": ticket_id,
                "title": t["title"],
                **{field: t[field] for field in FIELDS},
                "rule_team": t["rule_team"],
                "status": t["status"],
                "reasons": t["reasons"],
                "summary": t["summary"],
                "suggested_response": t["suggested_response"],
                "approval": (reviewed.get(ticket_id, {}).get("review_triage") or {}).get(
                    "hitl_status", ""
                ),
                "decision": "",
                "decided_by": "",
                "override_reason": "",
            }
        )
    with open(OUT / "triage.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    lines = [
        "| Ticket | Type | Severity | Area | Team | Status | Differences |",
        "|---|---|---|---|---|---|---|",
    ]
    matches = 0
    per_field = dict.fromkeys(FIELDS, 0)
    for r in rows:
        check = (checked.get(r["ticket_id"]) or {}).get("golden_check") or {}
        gold = golden.get(r["ticket_id"], {})
        matches += bool(check.get("matches_golden"))
        for field in FIELDS:
            per_field[field] += r[field] == gold.get(field)
        lines.append(
            f"| {r['ticket_id']} | {r['issue_type']} | {r['severity']} | {r['product_area']} "
            f"| {r['assigned_team']} | {r['status']} | {check.get('differences') or '-'} |"
        )
    ready = sum(r["status"] == "ready" for r in rows)
    wrong_ready = [
        r["ticket_id"]
        for r in rows
        if r["status"] == "ready"
        and r["assigned_team"] != golden.get(r["ticket_id"], {}).get("assigned_team")
    ]
    field_line = ", ".join(f"{field} {n} of {len(rows)}" for field, n in per_field.items())
    (OUT / "eval.md").write_text(
        "# support_resolution against the golden records\n\n"
        f"1. {matches} of {len(rows)} tickets match their golden record in all four fields.\n"
        f"2. Each field: {field_line}.\n"
        f"3. Status: {ready} ready, {len(rows) - ready} needs_person.\n"
        f"4. Marked ready with the wrong team: {', '.join(wrong_ready) or 'none'}.\n\n"
        f"The golden records are in {GOLDEN}.\n"
        "A person approves each triage in the HITL step before the reply goes out.\n\n"
        + "\n".join(lines)
        + "\n",
        encoding="utf-8",
    )
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {OUT}/triage.csv and eval.md: {matches} of {len(rows)} match the golden record, "
        f"{ready} ready, {len(rows) - ready} needs_person"
    )


if __name__ == "__main__":
    main()
