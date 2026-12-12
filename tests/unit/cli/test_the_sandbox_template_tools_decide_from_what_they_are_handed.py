"""The tools of the sandbox starter (support_desk) decide only from what they are handed.

A failed warn-level judge, a missing rater, a number that no source gives, a quote that is
only part of a word, and a team that only shares a word with the golden one each keep a
ticket from passing as ready or as a match.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

TEMPLATE = (
    Path(__file__).resolve().parents[3] / "agent_actions" / "cli" / "project_templates" / "sandbox"
)


def _tools():
    source = TEMPLATE / "tools" / "support_desk" / "support_tools.py"
    spec = importlib.util.spec_from_file_location("support_tools", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _policy() -> dict:
    return json.loads((TEMPLATE / "seed_data" / "desk_policy.json").read_text(encoding="utf-8"))


def _decided(**changes) -> dict:
    record = {
        "read_ticket": {"ticket_id": "T-1"},
        "ticket_facts": {"category": "billing"},
        "check_facts": {"problems": []},
        "merge_scores": {"urgency": 2, "raters_agree": True, "raters": 2},
        "check_card": {"problems": []},
        "reply_round": {"passed": True, "reply": "Open Settings > Billing.", "citations": []},
        "assigned": {"team": "billing team", "sla_hours": 8},
        "seed": {"desk_policy": _policy()},
    }
    record.update(changes)
    return _tools().decide(record)


def test_a_ticket_whose_checks_all_pass_is_ready():
    assert _decided()["status"] == "ready_to_send"


def test_a_failed_warn_level_judge_sends_the_ticket_to_a_person():
    facts = {
        "category": "billing",
        "expect": {
            "failed": [],
            "outcomes": [{"id": "asks_is_faithful", "passed": False, "skipped": False}],
        },
    }
    decided = _decided(ticket_facts=facts)
    assert decided["status"] == "needs_person"
    assert decided["reasons"] == ["the facts fail: asks_is_faithful"]


def test_a_ticket_that_no_rater_scored_goes_to_a_person():
    merged = _tools().merge_scores({"seed": {"desk_policy": _policy()}})
    assert merged["raters"] == 0
    decided = _decided(merge_scores=merged)
    assert decided["reasons"] == ["only 0 of 2 raters answered"]


def test_a_number_inside_the_ticket_id_is_not_a_known_number():
    checked = _tools().check_reply(
        {
            "draft_reply": {"reply": "We fix it within 3 days for someone on our team."},
            "ticket": {"ticket_id": "T-02393", "text": "My invoice is wrong."},
            "card": {"facts": ["Each invoice is under Settings > Billing."]},
            "seed": {"desk_policy": _policy()},
        }
    )
    # "3" is part of the id T-02393, and "one" is part of "someone": neither is known.
    assert checked["reasons"] == "these numbers are in no help article: 3"


def test_a_quote_must_be_whole_words_of_the_ticket():
    checked = _tools().check_facts(
        {
            "read_ticket": {"text": "I was overcharged twice this month."},
            "ticket_facts": {"quote": "charged twice this", "category": "billing"},
            "seed": {"desk_policy": _policy()},
        }
    )
    assert checked["problems"] == ["the quote is not in the ticket"]


def test_the_golden_team_must_be_the_whole_team_name():
    golden = [{"ticket_id": "T-1", "category": "billing", "team": "support", "answered_by": None}]
    checked = _tools().golden_check(
        {
            "decide": {"ticket_id": "T-1", "category": "billing", "team": "support escalations"},
            "seed": {"golden": golden, "desk_policy": _policy()},
        }
    )
    assert checked["team_match"] is False
    same = _tools().golden_check(
        {
            "decide": {"ticket_id": "T-1", "category": "billing", "team": "support team"},
            "seed": {"golden": golden, "desk_policy": _policy()},
        }
    )
    assert same["team_match"] is True
