"""Write the result of each CSV row to one CSV table.

A file tool: agac calls it once with every row of the file. Each item holds the observed
fields as flat keys: id, channel, category, urgency, summary, expect and reply. A row that
the guard skipped has no reply.
"""

import csv
from pathlib import Path
from typing import Any

from agent_actions import is_sandbox_run, udf_tool
from agent_actions.config.schema import Granularity

COLUMNS = ["id", "channel", "category", "urgency", "summary", "reply", "failed_checks"]


@udf_tool(granularity=Granularity.FILE)
def write_table(data: list[dict[str, Any]], output_dir: str) -> list[dict[str, Any]]:
    # A sandbox run writes its own file, so mock answers never replace a real table.
    folder = Path(output_dir) / "sandbox" if is_sandbox_run() else Path(output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "messages_classified.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for item in sorted(data, key=lambda item: str(item.get("id"))):
            row = {column: item.get(column) or "" for column in COLUMNS}
            # The rules of classify_message that the kept answer still fails, after repair.
            row["failed_checks"] = ", ".join((item.get("expect") or {}).get("failed") or [])
            writer.writerow(row)
    return data
