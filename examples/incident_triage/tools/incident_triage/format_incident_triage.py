"""Set the status of each incident from its checks. No model decides it.

page_now: a SEV1 or SEV2 whose checks all passed. ticket: a SEV3 or SEV4 whose checks all
passed. needs_person: a check failed, and the reasons say which.
"""

from typing import Any

from agent_actions import udf_tool


@udf_tool()
def format_incident_triage(data: dict[str, Any]) -> list[dict[str, Any]]:
    details = data.get("extract_incident_details") or {}
    checked = data.get("check_details") or {}
    severity = data.get("aggregate_severity") or {}
    teams = data.get("assign_response_team") or {}
    plan = data.get("check_plan") or {}
    # A guard skipped the summary of a SEV3 or SEV4 incident: it is None here.
    summary = data.get("generate_executive_summary") or {}
    source = data.get("source") or {}

    reasons = list(checked.get("problems") or []) + list(plan.get("problems") or [])
    if severity.get("is_split_decision"):
        reasons.append(
            "the voters do not agree on the severity: " + str(severity.get("vote_summary", ""))
        )
    judged = (details.get("expect") or {}).get("failed") or []
    if judged:
        reasons.append("the judge doubts the details: " + ", ".join(str(j) for j in judged))

    if reasons:
        status = "needs_person"
    elif teams.get("page_now"):
        status = "page_now"
    else:
        status = "ticket"
    incident_id = str(source.get("incident_id") or "")
    return [
        {
            "triage_id": f"triage-{incident_id}",
            "incident_id": incident_id,
            "component": str(checked.get("component") or ""),
            "severity": str(severity.get("final_severity") or ""),
            "teams": list(teams.get("assigned_teams") or []),
            "channel": str(teams.get("channel") or ""),
            "status": status,
            "reasons": reasons,
            "symptom": str(details.get("symptom") or ""),
            "executive_summary": str(summary.get("summary") or ""),
            "past_incident_id": str(plan.get("past_incident_id") or ""),
            "first_steps": list(plan.get("steps") or []),
            "respond_within_minutes": int(teams.get("respond_within_minutes") or 1440),
        }
    ]
