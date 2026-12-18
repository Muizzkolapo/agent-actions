"""Count the reviews of each problem category: one row for each category, for the product team.

A file tool: agac calls it once with every review of the file. Each item holds the fields
that the action observes as flat keys: review_id, sentiment, problems, kept. Each row
belongs to no single review, so it is a FileUDFResult output with source_index None.

A file with no confirmed problem gives no row: the workflow sets on_empty: skip, so the
action completes and keeps each review as a passthrough record. A file where no review
has a list of problems is not such a file: the input is not what this tool reads, so it
raises and the records fail.
"""

import logging
from typing import Any

from agent_actions import FileUDFResult, udf_tool
from agent_actions.config.schema import Granularity

logger = logging.getLogger(__name__)


@udf_tool(granularity=Granularity.FILE)
def count_problems(data: list[dict[str, Any]]) -> FileUDFResult:
    rows: dict[str, dict[str, Any]] = {}
    unreadable: list[str] = []
    for item in data:
        review_id = str(item.get("review_id") or "")
        problems = item.get("problems")
        # check_facts always writes a list: anything else is an answer this tool cannot read.
        if not isinstance(problems, list):
            unreadable.append(review_id or "?")
            continue
        quote_of: dict[str, str] = {}
        for problem in item.get("kept") or []:
            if isinstance(problem, dict):
                quote_of.setdefault(
                    str(problem.get("category") or ""), str(problem.get("quote") or "")
                )
        for category in problems:
            if not isinstance(category, str) or not category:
                continue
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
            row["review_ids"].append(review_id)
    if data and len(unreadable) == len(data):
        raise ValueError(
            f"count_problems: none of the {len(data)} review(s) has a list of problems, "
            "so the input is not what this tool reads (check the fields that the action "
            "observes)"
        )
    if unreadable:
        logger.warning(
            "count_problems: %d of %d review(s) have no list of problems and are not counted: %s",
            len(unreadable),
            len(data),
            ", ".join(unreadable),
        )
    ordered = sorted(rows.values(), key=lambda r: (-r["reviews"], r["category"]))
    return FileUDFResult(outputs=[{"source_index": None, "data": row} for row in ordered])
