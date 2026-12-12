"""An example's tool reads the input the run hands it, not a default (1385, 1391).

1391 is the same shape-mismatch defect 1385 fixed in contract_reviewer and
incident_triage, now in the remaining example tools. Two of them also needed an
observe fix, not just a read fix: context_scope.passthrough only re-exposes a
namespace the declaring action already has in its own input, so a field declared
there from an action never otherwise observed was unreachable under any key.
"""

from __future__ import annotations

import importlib.util
import json

from tests._support.agac_cli import REPO

EXAMPLES = REPO / "examples"


def _tool(example: str, name: str):
    source = EXAMPLES / example / "tools" / example / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _policy() -> dict:
    return json.loads(
        (EXAMPLES / "incident_triage" / "seed_data" / "oncall_policy.json").read_text()
    )


def test_an_incident_is_routed_by_the_severity_it_was_given():
    module = _tool("incident_triage", "assign_team_based_on_impact")
    # A record tool is handed one key per observed action, and its seeds under `seed`.
    assigned = module.assign_team_based_on_impact(
        {
            "aggregate_severity": {"final_severity": "SEV1", "security": "compromise"},
            "check_details": {"team": "edge-oncall"},
            "seed": {"oncall_policy": _policy()},
        }
    )
    assert assigned["assigned_teams"] == ["security-oncall", "edge-oncall"]
    assert assigned["page_now"] is True
    assert assigned["response_message"].startswith("SEV1: Page")
    ticket = module.assign_team_based_on_impact(
        {
            "aggregate_severity": {"final_severity": "SEV3", "security": "none"},
            "check_details": {"team": "data-oncall"},
            "seed": {"oncall_policy": _policy()},
        }
    )
    assert ticket["assigned_teams"] == ["data-oncall"]
    assert ticket["page_now"] is False


def test_the_severity_is_the_policy_of_the_majority_facts():
    module = _tool("incident_triage", "aggregate_severity_votes")
    down = {"outage": "down", "customer_facing": True, "security": "none"}
    degraded = {"outage": "degraded", "customer_facing": True, "security": "none"}
    voted = module.aggregate_severity_votes(
        {
            "assess_impact_1": down,
            "assess_impact_2": down,
            "assess_impact_3": degraded,
            "extract_incident_details": {"environment": "production"},
            "seed": {"oncall_policy": _policy()},
        }
    )
    assert voted["final_severity"] == "SEV1"
    assert voted["votes"] == ["SEV1", "SEV1", "SEV2"]
    assert voted["is_split_decision"] is True
    test_system = module.aggregate_severity_votes(
        {
            "assess_impact_1": down,
            "assess_impact_2": down,
            "assess_impact_3": down,
            "extract_incident_details": {"environment": "test"},
            "seed": {"oncall_policy": _policy()},
        }
    )
    assert test_system["final_severity"] == "SEV4"


def test_missing_or_unknown_votes_never_lower_the_severity_in_silence():
    module = _tool("incident_triage", "aggregate_severity_votes")
    details = {"environment": "production"}
    none_voted = module.aggregate_severity_votes(
        {"extract_incident_details": details, "seed": {"oncall_policy": _policy()}}
    )
    assert (none_voted["vote_count"], none_voted["voters_expected"]) == (0, 3)
    assert none_voted["final_severity"] == "SEV1"
    partial = {"outage": "partial", "customer_facing": True, "security": "none"}
    kept = dict(partial, expect={"failed": ["structural"]})
    unknown = module.aggregate_severity_votes(
        {
            "assess_impact_1": kept,
            "assess_impact_2": kept,
            "assess_impact_3": {"outage": "down", "customer_facing": True, "security": "none"},
            "extract_incident_details": details,
            "seed": {"oncall_policy": _policy()},
        }
    )
    assert (unknown["outage"], unknown["final_severity"]) == ("down", "SEV1")
    assert unknown["voter_problems"] == [
        "assess_impact_1 fails: structural",
        "assess_impact_2 fails: structural",
    ]


