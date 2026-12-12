"""The vote of the three impact voters, and the severity that the policy gives the result.

The voters (assess_impact_1, _2 and _3) report facts: the outage, whether customers see
it, and the security risk. This tool takes the majority of each fact, adds the environment
that extract_incident_details reported, and the first rule of seed_data/oncall_policy.json
that matches gives the severity. No model sets it.
"""

from collections import Counter
from typing import Any

from agent_actions import udf_tool

# One name for each version of assess_impact: `versions: range: [1, 3]` in the workflow.
VOTERS = ("assess_impact_1", "assess_impact_2", "assess_impact_3")


def severity_of(facts: dict[str, Any], policy: dict[str, Any]) -> str:
    """The first rule whose conditions all match the facts gives the severity."""
    for rule in policy.get("severity_rules") or []:
        if all(facts.get(key) == value for key, value in rule["when"].items()):
            return str(rule["severity"])
    return str(policy.get("default_severity", "SEV4"))


def failed_rules(answer: dict[str, Any]) -> list[str]:
    """The ids of every rule that an answer still fails, a warn-level judge included."""
    # format_incident_triage.py has the same helper: agac loads each tool file on its own,
    # so one cannot import the other. Change both together.
    verdict = answer.get("expect") or {}
    failed = [str(f) for f in verdict.get("failed") or []]
    # `failed` lists only error-level rules; a warn-level judge is in `outcomes`.
    for outcome in verdict.get("outcomes") or []:
        rule = str(outcome.get("id") or "")
        if not outcome.get("passed") and not outcome.get("skipped") and rule not in failed:
            failed.append(rule)
    return failed


def _majority(values: list[Any], fallback: Any, allowed: Any = None) -> Any:
    # A value that the policy does not list counts as no vote, so the fallback applies.
    if allowed:
        values = [v for v in values if v in allowed]
    if not values:
        return fallback
    value, count = Counter(values).most_common(1)[0]
    return value if count * 2 > len(values) else fallback


@udf_tool()
def aggregate_severity_votes(data: dict[str, Any]) -> dict[str, Any]:
    """Take the majority of each fact, then the severity from the policy."""
    policy = (data.get("seed") or {}).get("oncall_policy") or {}
    known = policy.get("facts") or {}
    votes = [data.get(name) or {} for name in VOTERS]
    # A voter that failed arrives as None.
    voter_problems = [
        f"{name} fails: {', '.join(failed_rules(v))}"
        for name, v in zip(VOTERS, votes, strict=True)
        if failed_rules(v)
    ]
    votes = [v for v in votes if v]
    # With no majority, the worse value wins: a person can lower a severity later.
    facts = {
        "outage": _majority([v.get("outage") for v in votes], "down", known.get("outage")),
        "customer_facing": _majority([bool(v.get("customer_facing")) for v in votes], True),
        "security": _majority(
            [v.get("security") for v in votes], "weakness", known.get("security")
        ),
    }
    environment = (data.get("extract_incident_details") or {}).get("environment", "production")
    each = [
        severity_of({**{k: v.get(k) for k in facts}, "environment": environment}, policy)
        for v in votes
    ]
    return {
        "final_severity": severity_of({**facts, "environment": environment}, policy),
        **facts,
        "votes": each,
        "is_split_decision": len(set(each)) > 1,
        "vote_count": len(votes),
        "voters_expected": len(VOTERS),
        "voter_problems": voter_problems,
        "vote_summary": "; ".join(
            f"{sev}: {v.get('outage')}, customer-facing {bool(v.get('customer_facing'))}, "
            f"security {v.get('security')}"
            for sev, v in zip(each, votes, strict=True)
        ),
    }
