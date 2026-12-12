"""Checks of the model's output: plain Python, no network, no model.

Each check reads what the model wrote and the text it says it copied, and names each
problem. format_incident_triage sends an incident with a problem to a person.
"""

import re
from typing import Any

from agent_actions import udf_tool


def _flat(text: str) -> str:
    # One form for a text match: lower case, one kind of quote mark, single spaces.
    text = text.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip()


# A one-word ticket quote ("down") or a step of one or two words ("Restart") shows
# nothing. A ticket is short ("'too_many_queues' error"), and a log error can be one token
# ("OOMKilled").
QUOTE_MIN_WORDS = 2
STEP_MIN_WORDS = 3


def _contains(text: str, phrase: str, min_words: int) -> bool:
    # Whole words only: "down" is not in "slowdown".
    return len(phrase.split()) >= max(min_words, 1) and (
        re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None
    )


@udf_tool()
def check_details(data: dict[str, Any]) -> dict[str, Any]:
    """The quote must be in the ticket and the error in the log. The policy picks the team."""
    source = data.get("source") or {}
    details = data.get("extract_incident_details") or {}
    policy = (data.get("seed") or {}).get("oncall_policy") or {}
    components = policy.get("components") or {}

    problems = []
    quote = _flat(str(details.get("ticket_quote") or ""))
    if len(quote.split()) < QUOTE_MIN_WORDS:
        problems.append(f"the ticket quote is shorter than {QUOTE_MIN_WORDS} words")
    elif not _contains(_flat(str(source.get("ticket") or "")), quote, QUOTE_MIN_WORDS):
        problems.append("the ticket quote is not in the ticket")
    error = _flat(str(details.get("log_error") or ""))
    if error and not _contains(_flat(str(source.get("log") or "")), error, min_words=1):
        problems.append("the log error is not in the log")
    component = str(details.get("component") or "")
    if component not in components:
        problems.append(f"unknown component: {component or 'none'}")
    team = (components.get(component) or {}).get("team", "platform-oncall")
    return {"component": component, "team": str(team), "problems": problems}


@udf_tool()
def check_plan(data: dict[str, Any]) -> dict[str, Any]:
    """Keep the plan only when its past incident was found and each step is copied from it."""
    plan = data.get("generate_response_plan") or {}
    matches = (data.get("generate_response_plan__past") or {}).get("matches") or []
    found = {str(m.get("id")): _flat(str(m.get("text") or "")) for m in matches}
    past_id = str(plan.get("past_incident_id") or "")
    steps = [str(s).strip() for s in plan.get("steps") or [] if str(s).strip()]

    problems = []
    if not plan.get("fits"):
        problems.append("no past incident fits this incident")
    elif past_id not in found:
        problems.append(
            f"the plan cites {past_id or 'no past incident'}, which the search did not find"
        )
    elif not steps:
        problems.append("the plan has no step")
    else:
        problems += [
            f"not in {past_id}: {s}"
            for s in steps
            if not _contains(found[past_id], _flat(s), STEP_MIN_WORDS)
        ]
    ok = not problems
    return {
        "past_incident_id": past_id if ok else "",
        "steps": steps if ok else [],
        "problems": problems,
    }


@udf_tool()
def golden_check(data: dict[str, Any]) -> dict[str, Any]:
    """Compare what the workflow made for an incident with its golden record.

    The golden record (seed_data/golden_incidents.json, set by hand: data/README.md) gives
    the component, the severity and the first team. Only this tool reads it: no prompt sees it.
    """
    triage = data.get("format_triage_output") or {}
    incident_id = str(triage.get("incident_id") or "")
    golden = next(
        (
            g
            for g in (data.get("seed") or {}).get("golden") or []
            if g.get("incident_id") == incident_id
        ),
        None,
    )
    if golden is None:
        return {
            "incident_id": incident_id,
            "golden_component": "",
            "golden_severity": "",
            "golden_team": "",
            "component_match": False,
            "severity_match": False,
            "team_match": False,
            "matches_golden": False,
            "differences": ["no golden record for this incident"],
        }
    teams = list(triage.get("teams") or [])
    got = {
        "component": triage.get("component", ""),
        "severity": triage.get("severity", ""),
        "team": teams[0] if teams else "",
    }
    golden = {key: str(golden.get(key) or "") for key in got}
    differences = [
        f"{key}: {got[key] or 'none'}, golden {golden[key] or 'none'}"
        for key in got
        if got[key] != golden[key]
    ]
    return {
        "incident_id": incident_id,
        # The golden values, so that the reviewer sees them next to the workflow's answer.
        "golden_component": str(golden["component"]),
        "golden_severity": str(golden["severity"]),
        "golden_team": str(golden["team"]),
        "component_match": got["component"] == golden["component"],
        "severity_match": got["severity"] == golden["severity"],
        "team_match": got["team"] == golden["team"],
        "matches_golden": not differences,
        "differences": differences,
    }
