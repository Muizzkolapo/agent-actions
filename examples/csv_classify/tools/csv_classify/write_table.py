"""Write the result of each CSV row to one CSV table.

A file tool: agac calls it once with every row of the file. The action observes three
namespaces by wildcard, so each item holds its fields under `namespace.field` keys:
`source.<column>` for each column of the CSV file, `classify_message.*` (the labels and
the `expect` verdict) and `draft_reply.*`. A row that the guard skipped has no
`draft_reply` keys.
"""

import csv
from pathlib import Path
from typing import Any

from agent_actions import is_sandbox_run, udf_tool
from agent_actions.config.schema import Granularity

SOURCE = "source."
ANSWERS = {
    "classify_message.category": "category",
    "classify_message.urgency": "urgency",
    "classify_message.summary": "summary",
    "draft_reply.reply": "reply",
}


@udf_tool(granularity=Granularity.FILE)
def write_table(data: list[dict[str, Any]], output_dir: str) -> list[dict[str, Any]]:
    # The table keeps every column of the CSV file, so a file with other columns needs
    # no change here.
    source_columns = list(dict.fromkeys(k for item in data for k in item if k.startswith(SOURCE)))
    columns = [k.removeprefix(SOURCE) for k in source_columns]
    columns += list(ANSWERS.values()) + ["failed_checks"]
    # A sandbox run writes its own file, so mock answers never replace a real table.
    folder = Path(output_dir) / "sandbox" if is_sandbox_run() else Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "messages_classified.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for item in sorted(data, key=lambda item: [str(item.get(k)) for k in source_columns]):
            row = {k.removeprefix(SOURCE): item.get(k) for k in source_columns}
            row.update({column: item.get(key) or "" for key, column in ANSWERS.items()})
            # The rules of classify_message that the kept answer still fails, after repair.
            verdict = item.get("classify_message.expect") or {}
            row["failed_checks"] = ", ".join(verdict.get("failed") or [])
            writer.writerow(row)
    return data
