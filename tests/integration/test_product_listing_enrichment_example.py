"""The product_listing_enrichment example: the model reports facts, the tools decide.

The model writes the brand, the number of the category and the attributes of a product.
check_facts keeps each fact that the product text states. check_listing checks the
listing against the text, format_listing sets the status, and golden_check compares the
result with the label of the source. The sandbox run uses the example's own scenario
(sandbox.yml).
"""

from __future__ import annotations

import importlib.util
import json
import shutil

from tests._support.agac_cli import REPO, run_agac

EXAMPLE = REPO / "examples" / "product_listing_enrichment"
_RUN_OUTPUT = shutil.ignore_patterns(
    "store", "target", "sandbox", "logs", ".agac", "*.db", "*.csv", "eval.md"
)
SOURCE = {
    "title": "Inflatable Spa Sunspa 800 L 6 persons",
    "description": "Includes: 1 filter Air Pump Temperature max.: 40 ºC Capacity: 800 L",
    "candidate_categories": ["Home & Garden > Pool & Spa", "Home & Garden > Pool & Spa > Spas"],
}


def _checks():
    source = EXAMPLE / "tools" / "product_listing_enrichment" / "listing_checks.py"
    spec = importlib.util.spec_from_file_location("listing_checks", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_fact_stays_only_when_the_text_states_it():
    checked = _checks().check_facts(
        {
            "source": SOURCE,
            "extract_listing_facts": {
                "brand": "SUNSPA",
                "category_number": 2,
                "attributes": [
                    {"name": "capacity", "value": "800  l"},
                    {"name": "seats", "value": "8 persons"},
                ],
            },
        }
    )
    assert checked == {
        "brand": "SUNSPA",
        "category": "Home & Garden > Pool & Spa > Spas",
        "attributes": [{"name": "capacity", "value": "800  l"}],
        "problems": ["the value of seats is not in the text: 8 persons"],
    }


def test_a_brand_or_a_category_number_that_is_not_in_the_product_is_a_problem():
    checked = _checks().check_facts(
        {
            "source": SOURCE,
            "extract_listing_facts": {"brand": "Intex", "category_number": 3, "attributes": []},
        }
    )
    assert (checked["brand"], checked["category"]) == ("", "")
    assert checked["problems"] == [
        "the brand is not in the text: Intex",
        "no candidate category has the number 3",
    ]


def test_a_fact_must_be_whole_words_of_the_text():
    checked = _checks().check_facts(
        {
            "source": SOURCE,
            "extract_listing_facts": {
                "brand": "Sun",  # only part of "Sunspa"
                "category_number": 1,
                "attributes": [{"name": "capacity", "value": "00 L"}],
            },
        }
    )
    assert (checked["brand"], checked["attributes"]) == ("", [])


def test_a_number_that_the_text_does_not_give_fails_the_listing():
    checks = _checks()
    listing = {
        "source": SOURCE,
        "check_facts": {"brand": "Sunspa"},
        "write_listing": {
            "title": "Sunspa Inflatable Spa, 800 L",
            "bullets": ["Seats 6 persons.", "Heats to 42 ºC."],
        },
    }
    assert checks.check_listing(listing) == {
        "problems": ["the number 42 is not in the product text: Heats to 42 ºC."]
    }
    thousands = {
        "source": {"title": "Bench", "description": "Holds 1,000 lbs. Model i5-1135G7."},
        "check_facts": {"brand": ""},
        "write_listing": {"title": "Bench", "bullets": ["Holds 1000 lbs.", "5-year warranty."]},
    }
    assert checks.check_listing(thousands) == {
        "problems": ["the number 5 is not in the product text: 5-year warranty."]
    }
    no_brand = {**listing, "write_listing": {"title": "Inflatable Spa", "bullets": []}}
    assert checks.check_listing(no_brand) == {
        "problems": ["the title does not name the brand Sunspa"]
    }


def test_the_status_is_ready_only_when_every_check_passed():
    checks = _checks()
    record = {
        "source": {"product_id": "P-1"},
        "extract_listing_facts": {},
        "check_facts": {"brand": "Sunspa", "category": "Spas", "problems": []},
        "write_listing": {"title": "Sunspa Spa", "bullets": ["Seats 6 persons."]},
        "check_listing": {"problems": []},
    }
    (ready,) = checks.format_listing(record)
    assert (ready["status"], ready["reasons"]) == ("ready", [])
    failed = {**record, "write_listing": {**record["write_listing"], "expect": {"failed": ["x"]}}}
    (person,) = checks.format_listing(failed)
    assert (person["status"], person["reasons"]) == ("needs_person", ["the listing fail: x"])


def test_the_golden_check_names_each_difference():
    golden = [
        {
            "product_id": "P-1",
            "brand": "Delta Faucet",
            "category": "Faucet Repair Kits",
            "brand_aliases": ["Delta"],
        }
    ]
    check = _checks().golden_check
    same = check(
        {
            "format_listing": {
                "product_id": "P-1",
                "brand": "Delta",
                "category": "Faucet Repair Kits",
            },
            "seed": {"golden": golden},
        }
    )
    assert same["matches_golden"] is True
    other = check(
        {
            "format_listing": {"product_id": "P-1", "brand": "FAUCET REPAIR KIT", "category": ""},
            "seed": {"golden": golden},
        }
    )
    assert other["differences"] == [
        "brand: FAUCET REPAIR KIT, golden Delta Faucet",
        "category: none, golden Faucet Repair Kits",
    ]
    part = check(
        {
            "format_listing": {"product_id": "P-1", "brand": "Faucet", "category": ""},
            "seed": {"golden": golden},
        }
    )
    assert part["brand_match"] is False
    no_labels = check(
        {
            "format_listing": {"product_id": "P-1", "brand": "Delta", "category": ""},
            "seed": {"golden": [{"product_id": "P-1"}]},
        }
    )
    assert (no_labels["golden_brand"], no_labels["matches_golden"]) == ("", False)


def test_each_product_gets_one_listing_in_a_sandbox_run(tmp_path):
    root = tmp_path / "product_listing_enrichment"
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    staging = root / "agent_workflow" / "product_listing_enrichment" / "agent_io" / "staging"
    products = json.loads((staging / "products.json").read_text(encoding="utf-8"))

    result = run_agac(root, "run", "-w", "product_listing_enrichment", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(
        root, "records", "-w", "product_listing_enrichment", "-A", "golden_check", "--sandbox"
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr

    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    listings = [row["content"]["format_listing"] for row in rows]
    assert sorted(x["product_id"] for x in listings) == sorted(p["product_id"] for p in products)
    assert all(row["content"]["golden_check"]["matches_golden"] for row in rows)
    assert [x["product_id"] for x in listings if x["status"] == "needs_person"] == ["P-0254"]


def test_the_review_page_shows_the_golden_values_next_to_the_result(tmp_path):
    root = tmp_path / "product_listing_enrichment"
    shutil.copytree(REPO / "examples" / "product_listing_enrichment", root, ignore=_RUN_OUTPUT)
    result = run_agac(root, "run", "-w", "product_listing_enrichment", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(
        root, "records", "-w", "product_listing_enrichment", "-A", "approve_listing", "--sandbox"
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr

    seed = root / "seed_data" / "golden_products.json"
    golden = {g["product_id"]: g for g in json.loads(seed.read_text(encoding="utf-8"))}
    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    assert rows
    for row in rows:
        check = row["content"]["golden_check"]
        g = golden[check["product_id"]]
        want = {"brand": g["brand"], "category": g["category"]}
        assert {k: check["golden_" + k] for k in want} == want
