"""Pick the teams and the channel from the component and the severity, by the policy."""

from typing import Any

from agent_actions import udf_tool


@udf_tool()
def assign_team_based_on_impact(data: dict[str, Any]) -> dict[str, Any]:
    """The component's team is first. A security compromise adds the security team first."""
    policy = (data.get("seed") or {}).get("oncall_policy") or {}
    severity = str((data.get("aggregate_severity") or {}).get("final_severity") or "SEV4")
    security = str((data.get("aggregate_severity") or {}).get("security") or "none")
    team = str((data.get("check_details") or {}).get("team") or "platform-oncall")

    teams = [team]
    if security == "compromise":
        teams.insert(0, str(policy.get("security_team", "security-oncall")))
    page = severity in (policy.get("page_severities") or ["SEV1", "SEV2"])
    minutes = int((policy.get("respond_within_minutes") or {}).get(severity, 1440))
    channel = str(((policy.get("teams") or {}).get(teams[0]) or {}).get("channel", ""))
    action = "Page" if page else "Open a ticket for"
    return {
        "assigned_teams": teams,
        "channel": channel,
        "page_now": page,
        "respond_within_minutes": minutes,
        "response_message": (
            f"{severity}: {action} {', '.join(teams)}. Respond within {minutes} minutes."
        ),
    }
