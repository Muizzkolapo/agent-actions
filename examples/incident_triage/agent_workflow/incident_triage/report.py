"""Write the triage table of incident_triage, and score it against the golden records.

Run it from the project root after a run:

    python agent_workflow/incident_triage/report.py              # a real run
    python agent_workflow/incident_triage/report.py --sandbox    # a sandbox run

It reads the records with `agac records` and writes to output/:

    triage.csv   one row per incident: severity, teams, status, reasons, first steps, the
                 HITL verdict, and three empty columns for the person who decides
    eval.md      each incident against its golden record (the golden_check action), with
                 the wrong pages and the missed pages
"""

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

WORKFLOW = "incident_triage"
OUT = Path("output")
PAGE = {"SEV1", "SEV2"}


def json_list(stdout: str) -> list:
    """The JSON list that `agac records` prints last; log lines may come before it."""
    lines = stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line in ("[", "[]")]
    return json.loads("\n".join(lines[starts[-1] :])) if starts else []


def records(action: str, sandbox: bool) -> dict[str, dict]:
    """The content of each record of one action, by incident id."""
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
        incident_id = (content.get("source") or {}).get("incident_id") or (
            content.get("format_triage_output") or {}
        ).get("incident_id")
        if incident_id:
            out[incident_id] = content
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", action="store_true", help="read the sandbox run")
    args = parser.parse_args()

    triaged = records("format_triage_output", args.sandbox)
    if not triaged:
        sandbox = " --sandbox" if args.sandbox else ""
        sys.exit(f"No triage found. Run: agac run -w {WORKFLOW}{sandbox} --wait")
    approved = records("approve_page", args.sandbox)
    checked = records("golden_check", args.sandbox)
    golden = {
        g["incident_id"]: g
        for g in json.loads(Path("seed_data/golden_incidents.json").read_text(encoding="utf-8"))
    }

    OUT.mkdir(exist_ok=True)
    rows = []
    for incident_id, content in sorted(triaged.items()):
        t = content["format_triage_output"]
        rows.append(
            {
                "incident_id": incident_id,
                "severity": t["severity"],
                "component": t["component"],
                "teams": ", ".join(t["teams"]),
                "status": t["status"],
                "reasons": "; ".join(t["reasons"]),
                "symptom": t["symptom"],
                "past_incident": t["past_incident_id"],
                "first_steps": " | ".join(t["first_steps"]),
                "approval": (approved.get(incident_id, {}).get("approve_page") or {}).get(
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
        "| Incident | Severity | Golden | Team | Status | Differences |",
        "|---|---|---|---|---|---|",
    ]
    matches, wrong_pages, missed_pages = 0, [], []
    for r in rows:
        check = (checked.get(r["incident_id"]) or {}).get("golden_check") or {}
        gold = golden.get(r["incident_id"], {})
        matches += bool(check.get("matches_golden"))
        if r["status"] == "page_now" and not check.get("matches_golden"):
            wrong_pages.append(r["incident_id"])
        if gold.get("severity") in PAGE and r["status"] == "ticket":
            missed_pages.append(r["incident_id"])
        differences = "; ".join(check.get("differences") or []) or "-"
        lines.append(
            f"| {r['incident_id']} | {r['severity']} | {gold.get('severity', '?')} "
            f"| {r['teams']} | {r['status']} | {differences} |"
        )
    pages = sum(r["status"] == "page_now" for r in rows)
    people = sum(r["status"] == "needs_person" for r in rows)
    (OUT / "eval.md").write_text(
        "# incident_triage against the golden records\n\n"
        f"1. {matches} of {len(rows)} incidents match their golden record "
        "(component, severity and first team).\n"
        f"2. Status: {pages} page_now, {len(rows) - pages - people} ticket, "
        f"{people} needs_person.\n"
        f"3. Wrong pages (paged, but a field differs): {', '.join(wrong_pages) or 'none'}.\n"
        f"4. Missed pages (golden SEV1 or SEV2, sent as a ticket): "
        f"{', '.join(missed_pages) or 'none'}.\n\n"
        "The golden records are in seed_data/golden_incidents.json. A person approves each\n"
        "triage in the HITL step before a team is paged.\n\n" + "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {OUT}/triage.csv and eval.md: {matches} of {len(rows)} match the golden record, "
        f"{pages} page_now, {people} needs_person"
    )


if __name__ == "__main__":
    main()
