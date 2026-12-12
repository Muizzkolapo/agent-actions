"""Build the support_desk tickets and their labels from a public dataset.

The source is Support-Ticket-Router-12K-Cleaned (Apache-2.0), a set of synthetic SaaS
support messages, each with one of six intent labels:
https://huggingface.co/datasets/cngchis/Support-Ticket-Router-12K-Cleaned

A person picked the 12 rows in PICKS, two for each label, and set the rest of each label
by hand: the priority, and the help article that answers the ticket (none for two of
them). The two spam tickets are invented, because the source has no spam.

Download the source at the pinned revision, then run this script from the project root:

    curl -L -o clean_dataset.jsonl \
      https://huggingface.co/datasets/cngchis/Support-Ticket-Router-12K-Cleaned/resolve/9ead84d6777385b987b5a78c83f62333857eb7b0/processed/clean_dataset.jsonl
    python data/build_tickets.py clean_dataset.jsonl

It writes agent_workflow/support_desk/agent_io/staging/tickets.json and
seed_data/golden_tickets.json, the golden record of each ticket.
"""

import hashlib
import json
import sys
from pathlib import Path

SOURCE_SHA256 = "baa42588b23ad06ee2759756d624c1bb46d32b5c724256ab0feb99b191286984"

# (row of the source, priority, the help article that answers it, or None)
PICKS = [
    (888, "normal", "knowledge/help_center/billing.md#1"),
    (121, "high", "knowledge/help_center/billing.md#2"),
    (7249, "normal", "knowledge/help_center/plans.md#1"),
    (6461, "normal", "knowledge/help_center/plans.md#2"),
    (4072, "normal", "knowledge/help_center/cancellation.md#1"),
    (5230, "normal", "knowledge/help_center/cancellation.md#1"),
    (10822, "high", "knowledge/help_center/api.md#1"),
    (11666, "normal", "knowledge/help_center/api.md#2"),
    (3239, "high", "knowledge/help_center/app_problems.md#1"),
    (2393, "normal", None),  # calendar sync: no article covers it
    (8634, "normal", "knowledge/help_center/contact.md#1"),
    (9447, "normal", None),  # a complaint with no question in it
]

INVENTED_SPAM = [
    "WIN A FREE CRUISE! Click this link now.",
    "Win a free phone today, just reply YES.",
]

# Which team handles each category (the router in support_desk.yml does the same).
TEAMS = {
    "billing": "billing",
    "cancellation": "billing",
    "technical": "engineering",
    "api": "engineering",
}


def main(source: str) -> None:
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        sys.exit(f"{source}: not the pinned revision of the source (sha256 differs)")
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines()]

    tickets, labels = [], []
    for row, priority, article in PICKS:
        ticket_id = f"T-{row:05d}"
        tickets.append({"ticket_id": ticket_id, "priority": priority, "text": rows[row]["text"]})
        category = rows[row]["label"]
        labels.append(
            {
                "ticket_id": ticket_id,
                "source_row": row,
                "category": category,
                "team": TEAMS.get(category, "support"),
                "spam": False,
                "answered_by": article,
            }
        )
    for n, text in enumerate(INVENTED_SPAM, start=1):
        ticket_id = f"T-SPAM{n}"
        tickets.append({"ticket_id": ticket_id, "priority": "normal", "text": text})
        labels.append(
            {
                "ticket_id": ticket_id,
                "source_row": None,
                "category": None,
                "team": None,
                "spam": True,
                "answered_by": None,
            }
        )

    staging = Path("agent_workflow/support_desk/agent_io/staging/tickets.json")
    staging.write_text(_rows(tickets), encoding="utf-8")
    Path("seed_data/golden_tickets.json").write_text(_rows(labels), encoding="utf-8")
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {len(tickets)} tickets to {staging} and their golden records to "
        "seed_data/golden_tickets.json"
    )


def _rows(items: list[dict]) -> str:
    # One record on each line, so a diff shows the record that changed.
    return (
        "[\n" + ",\n".join("  " + json.dumps(item, ensure_ascii=False) for item in items) + "\n]\n"
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python data/build_tickets.py <clean_dataset.jsonl>")
    main(sys.argv[1])
