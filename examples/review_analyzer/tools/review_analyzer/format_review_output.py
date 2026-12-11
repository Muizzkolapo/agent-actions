"""Set the status of each review from its checks. No model decides it.

reply_ready: the review needs a reply, and the draft and every check passed. no_reply: the
review needs no reply, and every check passed. needs_person: a check failed, and the
reasons say which.
"""

from typing import Any

from agent_actions import udf_tool


@udf_tool()
def format_review_output(data: dict[str, Any]) -> list[dict[str, Any]]:
    facts = data.get("extract_review_facts") or {}
    checked = data.get("check_facts") or {}
    # A guard skipped the reply of a review that needs none: it is None here.
    reply = data.get("draft_reply") or {}
    source = data.get("source") or {}

    reasons = [f"dropped: {d}" for d in checked.get("dropped") or []]
    judged = (facts.get("expect") or {}).get("failed") or []
    if judged:
        reasons.append("the judge doubts the problems: " + ", ".join(str(j) for j in judged))
    text = str(reply.get("reply") or "")
    if checked.get("needs_reply"):
        if not text:
            reasons.append("the review needs a reply, and there is no draft")
        failed = (reply.get("expect") or {}).get("failed") or []
        if failed:
            reasons.append("the reply fails: " + ", ".join(str(f) for f in failed))

    if reasons:
        status = "needs_person"
    elif checked.get("needs_reply"):
        status = "reply_ready"
    else:
        status = "no_reply"
    return [
        {
            "review_id": str(source.get("review_id") or ""),
            "product": str(facts.get("product") or ""),
            "sentiment": str(checked.get("sentiment") or ""),
            "problems": list(checked.get("problems") or []),
            "quotes": [str(k.get("quote") or "") for k in checked.get("kept") or []],
            "reply": text,
            "status": status,
            "reasons": reasons,
        }
    ]
