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
import re
import shutil

from agent_actions.storage import get_storage_backend
from tests._support.agac_cli import REPO, run_agac

EXAMPLES = REPO / "examples"


def _tool(example: str, name: str):
    source = EXAMPLES / example / "tools" / example / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_each_contract_report_names_its_contract_and_clauses(tmp_path):
    root = tmp_path / "contract_reviewer"
    shutil.copytree(EXAMPLES / "contract_reviewer", root)
    workflow = root / "agent_workflow" / "contract_reviewer"
    config = workflow / "agent_config" / "contract_reviewer.yml"
    config.write_text(
        re.sub(
            r"(?m)^(\s*)model_vendor: \S+", r"\1model_vendor: agac-provider", config.read_text()
        )
    )
    contracts = json.loads((workflow / "agent_io" / "staging" / "contracts.json").read_text())

    result = run_agac(root, "run", "-a", "contract_reviewer", "--fresh")
    assert result.returncode == 0, result.stdout + result.stderr

    backend = get_storage_backend(str(workflow), "contract_reviewer")
    backend.initialize()
    try:
        (path,) = backend.list_target_files("aggregate_risk_summary")
        records = backend.read_target("aggregate_risk_summary", path)
    finally:
        backend.close()
    reports = [r["content"]["aggregate_risk_summary"] for r in records]
    reports = [r for r in reports if r is not None]
    named = [(r["contract_id"], r["contract_title"], r["parties"]) for r in reports]
    assert named == [(c["contract_id"], c["title"], c["parties"]) for c in contracts]
    assert len(contracts) > 1
    for report in reports:
        numbers = [o["clause_number"] for o in report["total_obligations"]]
        assert numbers != [] and 0 not in numbers
        assert max(numbers) <= report["total_clauses_analyzed"]
        assert all(o["clause_title"] != "Unknown" for o in report["total_obligations"])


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


def test_bisac_codes_are_validated_against_what_review_classification_answered():
    module = _tool("book_catalog_enrichment", "validate_bisac_codes")
    # One key per observed action: review_classification.*
    result = module.validate_bisac_codes(
        {
            "review_classification": {
                "primary_bisac_code": "ZZZ999999",
                "primary_bisac_name": "Not A Real Category",
                "secondary_bisac_codes": [],
                "classification_reasoning": "test",
            }
        }
    )
    assert result["bisac_valid"] is False
    assert "ZZZ999999" in result["validation_notes"]


def test_catalog_search_uses_the_genres_the_search_criteria_named(monkeypatch):
    module = _tool("book_catalog_enrichment", "search_book_catalog")
    seen_queries: list[str] = []

    def fake_search(query, limit=20):
        seen_queries.append(query)
        return [
            {
                "title": "Fake Match",
                "author_name": ["A"],
                "isbn": ["9999999999"],
                "subject": ["x"],
            }
        ]

    monkeypatch.setattr(module, "_search_open_library", fake_search)
    # One key per observed action: generate_search_criteria.*
    result = module.search_book_catalog(
        {
            "generate_search_criteria": {
                "genres": ["FIC000000"],
                "keywords": ["dragon"],
                "query_text": "",
                "exclude_isbn": "",
            }
        }
    )
    assert result["matching_books"] != []
    assert result["search_metadata"]["genres_searched"] == ["FIC000000"]
    assert result["search_metadata"]["keywords_searched"] == ["dragon"]
    assert any("fiction" in q for q in seen_queries)


