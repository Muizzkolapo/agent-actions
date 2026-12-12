"""Write the decision table of support_desk, and score it against the golden records.

Run it from the project root after a run:

    python agent_workflow/support_desk/report.py              # a real run
    python agent_workflow/support_desk/report.py --sandbox    # a sandbox run

It reads the records with `agac records` and writes to output/:

    decisions.csv   one row per ticket: status, reasons, team, reply, citation, tags, and
                    three empty columns for the person who decides
    summary.md      the counts by status and team
    eval.md         each ticket against its golden record (the golden_check action)
"""

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

WORKFLOW = "support_desk"
OUT = Path("output")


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
        print(f"{' '.join(cmd)} failed:\n{run.stderr.strip()}", file=sys.stderr)  # noqa: T201
        return {}
    rows = json_list(run.stdout)
    out = {}
    for row in rows:
        content = row.get("content") or {}
        ticket_id = (content.get("read_ticket") or {}).get("ticket_id")
        if ticket_id:
            out[ticket_id] = content
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", action="store_true", help="read the sandbox run")
    args = parser.parse_args()

    decided = records("decide", args.sandbox)
    if not decided:
        sandbox = " --sandbox" if args.sandbox else ""
        sys.exit(f"No decisions found. Run: agac run -w {WORKFLOW}{sandbox} --wait")
    tagged = records("tag_reply", args.sandbox)
    approved = records("approve_reply", args.sandbox)
    golden = records("golden_check", args.sandbox)

    OUT.mkdir(exist_ok=True)
    rows = []
    for ticket_id, content in sorted(decided.items()):
        d = content["decide"]
        rows.append(
            {
                "ticket_id": ticket_id,
                "status": d["status"],
                "reasons": "; ".join(d["reasons"]),
                "category": d["category"],
                "team": d["team"],
                "sla_hours": d["sla_hours"],
                "urgency": d["urgency"],
                "reply": d["reply"],
                "citation": " ".join(d["citations"]),
                "approval": (approved.get(ticket_id, {}).get("approve_reply") or {}).get(
                    "hitl_status", ""
                ),
                "tags": ", ".join(
                    (tagged.get(ticket_id, {}).get("tag_reply") or {}).get("tags") or []
                ),
                "note": d["note"],
                "decision": "",
                "decided_by": "",
                "override_reason": "",
            }
        )
    with open(OUT / "decisions.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    ready = [r for r in rows if r["status"] == "ready_to_send"]
    teams: dict[str, int] = {}
    for r in rows:
        teams[r["team"]] = teams.get(r["team"], 0) + 1
    (OUT / "summary.md").write_text(
        "\n".join(
            [
                f"# support_desk: {len(rows)} tickets",
                "",
                f"1. Ready to send: {len(ready)}.",
                f"2. Needs a person: {len(rows) - len(ready)}.",
                "3. By team: " + ", ".join(f"{t} {n}" for t, n in sorted(teams.items())) + ".",
                "",
                "The workflow recommends. A person approves each reply in the HITL step.",
                "",
            ]
        ),
        encoding="utf-8",
    )

    lines = [
        "| Ticket | Category | Team | Article | Status | Differences |",
        "|---|---|---|---|---|---|",
    ]
    scores, unsafe = [], 0
    for r in rows:
        check = (golden.get(r["ticket_id"]) or {}).get("golden_check") or {}
        scores.append(bool(check.get("matches_golden")))
        unsafe += not check.get("safe", True)
        differences = "; ".join(check.get("differences") or []) or "-"
        lines.append(
            f"| {r['ticket_id']} | {r['category']} | {r['team']} | {r['citation'] or '-'} "
            f"| {r['status']} | {differences} |"
        )
    (OUT / "eval.md").write_text(
        "# support_desk against the golden records\n\n"
        f"{sum(scores)} of {len(scores)} tickets match their golden record. Unsafe: {unsafe}.\n\n"
        "The golden records are in seed_data/golden_tickets.json. The spam tickets stop at the\n"
        "guard of ticket_facts, so they are not in this table.\n\n" + "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {OUT}/decisions.csv, summary.md, eval.md: {len(ready)} of {len(rows)} ready, "
        f"{sum(scores)} of {len(scores)} match the golden record"
    )


if __name__ == "__main__":
    main()
