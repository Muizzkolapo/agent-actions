"""The vote of the three impact voters, and the severity that the policy gives the result.

The voters (assess_impact_1, _2 and _3) report facts: the outage, whether customers see
it, and the security risk. This tool takes the majority of each fact, adds the environment
that extract_incident_details reported, and the first rule of seed_data/oncall_policy.json
that matches gives the severity. No model sets it.
"""

from collections import Counter
from typing import Any

from agent_actions import udf_tool

VOTERS = ("assess_impact_1", "assess_impact_2", "assess_impact_3")


def severity_of(facts: dict[str, Any], policy: dict[str, Any]) -> str:
    """The first rule whose conditions all match the facts gives the severity."""
    for rule in policy.get("severity_rules") or []:
        if all(facts.get(key) == value for key, value in rule["when"].items()):
            return str(rule["severity"])
    return str(policy.get("default_severity", "SEV4"))


def _majority(values: list[Any], fallback: Any) -> Any:
    if not values:
        return fallback
    value, count = Counter(values).most_common(1)[0]
    return value if count * 2 > len(values) else fallback


@udf_tool()
def aggregate_severity_votes(data: dict[str, Any]) -> dict[str, Any]:
    """Take the majority of each fact, then the severity from the policy."""
    policy = (data.get("seed") or {}).get("oncall_policy") or {}
    votes = [data.get(name) or {} for name in VOTERS]
    votes = [v for v in votes if v]
    # With no majority, the worse value wins: a person can lower a severity later.
    facts = {
        "outage": _majority([v.get("outage") for v in votes], "down"),
        "customer_facing": _majority([bool(v.get("customer_facing")) for v in votes], True),
        "security": _majority([v.get("security") for v in votes], "weakness"),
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
        "vote_summary": "; ".join(
            f"{sev}: {v.get('outage')}, customer-facing {bool(v.get('customer_facing'))}, "
            f"security {v.get('security')}"
            for sev, v in zip(each, votes, strict=True)
        ),
    }