def test_a_check_of_the_details_matches_whole_words():
    module = _tool("incident_triage", "triage_checks")
    checked = module.check_details(
        {
            "source": {"ticket": "Checkout slowdown after deploy", "log": "pod OOMKilled"},
            "extract_incident_details": {
                "component": "containers",
                "ticket_quote": "down",
                "log_error": "OOMKilled",
            },
            "seed": {"oncall_policy": _policy()},
        }
    )
    assert checked["problems"] == ["the ticket quote is shorter than 2 words"]
    partial = module.check_details(
        {
            "source": {"ticket": "Checkout slowdown after deploy", "log": "pod OOMKilled"},
            "extract_incident_details": {
                "component": "containers",
                "ticket_quote": "down after",
                "log_error": "OOMKilled",
            },
            "seed": {"oncall_policy": _policy()},
        }
    )
    assert partial["problems"] == ["the ticket quote is not in the ticket"]
    golden = module.golden_check(
        {
            "format_triage_output": {"incident_id": "INC-1", "component": "dns", "teams": []},
            "seed": {"golden": [{"incident_id": "INC-1", "component": "dns"}]},
        }
    )
    assert (golden["golden_team"], golden["component_match"]) == ("", True)


def test_a_triage_is_formatted_from_what_each_action_answered():
    module = _tool("incident_triage", "format_incident_triage")
    # One key per observed action; one whose guard skipped the record is there as None.
    answered = {
        "source": {"incident_id": "INC-1"},
        "extract_incident_details": {"symptom": "Checkout fails."},
        "check_details": {"component": "web_proxy", "problems": []},
        "aggregate_severity": {
            "final_severity": "SEV2",
            "is_split_decision": False,
            "vote_count": 3,
            "voter_problems": [],
        },
        "assign_response_team": {
            "assigned_teams": ["edge-oncall"],
            "channel": "#edge-incidents",
            "page_now": True,
            "respond_within_minutes": 15,
        },
        "check_plan": {"past_incident_id": "PI-1", "steps": ["Roll back."], "problems": []},
        "generate_executive_summary": {"summary": "Checkout fails for every shopper."},
    }
    (triage,) = module.format_incident_triage(answered)
    assert triage["triage_id"] == "triage-INC-1"
    assert triage["status"] == "page_now"
    assert triage["teams"] == ["edge-oncall"]
    assert triage["first_steps"] == ["Roll back."]
    assert triage["executive_summary"] == "Checkout fails for every shopper."
    answered["check_plan"] = {"past_incident_id": "", "steps": [], "problems": ["no fit"]}
    (failed,) = module.format_incident_triage(answered)
    assert failed["status"] == "needs_person"
    assert failed["reasons"] == ["no fit"]

    # A page needs a summary: a summary call that failed arrives as None.
    unsummarized = dict(answered, check_plan={"steps": [], "problems": []})
    unsummarized["generate_executive_summary"] = None
    (no_summary,) = module.format_incident_triage(unsummarized)
    assert no_summary["reasons"] == ["a paged incident has no summary"]

    answered["check_plan"] = {"past_incident_id": "PI-1", "steps": ["Roll back."], "problems": []}
    answered["aggregate_severity"] = dict(
        answered["aggregate_severity"], vote_count=4, voters_expected=5
    )
    answered["extract_incident_details"] = {
        "symptom": "Checkout fails.",
        "expect": {
            "failed": [],
            "outcomes": [{"id": "symptom_is_faithful", "passed": False, "skipped": False}],
        },
    }
    (doubted,) = module.format_incident_triage(answered)
    assert doubted["status"] == "needs_person"
    assert doubted["reasons"] == [
        "only 4 of 5 voters answered",
        "the details fail: symptom_is_faithful",
    ]
