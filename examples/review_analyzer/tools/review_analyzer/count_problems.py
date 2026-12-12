"""Count the reviews of each problem category: one row for each category, for the product team.

A file tool: agac calls it once with every review of the file. Each item holds the fields
that the action observes as flat keys: review_id, sentiment, problems, kept. Each row
belongs to no single review, so it is a FileUDFResult output with source_index None.
"""

from typing import Any

from agent_actions import FileUDFResult, udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def count_problems(data: list[dict[str, Any]]) -> FileUDFResult:
    rows: dict[str, dict[str, Any]] = {}
    for item in data:
        quote_of: dict[str, str] = {}
        for problem in item.get("kept") or []:
            quote_of.setdefault(
                str(problem.get("category") or ""), str(problem.get("quote") or "")
            )
        for category in item.get("problems") or []:
            row = rows.setdefault(
                category,
                {
                    "category": category,
                    "reviews": 0,
                    "negative_reviews": 0,
                    "review_ids": [],
                    "example_quote": quote_of.get(category, ""),
                },
            )
            row["reviews"] += 1
            row["negative_reviews"] += item.get("sentiment") == "negative"
            row["review_ids"].append(str(item.get("review_id") or ""))
    ordered = sorted(rows.values(), key=lambda r: (-r["reviews"], r["category"]))
    return FileUDFResult(outputs=[{"source_index": None, "data": row} for row in ordered])
