"""Write the listing table of product_listing_enrichment, and score it against the golden records.

Run it from the project root after a run:

    python agent_workflow/product_listing_enrichment/report.py              # a real run
    python agent_workflow/product_listing_enrichment/report.py --sandbox    # a sandbox run

It reads the records with `agac records` and writes to output/:

    listings.csv  one row per product: brand, category, title, bullets, status, reasons,
                  the HITL verdict, and three empty columns for the person who decides
    eval.md       each product against its golden record (the golden_check action)
"""

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

WORKFLOW = "product_listing_enrichment"
OUT = Path("output")


def json_list(stdout: str) -> list:
    """The JSON list that `agac records` prints last; log lines may come before it."""
    lines = stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if line in ("[", "[]")]
    return json.loads("\n".join(lines[starts[-1] :])) if starts else []


def records(action: str, sandbox: bool) -> dict[str, dict]:
    """The content of each record of one action, by product id."""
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
        product_id = (content.get("format_listing") or {}).get("product_id")
        if product_id:
            out[product_id] = content
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", action="store_true", help="read the sandbox run")
    args = parser.parse_args()

    checked = records("golden_check", args.sandbox)
    if not checked:
        sandbox = " --sandbox" if args.sandbox else ""
        sys.exit(f"No listing found. Run: agac run -w {WORKFLOW}{sandbox} --wait")
    approved = records("approve_listing", args.sandbox)

    OUT.mkdir(exist_ok=True)
    rows = []
    lines = ["| Product | Status | Brand | Category | Differences |", "|---|---|---|---|---|"]
    matches = brands = categories = 0
    for product_id, content in sorted(checked.items()):
        listing = content["format_listing"]
        check = content["golden_check"]
        rows.append(
            {
                "product_id": product_id,
                "brand": listing["brand"],
                "category": listing["category"],
                "title": listing["title"],
                "bullets": " | ".join(listing["bullets"]),
                "status": listing["status"],
                "reasons": "; ".join(listing["reasons"]),
                "approval": (approved.get(product_id, {}).get("approve_listing") or {}).get(
                    "hitl_status", ""
                ),
                "decision": "",
                "decided_by": "",
                "override_reason": "",
            }
        )
        matches += bool(check["matches_golden"])
        brands += bool(check["brand_match"])
        categories += bool(check["category_match"])
        lines.append(
            f"| {product_id} | {listing['status']} | {listing['brand'] or '-'} "
            f"| {listing['category'].split(' > ')[-1] or '-'} "
            f"| {'; '.join(check['differences']) or '-'} |"
        )
    with open(OUT / "listings.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    ready = sum(r["status"] == "ready" for r in rows)
    (OUT / "eval.md").write_text(
        "# product_listing_enrichment against the golden records\n\n"
        f"1. {matches} of {len(rows)} products match their golden record "
        f"(brand {brands}, category {categories}).\n"
        f"2. Status: {ready} ready, {len(rows) - ready} needs_person.\n\n"
        "The golden records are the labels of the source (seed_data/golden_products.json).\n"
        "A person approves each listing in the HITL step.\n\n" + "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    print(  # noqa: T201 - a command-line script reports what it wrote
        f"wrote {OUT}/listings.csv and eval.md: {matches} of {len(rows)} match the golden "
        f"record, {ready} ready"
    )


if __name__ == "__main__":
    main()
