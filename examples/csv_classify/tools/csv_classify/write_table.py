"""Write the result of each CSV row to one CSV table.

A file tool: agac calls it once with every row of the file. Each item holds the fields
that the action observes, under their plain names: each column of the CSV file
(`source.*`), the labels and the `expect` verdict of `classify_message`, and the
`reply` of `draft_reply`, which is null for a row that the guard skipped.
"""

import csv
from pathlib import Path
from typing import Any

from agent_actions import is_sandbox_run, udf_tool
from agent_actions.config.schema import Granularity

ANSWERS = ["category", "urgency", "summary", "reply"]
VERDICT = "expect"


@udf_tool(granularity=Granularity.FILE)
def write_table(data: list[dict[str, Any]], output_dir: str) -> list[dict[str, Any]]:
    # The table keeps every column of the CSV file, so a file with other columns needs
    # no change here.
    not_source = {*ANSWERS, VERDICT}
    source_columns = list(dict.fromkeys(k for item in data for k in item if k not in not_source))
    columns = source_columns + ANSWERS + ["failed_checks"]
    # A sandbox run writes its own file, so mock answers never replace a real table.
    folder = Path(output_dir) / "sandbox" if is_sandbox_run() else Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "messages_classified.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for item in sorted(data, key=lambda item: [str(item.get(k)) for k in source_columns]):
            row = {k: item.get(k) for k in source_columns}
            row.update({k: item.get(k) or "" for k in ANSWERS})
            # The rules of classify_message that the kept answer still fails, after repair.
            verdict = item.get(VERDICT) or {}
            row["failed_checks"] = ", ".join(verdict.get("failed") or [])
            writer.writerow(row)
    return data
