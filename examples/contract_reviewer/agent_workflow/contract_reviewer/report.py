"""Write the contract table of contract_reviewer, and score it against the golden records.

Run it from the project root after a run:

    python agent_workflow/contract_reviewer/report.py              # a real run
    python agent_workflow/contract_reviewer/report.py --sandbox    # a sandbox run

It reads the records with `agac records` and writes to output/:

    contracts.csv  one row per contract: status, clauses, lawyer flags, notes, the memo,
                   the HITL verdict, and three empty columns for the person who decides
    eval.md        each contract against its golden record (the CUAD labels), with the
                   clause precision and recall and the status matches
"""

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

WORKFLOW = "contract_reviewer"
OUT = Path("output")


def json_list(stdout: str) -> list:
    """The JSON list that `agac records` prints last; log lines may come before it."""
    lines = stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line in ("[", "[]")]
    return json.loads("\n".join(lines[starts[-1] :])) if starts else []


def records(action: str, sandbox: bool) -> dict[str, dict]:
    """The content of each record of one action, by contract id."""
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
        contract_id = (content.get("assemble_contract") or {}).get("contract_id")
        if contract_id:
            out[contract_id] = content
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", action="store_true", help="read the sandbox run")
    args = parser.parse_args()

    reviewed = records("approve_review", args.sandbox) or records("golden_check", args.sandbox)
    if not reviewed:
        sandbox = " --sandbox" if args.sandbox else ""
        sys.exit(f"No review found. Run: agac run -w {WORKFLOW}{sandbox} --wait")

    OUT.mkdir(exist_ok=True)
    rows, lines = (
        [],
        ["| Contract | Status | Clauses found | Missed | Extra |", "|---|---|---|---|---|"],
    )
    found = extra = missed = statuses = 0
    for contract_id, content in sorted(reviewed.items()):
        review = content["assemble_contract"]
        check = content.get("golden_check") or {}
        rows.append(
            {
                "contract_id": contract_id,
                "title": review["title"],
                "status": review["status"],
                "clauses": ", ".join(review["clauses"]),
                "lawyer_flags": " | ".join(review["lawyer_flags"]),
                "notes": " | ".join(review["notes"]),
                "dropped": " | ".join(review["dropped"]),
                "unconfirmed": " | ".join(review.get("unconfirmed") or []),
                "memo": (content.get("write_memo") or {}).get("memo", ""),
                "approval": (content.get("approve_review") or {}).get("hitl_status", ""),
                "decision": "",
                "decided_by": "",
                "override_reason": "",
            }
        )
        found += check.get("found", 0)
        extra += len(check.get("extra") or [])
        missed += len(check.get("missed") or [])
        statuses += bool(check.get("status_match"))
        lines.append(
            f"| {contract_id} | {review['status']} | {', '.join(review['clauses']) or '-'} "
            f"| {', '.join(check.get('missed') or []) or '-'} "
            f"| {', '.join(check.get('extra') or []) or '-'} |"
        )
    with open(OUT / "contracts.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    by_hand = sum(r["status"] == "check_by_hand" for r in rows)
    labelled = found + missed
    reported = found + extra
    (OUT / "eval.md").write_text(
        "# contract_reviewer against the golden records\n\n"
        f"1. Clauses: {found} of {labelled} labelled clauses found (recall), "
        f"{found} of {reported} reported clauses are labelled (precision).\n"
        f"2. Status: {statuses} of {len(rows)} contracts get the golden status, or go to a "
        f"person by hand ({by_hand} check_by_hand).\n\n"
        "The golden records are the CUAD labels of the 8 clause kinds\n"
        "(seed_data/golden_contracts.json). A person approves each review in the HITL step.\n\n"
        + "\n".join(lines)
        + "\n",
        encoding="utf-8",
    )
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {OUT}/contracts.csv and eval.md: recall {found}/{labelled}, "
        f"precision {found}/{reported}, status {statuses}/{len(rows)}"
    )


if __name__ == "__main__":
    main()
