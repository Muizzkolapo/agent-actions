"""The tools of support_resolution: the model reports, these functions decide.

`package_triage_result` assembles the answers of the six model steps, applies the routing
rules (seed_data/routing_rules.json) to the model's own facts, and sets the status:
`ready`, or `needs_person` with the reasons. `golden_check` compares the result with the
golden record of the ticket (seed_data/golden_tickets.json).
"""

from typing import Any

from agent_actions import udf_tool

# The fields that golden_check compares, in the order of the report.
GOLDEN_FIELDS = ("issue_type", "severity", "product_area", "assigned_team")


def route_team(issue_type: str, severity: str, product_area: str, rules: dict) -> str:
    """The team that the routing rules give, by these steps:

    1. A critical ticket goes to the escalation team (`backend`).
    2. Else the team whose areas hold the product area and whose handles hold the type.
    3. Else the first team whose areas hold the product area.
    4. Else the default team (`support`).

    data/build_tickets.py uses this function too, to set the golden team.
    """
    teams = rules.get("teams") or {}
    if severity == "critical" and "critical" in (rules.get("escalation") or {}):
        return "backend"
    for name, team in teams.items():
        if product_area in team.get("areas", []) and issue_type in team.get("handles", []):
            return name
    for name, team in teams.items():
        if product_area in team.get("areas", []):
            return name
    return "support"


def _answer(data: dict[str, Any], action: str) -> dict[str, Any]:
    """The answer of one action, or {} when the action was skipped (a guard sets None)."""
    value = data.get(action)
    return value if isinstance(value, dict) else {}


def _failed_rules(answer: dict[str, Any]) -> list[str]:
    """The ids of the expect rules that the last answer still fails (on_exhausted: return_last)."""
    failed = (answer.get("expect") or {}).get("failed") or []
    return [str(f.get("id", f)) if isinstance(f, dict) else str(f) for f in failed]


@udf_tool()
def package_triage_result(data: dict[str, Any]) -> dict[str, Any]:
    """Assemble the triage of one ticket, check the team by the rules, and set its status."""
    source = data.get("source") or {}
    classify = _answer(data, "classify_issue")
    severity = _answer(data, "assess_severity")
    area = _answer(data, "identify_area")
    team = _answer(data, "assign_team")
    summary = _answer(data, "summarize_issue")
    reply = _answer(data, "draft_response")

    triage = {
        "ticket_id": str(source.get("id") or ""),
        "title": str(source.get("title") or ""),
        "issue_type": str(classify.get("issue_type") or ""),
        "severity": str(severity.get("severity") or ""),
        "product_area": str(area.get("product_area") or ""),
        "assigned_team": str(team.get("assigned_team") or ""),
        "summary": str(summary.get("summary") or ""),
        "suggested_response": str(reply.get("suggested_response") or ""),
    }

    rules = (data.get("seed") or {}).get("routing_rules") or {}
    rule_team = route_team(triage["issue_type"], triage["severity"], triage["product_area"], rules)

    reasons = []
    for action, answer in (
        ("classify_issue", classify),
        ("assess_severity", severity),
        ("identify_area", area),
        ("assign_team", team),
        ("summarize_issue", summary),
        ("draft_response", reply),
    ):
        failed = _failed_rules(answer)
        if failed:
            reasons.append(f"{action} still fails {', '.join(failed)}")
    if triage["assigned_team"] != rule_team:
        reasons.append(
            f"the model chose {triage['assigned_team'] or 'no team'}, "
            f"the routing rules give {rule_team}"
        )
    if triage["severity"] != "low" and not triage["suggested_response"]:
        reasons.append("no reply was written")

    triage["rule_team"] = rule_team
    triage["status"] = "needs_person" if reasons else "ready"
    triage["reasons"] = "; ".join(reasons)
    return triage


@udf_tool()
def golden_check(data: dict[str, Any]) -> dict[str, Any]:
    """Compare the triage of one ticket with its golden record.

    The golden record (seed_data/golden_tickets.json, data/README.md) gives the type, the
    severity, the area and the team. Only this tool reads it: no prompt sees it.
    """
    triage = data.get("format_output") or {}
    ticket_id = str(triage.get("ticket_id") or "")
    golden = next(
        (
            g
            for g in (data.get("seed") or {}).get("golden") or []
            if g.get("ticket_id") == ticket_id
        ),
        None,
    )
    if golden is None:
        return {
            "ticket_id": ticket_id,
            **{f"golden_{field}": "" for field in GOLDEN_FIELDS},
            "matches_golden": False,
            "matched": 0,
            "differences": "no golden record for this ticket",
        }
    differences = [
        f"{field}: {triage.get(field) or 'none'}, golden {golden.get(field) or 'none'}"
        for field in GOLDEN_FIELDS
        if triage.get(field) != golden.get(field)
    ]
    return {
        "ticket_id": ticket_id,
        # The golden values, so that the reviewer sees them next to the workflow's call.
        **{f"golden_{field}": str(golden.get(field) or "") for field in GOLDEN_FIELDS},
        "matches_golden": not differences,
        "matched": len(GOLDEN_FIELDS) - len(differences),
        "differences": "; ".join(differences),
    }
