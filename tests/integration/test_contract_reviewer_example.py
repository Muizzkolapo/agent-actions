"""The contract_reviewer example: a map over the parts of each contract, then a reduce.

agac splits each contract into parts (chunk_config). The model reports the clauses of
each part. The tools keep a clause only when its quote is in the part and the model
confirmed it, join the parts of each contract into one row with the policy, and compare it
with the CUAD labels. The sandbox run uses the example's own scenario (sandbox.yml).
"""

from __future__ import annotations

import importlib.util
import json
import shutil

from tests._support.agac_cli import REPO, run_agac

EXAMPLE = REPO / "examples" / "contract_reviewer"
_RUN_OUTPUT = shutil.ignore_patterns(
    "store", "target", "sandbox", "logs", ".agac", "*.db", "*.csv", "eval.md"
)


def _checks():
    source = EXAMPLE / "tools" / "contract_reviewer" / "contract_checks.py"
    spec = importlib.util.spec_from_file_location("contract_checks", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _policy() -> dict:
    return json.loads((EXAMPLE / "seed_data" / "contract_policy.json").read_text())


def test_a_clause_stays_only_when_its_quote_is_in_the_part():
    checked = _checks().check_quotes(
        {
            "source": {"text": "Neither party shall assign this Agreement\nwithout consent."},
            "find_clauses": {
                "findings": [
                    {
                        "clause_kind": "anti_assignment",
                        "quote": "neither party shall ASSIGN this agreement without consent",
                    },
                    {
                        "clause_kind": "exclusivity",
                        "quote": "Lucid appoints an exclusive distributor",
                    },
                ]
            },
        }
    )
    assert checked["kept"] == [
        {
            "clause_kind": "anti_assignment",
            "quote": "neither party shall ASSIGN this agreement without consent",
        }
    ]
    assert checked["kept_count"] == 1
    assert checked["dropped"] == [
        "the quote of exclusivity is not in the part: Lucid appoints an exclusive distributor"
    ]


def _part(contract_id, index, kept, answers, dropped=()):
    # A FILE tool gets the observed fields of each part as flat keys.
    return {
        "contract_id": contract_id,
        "title": "Supply Agreement",
        "chunk_index": index,
        "chunk_count": 2,
        "kept": kept,
        "dropped": list(dropped),
        "answers": answers,
        "contract_policy": _policy(),
    }


def test_the_parts_of_each_contract_become_one_row_with_the_policy():
    exclusive = {"clause_kind": "exclusivity", "quote": "the exclusive provider"}
    audit = {"clause_kind": "audit_rights", "quote": "may audit the records"}
    result = _checks().assemble_contract(
        [
            _part(
                "C-1",
                0,
                [exclusive, audit],
                [{"item": 1, "answer": "yes"}, {"item": 2, "answer": "no"}],
            ),
            _part("C-2", 0, [audit], [{"item": 1, "answer": "yes"}]),
            _part("C-1", 1, [], None),  # the guard skipped confirm_clauses: no answers
            _part("C-2", 1, [], None, dropped=["the quote of non_compete is not in the part: x"]),
        ]
    )
    rows = {o["data"]["contract_id"]: o for o in result.outputs}
    # Each row names all the parts of its contract, so it keeps the identity of the contract.
    assert rows["C-1"]["source_index"] == [0, 2]
    assert rows["C-2"]["source_index"] == [1, 3]
    one, two = rows["C-1"]["data"], rows["C-2"]["data"]
    assert one["clauses"] == ["exclusivity"]
    assert one["unconfirmed"] == ["part 1: audit_rights"]
    assert one["status"] == "lawyer_review"
    assert one["lawyer_flags"] == [
        'exclusivity: a party must deal only with the other party. "the exclusive provider"'
    ]
    assert "no cap on liability was found: check what a breach can cost" in one["notes"]
    assert two["clauses"] == ["audit_rights"]
    assert two["status"] == "check_by_hand"  # a dropped quote can hide a clause


def test_the_golden_check_names_the_missed_and_the_extra_clauses():
    golden = [{"contract_id": "C-1", "clauses": ["exclusivity", "audit_rights"]}]
    review = {
        "contract_id": "C-1",
        "clauses": ["audit_rights", "renewal_term"],
        "status": "standard",
    }
    checked = _checks().golden_check(
        {"assemble_contract": review, "seed": {"golden": golden, "contract_policy": _policy()}}
    )
    assert checked["found"] == 1
    assert checked["missed"] == ["exclusivity"]
    assert checked["extra"] == ["renewal_term"]
    assert checked["differences"] == [
        "missed: exclusivity",
        "extra: renewal_term",
        "status: standard, golden lawyer_review",
    ]


def test_each_contract_is_reviewed_once_in_a_sandbox_run(tmp_path):
    root = tmp_path / "contract_reviewer"
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    staging = root / "agent_workflow" / "contract_reviewer" / "agent_io" / "staging"
    contracts = json.loads((staging / "contracts.json").read_text(encoding="utf-8"))

    result = run_agac(root, "run", "-w", "contract_reviewer", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(root, "records", "-w", "contract_reviewer", "-A", "golden_check", "--sandbox")
    assert shown.returncode == 0, shown.stdout + shown.stderr

    rows = json.loads(shown.stdout[shown.stdout.index("[") :])
    reviews = [row["content"]["assemble_contract"] for row in rows]
    assert sorted(r["contract_id"] for r in reviews) == sorted(c["contract_id"] for c in contracts)
    assert sum(r["parts"] for r in reviews) > len(contracts) > 1
    assert {r["status"] for r in reviews} == {"lawyer_review", "standard", "check_by_hand"}


def test_the_review_page_shows_the_golden_values_next_to_the_result(tmp_path):
    root = tmp_path / "contract_reviewer"
    shutil.copytree(REPO / "examples" / "contract_reviewer", root, ignore=_RUN_OUTPUT)
    result = run_agac(root, "run", "-w", "contract_reviewer", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(
        root, "records", "-w", "contract_reviewer", "-A", "approve_review", "--sandbox"
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr

    seed = root / "seed_data" / "golden_contracts.json"
    golden = {g["contract_id"]: g for g in json.loads(seed.read_text(encoding="utf-8"))}
    rows = json.loads(shown.stdout[shown.stdout.index("[") :])
    assert rows
    for row in rows:
        check = row["content"]["golden_check"]
        g = golden[check["contract_id"]]
        want = {"clauses": sorted(g["clauses"])}
        assert {k: check["golden_" + k] for k in want} == want
