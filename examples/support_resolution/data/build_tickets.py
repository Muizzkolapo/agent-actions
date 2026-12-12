"""Build the support_resolution tickets and their golden records from a public dataset.

The source is IT-helpdesk-synthetic-tickets (MIT), 500 help-desk tickets that a model
wrote, each with a priority and a category:
https://huggingface.co/datasets/Console-AI/IT-helpdesk-synthetic-tickets

A person picked the 12 rows in PICKS, three for each priority, and set the issue type and
the product area of each by hand. The severity of the golden record is the priority of
the source. The team is what the routing rules give for the golden type, severity and
area (route_team in tools/support_resolution/package_triage_result.py).

Download the source at the pinned revision, then run this script from the example folder:

    curl -L -o tickets.csv \
      https://huggingface.co/datasets/Console-AI/IT-helpdesk-synthetic-tickets/resolve/165693849d955c6da4c00bc8be8e541afec0514e/tickets.csv
    python data/build_tickets.py tickets.csv

It writes agent_workflow/support_resolution/agent_io/staging/tickets.json and
agent_workflow/support_resolution/seed_data/golden_tickets.json. The requester email of
the source is left out.
"""

import csv
import hashlib
import io
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "tools"))

from support_resolution.package_triage_result import route_team  # noqa: E402

SOURCE_SHA256 = "27ffa4446d557278a8e1922b8f639fb9d104c13676c18927793e52e3f45c0151"

# The source priority becomes the golden severity.
SEVERITY = {"Urgent": "critical", "High": "high", "Medium": "medium", "Low": "low"}

# (row of the source, issue type, product area), set by a person from the ticket text.
PICKS = [
    (281, "bug", "infrastructure"),  # survey responses fail to save
    (249, "account_issue", "authentication"),  # hardware MFA token broken
    (57, "bug", "infrastructure"),  # access denied on the shared drive, urgent
    (356, "bug", "api"),  # API endpoints fail to authenticate
    (442, "bug", "reports"),  # charts fail to render
    (437, "performance", "infrastructure"),  # slow internet on one workstation
    (450, "bug", "ui"),  # email signatures do not display
    (36, "bug", "ui"),  # virtual backgrounds do not load
    (306, "question", "documentation"),  # how to set up MFA
    (16, "question", "documentation"),  # how to set up a calendar
    (132, "question", "documentation"),  # how to post on the intranet
    (65, "bug", "infrastructure"),  # access denied on the shared drive, not urgent
]


def main(source: str) -> None:
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        sys.exit(f"{source}: not the pinned revision of the source (sha256 differs)")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    seed = HERE / "agent_workflow" / "support_resolution" / "seed_data"
    rules = json.loads((seed / "routing_rules.json").read_text(encoding="utf-8"))

    tickets, golden = [], []
    for row, issue_type, product_area in PICKS:
        source_row = rows[row]
        ticket_id = f"T-{row:03d}"
        severity = SEVERITY[source_row["priority"]]
        tickets.append(
            {
                "id": ticket_id,
                "title": source_row["subject"],
                "body": source_row["description"],
                "labels": [source_row["category"].lower()],
            }
        )
        golden.append(
            {
                "ticket_id": ticket_id,
                "source_row": row,
                "issue_type": issue_type,
                "severity": severity,
                "product_area": product_area,
                "assigned_team": route_team(issue_type, severity, product_area, rules),
            }
        )

    staging = HERE / "agent_workflow" / "support_resolution" / "agent_io" / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    (staging / "tickets.json").write_text(
        json.dumps(tickets, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (seed / "golden_tickets.json").write_text(
        json.dumps(golden, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(tickets)} tickets and {len(golden)} golden records")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python data/build_tickets.py <tickets.csv>")
    main(sys.argv[1])
