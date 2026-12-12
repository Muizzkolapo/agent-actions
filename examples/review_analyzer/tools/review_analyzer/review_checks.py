"""Checks of the model's output: plain Python, no network, no model.

check_facts keeps each problem that the model found only when its quote is in the review.
golden_check compares the result of each review with its golden record.
"""

import re
from typing import Any

from agent_actions import udf_tool


def _flat(text: str) -> str:
    # One form for a text match: lower case, one kind of quote mark, single spaces.
    text = text.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip()


# The prompt asks for a quote of 3 to 25 words: a shorter one ("damaged") shows nothing.
MIN_QUOTE_WORDS = 3


def _contains(text: str, phrase: str) -> bool:
    # Whole words only: a quote does not start or end inside a word of the review.
    return bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None


@udf_tool()
def check_facts(data: dict[str, Any]) -> dict[str, Any]:
    """Keep a problem when its category is in the policy and its quote is in the review.

    The policy says which reviews get a reply: a negative review with a problem.
    """
    source = data.get("source") or {}
    facts = data.get("extract_review_facts") or {}
    policy = (data.get("seed") or {}).get("review_policy") or {}
    categories = list(policy.get("problem_categories") or {})
    review = _flat(f"{source.get('title') or ''} {source.get('text') or ''}")

    found, kept, dropped = [], [], []
    for item in facts.get("problems") or []:
        category = str((item or {}).get("category") or "")
        quote = str((item or {}).get("quote") or "").strip()
        if category not in categories:
            dropped.append(f"unknown category: {category or 'none'}")
        elif len(quote.split()) < MIN_QUOTE_WORDS:
            dropped.append(f"the quote of {category} is shorter than 3 words: {quote}")
        elif not _contains(review, _flat(quote)):
            dropped.append(f"the quote of {category} is not in the review: {quote}")
        else:
            if category not in found:
                found.append(category)
            kept.append({"category": category, "quote": quote})
    sentiment = str(facts.get("sentiment") or "")
    return {
        "sentiment": sentiment,
        "problems": [c for c in categories if c in found],  # in the order of the policy
        "kept": kept,
        "dropped": dropped,
        "needs_reply": sentiment == "negative" and bool(found),
    }


@udf_tool()
def golden_check(data: dict[str, Any]) -> dict[str, Any]:
    """Compare what the workflow made for a review with its golden record.

    The golden record (seed_data/golden_reviews.json, set by hand: data/README.md) gives
    the sentiment, the problem categories and if the review needs a reply. Only this tool
    reads it: no prompt sees it.
    """
    result = data.get("format_review_output") or {}
    review_id = str(result.get("review_id") or "")
    golden = next(
        (
            g
            for g in (data.get("seed") or {}).get("golden") or []
            if g.get("review_id") == review_id
        ),
        None,
    )
    if golden is None:
        return {
            "review_id": review_id,
            "golden_sentiment": "",
            "golden_problems": [],
            "golden_needs_reply": False,
            "sentiment_match": False,
            "problems_match": False,
            "reply_match": False,
            "matches_golden": False,
            "differences": ["no golden record for this review"],
        }
    sentiment = str(result.get("sentiment") or "")
    problems = set(result.get("problems") or [])
    replied = bool(result.get("reply"))
    golden = {
        "sentiment": str(golden.get("sentiment") or ""),
        "problems": list(golden.get("problems") or []),
        "needs_reply": bool(golden.get("needs_reply")),
    }
    differences = []
    if sentiment != golden["sentiment"]:
        differences.append(f"sentiment: {sentiment or 'none'}, golden {golden['sentiment']}")
    if problems != set(golden["problems"]):
        missed = sorted(set(golden["problems"]) - problems)
        extra = sorted(problems - set(golden["problems"]))
        differences.append(
            "problems: "
            + "; ".join(
                part
                for part in (
                    f"missed {', '.join(missed)}" if missed else "",
                    f"extra {', '.join(extra)}" if extra else "",
                )
                if part
            )
        )
    if replied != golden["needs_reply"]:
        differences.append(
            "reply: drafted, golden none" if replied else "reply: none, golden a reply"
        )
    return {
        "review_id": review_id,
        # The golden values, so that the reviewer sees them next to the workflow's answer.
        "golden_sentiment": str(golden["sentiment"]),
        "golden_problems": list(golden["problems"]),
        "golden_needs_reply": bool(golden["needs_reply"]),
        "sentiment_match": sentiment == golden["sentiment"],
        "problems_match": problems == set(golden["problems"]),
        "reply_match": replied == golden["needs_reply"],
        "matches_golden": not differences,
        "differences": differences,
    }
