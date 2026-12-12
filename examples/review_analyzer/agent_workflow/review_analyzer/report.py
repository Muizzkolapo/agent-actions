"""Write the review table of review_analyzer, and score it against the golden records.

Run it from the project root after a run:

    python agent_workflow/review_analyzer/report.py              # a real run
    python agent_workflow/review_analyzer/report.py --sandbox    # a sandbox run

It reads the records with `agac records` and writes to output/:

    reviews.csv  one row per review: sentiment, problems, status, reasons, the draft reply,
                 the HITL verdict, and three empty columns for the person who decides
    eval.md      each review against its golden record (the golden_check action), with
                 the replies that went out wrong and the reviews that got no reply
"""

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

WORKFLOW = "review_analyzer"
OUT = Path("output")


def json_list(stdout: str) -> list:
    """The JSON list that `agac records` prints last; log lines may come before it."""
    lines = stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line in ("[", "[]")]
    return json.loads("\n".join(lines[starts[-1] :])) if starts else []


def records(action: str, sandbox: bool) -> dict[str, dict]:
    """The content of each record of one action, by review id."""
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
        review_id = (content.get("source") or {}).get("review_id") or (
            content.get("format_review_output") or {}
        ).get("review_id")
        if review_id:
            out[review_id] = content
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", action="store_true", help="read the sandbox run")
    args = parser.parse_args()

    results = records("format_review_output", args.sandbox)
    if not results:
        sandbox = " --sandbox" if args.sandbox else ""
        sys.exit(f"No result found. Run: agac run -w {WORKFLOW}{sandbox} --wait")
    approved = records("approve_reply", args.sandbox)
    checked = records("golden_check", args.sandbox)
    golden = {
        g["review_id"]: g
        for g in json.loads(Path("seed_data/golden_reviews.json").read_text(encoding="utf-8"))
    }

    OUT.mkdir(exist_ok=True)
    rows = []
    for review_id, content in sorted(results.items()):
        r = content["format_review_output"]
        rows.append(
            {
                "review_id": review_id,
                "product": r["product"],
                "sentiment": r["sentiment"],
                "problems": ", ".join(r["problems"]),
                "status": r["status"],
                "reasons": "; ".join(r["reasons"]),
                "reply": r["reply"],
                "approval": (approved.get(review_id, {}).get("approve_reply") or {}).get(
                    "hitl_status", ""
                ),
                "decision": "",
                "decided_by": "",
                "override_reason": "",
            }
        )
    with open(OUT / "reviews.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    lines = [
        "| Review | Sentiment | Problems | Golden problems | Status | Differences |",
        "|---|---|---|---|---|---|",
    ]
    matches, wrong_replies, no_reply = 0, [], []
    for r in rows:
        check = (checked.get(r["review_id"]) or {}).get("golden_check") or {}
        gold = golden.get(r["review_id"], {})
        matches += bool(check.get("matches_golden"))
        if r["status"] == "reply_ready" and not check.get("matches_golden"):
            wrong_replies.append(r["review_id"])
        if gold.get("needs_reply") and r["status"] == "no_reply":
            no_reply.append(r["review_id"])
        differences = "; ".join(check.get("differences") or []) or "-"
        lines.append(
            f"| {r['review_id']} | {r['sentiment']} | {r['problems'] or '-'} "
            f"| {', '.join(gold.get('problems') or []) or '-'} | {r['status']} | {differences} |"
        )
    ready = sum(r["status"] == "reply_ready" for r in rows)
    people = sum(r["status"] == "needs_person" for r in rows)
    (OUT / "eval.md").write_text(
        "# review_analyzer against the golden records\n\n"
        f"1. {matches} of {len(rows)} reviews match their golden record "
        "(sentiment, problems, reply or not).\n"
        f"2. Status: {ready} reply_ready, {len(rows) - ready - people} no_reply, "
        f"{people} needs_person.\n"
        f"3. Replies ready, but a field differs: {', '.join(wrong_replies) or 'none'}.\n"
        f"4. No reply, but the golden record needs one: {', '.join(no_reply) or 'none'}.\n\n"
        "The golden records are in seed_data/golden_reviews.json. A person approves each\n"
        "reply in the HITL step before the shop posts it.\n\n" + "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {OUT}/reviews.csv and eval.md: {matches} of {len(rows)} match the golden record, "
        f"{ready} reply_ready, {people} needs_person"
    )


if __name__ == "__main__":
    main()
