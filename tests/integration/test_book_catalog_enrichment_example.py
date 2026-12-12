"""The book_catalog_enrichment example: the model reports facts, the tools decide.

The model picks the Library of Congress class of a book, quotes the evidence and copies
topics. check_class keeps the class only when the quote is in the description,
find_similar searches the catalog, assemble_entry keeps only the picks that are
candidates and sets the status, and golden_check compares the class with the class that a
library gave the book. The sandbox run uses the example's own scenario (sandbox.yml).
"""

from __future__ import annotations

import importlib.util
import json
import shutil

from tests._support.agac_cli import REPO, run_agac

EXAMPLE = REPO / "examples" / "book_catalog_enrichment"
_RUN_OUTPUT = shutil.ignore_patterns(
    "store", "target", "sandbox", "logs", ".agac", "*.db", "*.csv", "eval.md"
)
DESCRIPTION = "On the Brink is a gripping narrative of the Cold War, told through four lives."
LCC = {"classes": {"E": "History of the United States", "U": "Military science"}}
CATALOG = [
    {"work_id": "W1", "title": "Detente", "lcc_class": "E", "subjects": ["Cold War"]},
    {"work_id": "W2", "title": "Netwar", "lcc_class": "U", "subjects": ["Cold War", "Spies"]},
    {"work_id": "W3", "title": "Gardens", "lcc_class": "S", "subjects": ["Gardening"]},
]


def _checks():
    source = EXAMPLE / "tools" / "book_catalog_enrichment" / "catalog_checks.py"
    spec = importlib.util.spec_from_file_location("catalog_checks", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_class_needs_its_quote_in_the_description():
    check = _checks().check_class
    found = check(
        {
            "source": {"description": DESCRIPTION},
            "classify_book": {
                "lcc_class": "E",
                "evidence": "a gripping narrative of the COLD WAR.",
                "topics": ["Cold War", "the Korean War"],
            },
            "seed": {"lcc": LCC},
        }
    )
    assert found == {
        "lcc_class": "E",
        "class_name": "History of the United States",
        "evidence_found": True,
        "topics": ["Cold War"],
        "dropped_topics": ["the Korean War"],
    }
    copied_name = check(
        {
            "source": {"description": DESCRIPTION},
            "classify_book": {"lcc_class": "E", "evidence": "History of the United States"},
            "seed": {"lcc": LCC},
        }
    )
    assert copied_name["evidence_found"] is False
    part_of_a_word = check(
        {
            "source": {"description": DESCRIPTION},
            "classify_book": {"lcc_class": "E", "evidence": "gripping", "topics": ["war", "rink"]},
            "seed": {"lcc": LCC},
        }
    )
    assert part_of_a_word["evidence_found"] is False  # a quote of one word shows nothing
    assert part_of_a_word["topics"] == ["war"]  # "rink" is only part of "Brink"


def test_the_search_needs_two_shared_words_or_one_word_and_the_class():
    search = _checks().find_similar
    found = search(
        {"check_class": {"lcc_class": "E", "topics": ["Cold War"]}, "seed": {"catalog": CATALOG}}
    )
    assert [c["work_id"] for c in found["candidates"]] == ["W1", "W2"]
    assert [c["number"] for c in found["candidates"]] == [1, 2]
    one_word = search(
        {"check_class": {"lcc_class": "B", "topics": ["war poetry"]}, "seed": {"catalog": CATALOG}}
    )
    assert one_word == {"candidates": [], "candidate_count": 0}


def test_a_pick_stays_only_when_its_number_is_a_candidate():
    record = {
        "source": {"book_id": "B1", "title": "On the Brink"},
        "classify_book": {"evidence": "a gripping narrative"},
        "check_class": {
            "lcc_class": "E",
            "class_name": "History",
            "evidence_found": True,
            "topics": ["Cold War"],
        },
        "write_note": {"note": "A history of the Cold War."},
        "find_similar": {"candidates": [{"number": 1, "work_id": "W1", "title": "Detente"}]},
        "pick_similar": {
            "picks": [{"number": 1, "reason": "Cold War"}, {"number": 7, "reason": "x"}]
        },
    }
    (entry,) = _checks().assemble_entry(record)
    assert entry["similar"] == [{"work_id": "W1", "title": "Detente", "reason": "Cold War"}]
    assert (entry["status"], entry["reasons"]) == (
        "needs_person",
        ["the pick 7 is not a candidate"],
    )

    repeated = {
        **record,
        "pick_similar": {"picks": [{"number": 1, "reason": "a"}, {"number": 1, "reason": "b"}]},
    }
    (entry,) = _checks().assemble_entry(repeated)
    assert entry["similar"] == [{"work_id": "W1", "title": "Detente", "reason": "a"}]
    assert entry["reasons"] == ["the pick 1 is repeated"]

    # on_exhausted: return_last keeps an answer that still breaks a rule.
    kept = {
        **record,
        "classify_book": {**record["classify_book"], "expect": {"failed": ["two_to_five_topics"]}},
    }
    (entry,) = _checks().assemble_entry({**kept, "pick_similar": None})
    assert (entry["status"], entry["reasons"]) == (
        "needs_person",
        ["the class fails: two_to_five_topics"],
    )

    skipped = {**record, "pick_similar": None}  # the guard skipped the step
    (entry,) = _checks().assemble_entry(skipped)
    assert (entry["status"], entry["similar"]) == ("ready", [])


def test_the_golden_check_compares_the_main_class():
    golden = [{"book_id": "B1", "lcc_class": "E", "lcc_number": "E876 .W59 1996"}]
    check = _checks().golden_check
    same = check(
        {"assemble_entry": {"book_id": "B1", "lcc_class": "E"}, "seed": {"golden": golden}}
    )
    assert same == {
        "book_id": "B1",
        "golden_class": "E",
        "golden_number": "E876 .W59 1996",
        "matches_golden": True,
    }
    other = check(
        {"assemble_entry": {"book_id": "B1", "lcc_class": "D"}, "seed": {"golden": golden}}
    )
    assert other["matches_golden"] is False
    no_number = check(
        {
            "assemble_entry": {"book_id": "B1", "lcc_class": "E"},
            "seed": {"golden": [{"book_id": "B1", "lcc_class": "E"}]},
        }
    )
    assert (no_number["golden_number"], no_number["matches_golden"]) == ("", True)


def test_each_book_gets_one_entry_in_a_sandbox_run(tmp_path):
    root = tmp_path / "book_catalog_enrichment"
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    staging = root / "agent_workflow" / "book_catalog_enrichment" / "agent_io" / "staging"
    books = json.loads((staging / "books.json").read_text(encoding="utf-8"))

    result = run_agac(root, "run", "-w", "book_catalog_enrichment", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(
        root, "records", "-w", "book_catalog_enrichment", "-A", "golden_check", "--sandbox"
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr

    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    entries = [row["content"]["assemble_entry"] for row in rows]
    assert sorted(e["book_id"] for e in entries) == sorted(b["book_id"] for b in books)
    assert all(row["content"]["golden_check"]["matches_golden"] for row in rows)
    assert [e["book_id"] for e in entries if e["status"] == "needs_person"] == ["OL1422794W"]
    assert sum(bool(e["similar"]) for e in entries) == 3
