"""Write one CSV row for each expense claim.

A file tool: agac calls it once with every claim of the file. Each item holds the fields
that the action observes, under their plain names.
"""

import csv
from pathlib import Path
from typing import Any

from agent_actions import is_sandbox_run, udf_tool
from agent_actions.config.schema import Granularity

COLUMNS = ["id", "employee", "category", "amount", "decision", "rule", "reason", "answer"]


@udf_tool(granularity=Granularity.FILE)
def write_claims_table(data: list[dict[str, Any]], output_dir: str) -> list[dict[str, Any]]:
    # A sandbox run writes its own file, so mock answers never replace a real table.
    folder = Path(output_dir) / "sandbox" if is_sandbox_run() else Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "claims.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted(data, key=lambda item: item["id"]))
    return data
