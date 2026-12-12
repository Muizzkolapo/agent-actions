"""The tools of contract_reviewer: plain Python, no network, no model.

check_quotes keeps each clause that the model found only when its quote is in the part.
assemble_contract joins the parts of each contract and applies the policy. golden_check
compares each contract with its golden record.
"""

import re
from typing import Any

from agent_actions import FileUDFResult, udf_tool
from agent_actions.config.schema import Granularity


def _flat(text: str) -> str:
    # One form for a text match: lower case, one kind of quote mark, single spaces.
    text = text.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip()


# The prompt asks for a quote of 5 to 40 words: a shorter one ("exclusive") shows nothing.
MIN_QUOTE_WORDS = 5


def _contains(text: str, phrase: str) -> bool:
    # Whole words only: a quote does not start or end inside a word of the part.
    return bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None


@udf_tool()
def check_quotes(data: dict[str, Any]) -> dict[str, Any]:
    """Keep a clause when its quote is in the part of the contract, word for word."""
    part = _flat(str((data.get("source") or {}).get("text") or ""))
    kept, dropped = [], []
    for finding in (data.get("find_clauses") or {}).get("findings") or []:
        kind = str((finding or {}).get("clause_kind") or "")
        quote = str((finding or {}).get("quote") or "").strip()
        if len(quote.split()) < MIN_QUOTE_WORDS:
            dropped.append(f"the quote of {kind or 'a clause'} is shorter than 5 words: {quote}")
        elif _contains(part, _flat(quote)):
            kept.append({"clause_kind": kind, "quote": quote})
        else:
            dropped.append(f"the quote of {kind or 'a clause'} is not in the part: {quote}")
    return {"kept": kept, "dropped": dropped, "kept_count": len(kept)}


@udf_tool(granularity=Granularity.FILE)
def assemble_contract(data: list[dict[str, Any]]) -> FileUDFResult:
    """Join the parts of each contract into one row, and apply the policy.

    Each item is one part, with the observed fields as flat keys. A clause stays only when
    its quote was kept and confirm_clauses answered yes to its item number. The row of a contract
    names all its parts in source_index, so it keeps the identity of the contract.
    """
    policy = next(
        (item.get("contract_policy") for item in data if item.get("contract_policy")), {}
    )
    kinds = policy.get("clause_kinds") or {}
    contracts: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(data):
        contract_id = str(item.get("contract_id") or "")
        row = contracts.setdefault(
            contract_id,
            {
                "indexes": [],
                "title": str(item.get("title") or ""),
                "quotes": {},
                "dropped": [],
                "unconfirmed": [],
                "unsure": False,
            },
        )
        row["indexes"].append(index)
        part = int(item.get("chunk_index") or 0) + 1
        row["dropped"] += [f"part {part}: {d}" for d in item.get("dropped") or []]
        answers = {
            int(a.get("item") or 0): str(a.get("answer") or "").lower()
            for a in item.get("answers") or []
        }
        for number, finding in enumerate(item.get("kept") or [], start=1):
            kind = str(finding.get("clause_kind") or "")
            answer = answers.get(number)
            if answer != "yes":
                row["unconfirmed"].append(
                    f"part {part}: {kind}" + ("" if answer else " (no answer)")
                )
                # A missing answer, or a no to a clause that needs a lawyer, is for a person.
                if answer is None or kinds.get(kind, {}).get("review") == "lawyer":
                    row["unsure"] = True
                continue
            # The first quote of each kind; an overlap can give the same clause twice.
            row["quotes"].setdefault(kind, str(finding.get("quote") or ""))

    outputs = []
    for contract_id, row in contracts.items():
        clauses = [k for k in kinds if k in row["quotes"]]  # in the order of the policy
        lawyer, notes = [], []
        for kind in clauses:
            line = f'{kind}: {kinds[kind]["why"]}. "{row["quotes"][kind]}"'
            (lawyer if kinds[kind].get("review") == "lawyer" else notes).append(line)
        for kind, why in (policy.get("when_missing") or {}).items():
            if kind not in clauses:
                notes.append(why)
        outputs.append(
            {
                "source_index": row["indexes"],
                "data": {
                    "contract_id": contract_id,
                    "title": row["title"],
                    "parts": len(row["indexes"]),
                    "clauses": clauses,
                    "quotes": [{"clause_kind": k, "quote": row["quotes"][k]} for k in clauses],
                    "lawyer_flags": lawyer,
                    "notes": notes,
                    "dropped": row["dropped"],
                    "unconfirmed": row["unconfirmed"],
                    "status": _status(lawyer, bool(row["dropped"]) or row["unsure"]),
                },
            }
        )
    return FileUDFResult(outputs=outputs)


def _status(lawyer: list[str], unsure: bool) -> str:
    """The status of a contract from its lawyer flags and its failed checks.

    lawyer_review: a clause needs a lawyer. check_by_hand: no clause needs a lawyer, but a
    quote was dropped or a clause was not confirmed, so a clause can be missing. standard:
    neither.
    """
    if lawyer:
        return "lawyer_review"
    return "check_by_hand" if unsure else "standard"


@udf_tool()
def golden_check(data: dict[str, Any]) -> dict[str, Any]:
    """Compare the clauses and the status of a contract with its golden record.

    The golden record (seed_data/golden_contracts.json) holds the CUAD labels of the 8
    clause kinds: data/README.md. The golden status comes from the same policy. A contract
    with the status check_by_hand goes to a person, so its status is not compared. Only
    this tool reads the golden records: no prompt sees them.
    """
    review = data.get("assemble_contract") or {}
    seed = data.get("seed") or {}
    contract_id = str(review.get("contract_id") or "")
    golden = next(
        (g for g in seed.get("golden") or [] if g.get("contract_id") == contract_id), None
    )
    if golden is None:
        return {
            "contract_id": contract_id,
            "golden_clauses": [],
            "golden_status": "",
            "clauses_match": False,
            "status_match": False,
            "matches_golden": False,
            "found": 0,
            "missed": [],
            "extra": [],
            "differences": ["no golden record for this contract"],
        }
    kinds = (seed.get("contract_policy") or {}).get("clause_kinds") or {}
    want, got = set(golden.get("clauses") or []), set(review.get("clauses") or [])
    lawyer = any(kinds.get(k, {}).get("review") == "lawyer" for k in want)
    status = "lawyer_review" if lawyer else "standard"
    status_match = review.get("status") in (status, "check_by_hand")
    missed, extra = sorted(want - got), sorted(got - want)
    differences = []
    if missed:
        differences.append(f"missed: {', '.join(missed)}")
    if extra:
        differences.append(f"extra: {', '.join(extra)}")
    if not status_match:
        differences.append(f"status: {review.get('status') or 'none'}, golden {status}")
    return {
        "contract_id": contract_id,
        # The golden values, so that the reviewer sees them next to the workflow's answer.
        "golden_clauses": sorted(want),
        "golden_status": status,
        "clauses_match": want == got,
        "status_match": status_match,
        "matches_golden": not differences,
        "found": len(want & got),
        "missed": missed,
        "extra": extra,
        "differences": differences,
    }
