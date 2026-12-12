"""Set the status of each incident from its checks. No model decides it.

page_now: a SEV1 or SEV2 whose checks all passed. ticket: a SEV3 or SEV4 whose checks all
passed. needs_person: a check failed, and the reasons say which.
"""

from typing import Any

from agent_actions import udf_tool


def _failed(answer: dict[str, Any]) -> list[str]:
    """The ids of every rule that an answer still fails, a warn-level judge included."""
    # aggregate_severity_votes.py has the same helper: agac loads each tool file on its
    # own, so one cannot import the other. Change both together.
    verdict = answer.get("expect") or {}
    failed = [str(f) for f in verdict.get("failed") or []]
    # `failed` lists only error-level rules; a warn-level judge is in `outcomes`.
    for outcome in verdict.get("outcomes") or []:
        rule = str(outcome.get("id") or "")
        if not outcome.get("passed") and not outcome.get("skipped") and rule not in failed:
            failed.append(rule)
    return failed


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
    votes = int(severity.get("vote_count") or 0)
    expected = int(severity.get("voters_expected") or 3)
    if votes < expected:
        reasons.append(f"only {votes} of {expected} voters answered")
    reasons += list(severity.get("voter_problems") or [])
    for action, answer in (("the details", details), ("the summary", summary)):
        failed = _failed(answer)
        if failed:
            reasons.append(f"{action} fail: " + ", ".join(failed))
    if teams.get("page_now") and not summary.get("summary"):
        reasons.append("a paged incident has no summary")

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