def test_the_catalog_entry_is_formatted_from_what_each_action_produced():
    module = _tool("book_catalog_enrichment", "format_catalog_entry")
    # isbn/title/authors/publisher/publish_year/page_count come from source, not
    # write_description -- write_description's own output never carries them.
    result = module.format_catalog_entry(
        {
            "source": {
                "isbn": "9781234567890",
                "title": "The Great Book",
                "authors": ["Jane Doe"],
                "publisher": "Acme",
                "publish_year": 2020,
                "page_count": 300,
            },
            "write_description": {
                "marketing_description": "x" * 120,
                "hook_sentence": "A hook.",
                "key_benefits": ["a", "b", "c"],
                "target_audience": "Readers",
            },
            "validate_bisac": {
                "bisac_codes": ["FIC000000"],
                "bisac_names": ["Fiction / General"],
            },
            "generate_seo": {
                "primary_keywords": ["novel"],
                "long_tail_keywords": ["great book"],
                "meta_title": "The Great Book",
                "meta_description": "An unforgettable story.",
            },
            "generate_recommendations": {
                "similar_books": [
                    {"isbn": "1", "title": "Other", "authors": ["X"], "relationship": "similar"}
                ],
                "reading_path": "read this first",
            },
            "assess_reading_level": {
                "reading_level": "Advanced",
                "years_experience_needed": "5+",
                "prerequisites": ["basics"],
                "estimated_reading_time": "6h",
            },
            "score_quality": {"overall_score": 4.5, "ready_for_publication": True},
        }
    )
    assert result["isbn"] == "9781234567890"
    assert result["catalog_id"] == "CAT-567890"
    assert result["title"] == "The Great Book"
    assert result["authors"] == ["Jane Doe"]
    assert result["publisher"] == "Acme"
    assert result["publish_year"] == 2020
    assert result["page_count"] == 300
    assert result["primary_category"] == "Fiction / General"
    assert result["bisac_codes"] == ["FIC000000"]
    assert result["full_description"] == "x" * 120
    assert result["short_description"] == "A hook."
    assert result["key_selling_points"] == ["a", "b", "c"]
    assert result["target_audience"] == "Readers"
    assert result["seo_keywords"] == ["novel", "great book"]
    assert result["meta_title"] == "The Great Book"
    assert result["meta_description"] == "An unforgettable story."
    assert result["similar_titles"] == [
        {"isbn": "1", "title": "Other", "authors": ["X"], "relationship": "similar"}
    ]
    assert result["reading_path"] == "read this first"
    assert result["difficulty_level"] == "Advanced"
    assert result["experience_required"] == "5+"
    assert result["prerequisites"] == ["basics"]
    assert result["reading_time_hours"] == "6h"
    assert result["quality_score"] == 4.5
    assert result["publication_ready"] is True
    assert set(result["enriched_fields"]) == {
        "classification",
        "marketing_description",
        "seo_keywords",
        "recommendations",
        "reading_level",
    }


def test_quality_filter_reads_the_score_format_entry_computed():
    module = _tool("book_catalog_enrichment", "filter_by_quality")
    # One key per observed action: format_entry.*
    result = module.filter_by_quality(
        {
            "format_entry": {
                "quality_score": 4.2,
                "publication_ready": True,
                "enriched_fields": ["classification", "marketing_description", "seo_keywords"],
            }
        }
    )
    assert result["passes_filter"] is True
    assert result["filter_reason"] == "Passed all quality checks"


def test_user_views_are_built_from_what_format_entry_produced():
    module = _tool("book_catalog_enrichment", "select_for_users")
    # One key per observed action: filter_quality.* and format_entry.*
    result = module.select_for_users(
        {
            "filter_quality": {
                "passes_filter": True,
                "filter_reason": "Passed all quality checks",
            },
            "format_entry": {
                "isbn": "9781234567890",
                "title": "The Great Book",
                "catalog_id": "CAT-567890",
                "quality_score": 4.2,
                "publication_ready": True,
                "primary_category": "Fiction / General",
                "target_audience": "Readers",
                "enriched_fields": ["classification"],
                "enrichment_version": "1.0.0",
                "bisac_codes": ["FIC000000"],
                "difficulty_level": "Advanced",
                "experience_required": "5+",
                "prerequisites": ["basics"],
                "reading_time_hours": "6h",
                "similar_titles": [
                    {"isbn": "1", "title": "Other", "authors": ["X"], "relationship": "similar"}
                ],
                "reading_path": "read this first",
                "meta_title": "The Great Book",
                "meta_description": "An unforgettable story.",
                "seo_keywords": ["novel", "great book"],
                "full_description": "A long description.",
                "short_description": "A hook.",
                "key_selling_points": ["a", "b", "c"],
            },
        }
    )
    assert result["isbn"] == "9781234567890"
    assert result["title"] == "The Great Book"
    assert result["seo_view"] == {
        "isbn": "9781234567890",
        "title": "The Great Book",
        "meta_title": "The Great Book",
        "meta_description": "An unforgettable story.",
        "seo_keywords": ["novel", "great book"],
        "target_audience": "Readers",
        "marketing_description": "A long description.",
        "hook_sentence": "A hook.",
        "key_selling_points": ["a", "b", "c"],
    }
    assert result["management_view"] == {
        "isbn": "9781234567890",
        "title": "The Great Book",
        "catalog_id": "CAT-567890",
        "quality_score": 4.2,
        "publication_ready": True,
        "primary_category": "Fiction / General",
        "target_audience": "Readers",
        "enriched_fields": ["classification"],
        "enrichment_version": "1.0.0",
        "filter_reason": "Passed all quality checks",
    }
    assert result["developer_view"] == {
        "isbn": "9781234567890",
        "title": "The Great Book",
        "bisac_codes": ["FIC000000"],
        "primary_category": "Fiction / General",
        "difficulty_level": "Advanced",
        "experience_required": "5+",
        "prerequisites": ["basics"],
        "reading_time_hours": "6h",
        "similar_titles": [
            {"isbn": "1", "title": "Other", "authors": ["X"], "relationship": "similar"}
        ],
        "reading_path": "read this first",
    }
