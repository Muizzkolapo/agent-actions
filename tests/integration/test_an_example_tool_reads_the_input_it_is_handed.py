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


def test_an_incident_is_routed_by_the_severity_it_was_given():
    module = _tool("incident_triage", "assign_team_based_on_impact")
    seeds = EXAMPLES / "incident_triage" / "agent_workflow" / "incident_triage" / "seed_data"
    # A record tool is handed one key per observed action, and its seeds under `seed`.
    assigned = module.assign_team_based_on_impact(
        {
            "aggregate_severity": {"final_severity": "SEV1"},
            "assess_system_impact": {"affected_services": ["database cluster"]},
            "seed": {
                "team_roster": json.loads((seeds / "team_roster.json").read_text()),
                "service_catalog": json.loads((seeds / "service_catalog.json").read_text()),
            },
        }
    )
    assert "SEV1" in assigned["response_message"]
    assert "SEV3" not in assigned["response_message"]


def test_a_triage_is_formatted_from_what_each_action_answered():
    module = _tool("incident_triage", "format_incident_triage")
    # One key per observed action; one whose guard skipped the record is there as None.
    (triage,) = module.format_incident_triage(
        {
            "extract_incident_details": {"title": "Checkout down", "affected_systems": ["api"]},
            "aggregate_severity": {"final_severity": "SEV2", "confidence_score": 0.8},
            "assess_customer_impact": {"customer_impact_level": "HIGH"},
            "assess_system_impact": {"affected_services": ["payments"]},
            "assign_response_team": {
                "assigned_teams": ["backend-oncall"],
                "requires_executive_notification": True,
            },
            "generate_response_plan": {"immediate_actions": ["roll back"]},
            "generate_executive_summary": None,
            "source": {"timestamp": "2024-05-01T10:00:00Z"},
        }
    )
    assert triage["incident"]["title"] == "Checkout down"
    assert triage["severity"] == {
        "final_severity": "SEV2",
        "confidence_score": 0.8,
        "is_split_decision": False,
        "vote_summary": "",
    }
    assert triage["impact"]["customer_impact"]["level"] == "HIGH"
    assert triage["impact"]["system_impact"]["affected_services"] == ["payments"]
    assert triage["teams"]["assigned_teams"] == ["backend-oncall"]
    assert triage["response"]["immediate_actions"] == ["roll back"]
    assert triage["metadata"]["requires_executive_notification"] is True
    assert triage["timestamp"] == "2024-05-01T10:00:00Z"
    assert triage["executive_summary"] == {}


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
