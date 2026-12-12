"""Build the contract_reviewer contracts and their golden records from a public dataset.

The source is CUAD v1, the Contract Understanding Atticus Dataset (CC BY 4.0): 510
commercial contracts from public SEC filings. Lawyers labelled each contract for 41 kinds
of clause, with the text of each clause that they found.
https://huggingface.co/datasets/theatticusproject/cuad

A person picked the 6 contracts in PICKS: short contracts of different kinds, with a mix of
the 8 clause kinds of seed_data/contract_policy.json. The golden record of a contract is
the CUAD label of each of the 8 kinds: present or not. Nobody labelled them for this
example.

Download the source at the pinned revision, then run this script from the project root:

    curl -L -o CUAD_v1.json \
      https://huggingface.co/datasets/theatticusproject/cuad/resolve/a3c393f5d103fd0c516374e4fdff676c8176dcb1/CUAD_v1/CUAD_v1.json
    python data/build_contracts.py CUAD_v1.json

It writes agent_workflow/contract_reviewer/agent_io/staging/contracts.json and
seed_data/golden_contracts.json.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

SOURCE_SHA256 = "ed0b77d85bdf4014d7495800e8e4a70565b48ee6f8a2e5dca9cf8655dbf10eae"

# The clause kinds of the policy, with the name of their CUAD label.
KINDS = {
    "renewal_term": "Renewal Term",
    "termination_for_convenience": "Termination For Convenience",
    "non_compete": "Non-Compete",
    "exclusivity": "Exclusivity",
    "anti_assignment": "Anti-Assignment",
    "cap_on_liability": "Cap On Liability",
    "minimum_commitment": "Minimum Commitment",
    "audit_rights": "Audit Rights",
}

# (contract id, the CUAD title of the contract)
PICKS = [
    ("C-TICKETS", "TICKETSCOMINC_06_22_1999-EX-10.22-SPONSORSHIP AGREEMENT"),
    ("C-ALCO", "ALCOSTORESINC_12_14_2005-EX-10.26-AGENCY AGREEMENT"),
    ("C-SYKES", "SYKESHEALTHPLANSERVICESINC_04_24_1998-EX-10.14-OUTSOURCING AGREEMENT"),
    ("C-LUCID", "LUCIDINC_04_15_2011-EX-10.9-DISTRIBUTOR AGREEMENT"),
    ("C-GAINSCO", "GAINSCOINC_01_21_2010-EX-10.41-SPONSORSHIP AGREEMENT"),
    ("C-KNOWLABS", "KNOWLABS,INC_08_15_2005-EX-10-INTELLECTUAL PROPERTY AGREEMENT"),
]


def clean(text: str) -> str:
    """Remove the layout spaces of the source; keep the paragraphs."""
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def main(source: str) -> None:
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        sys.exit(f"{source}: not the pinned revision of the source (sha256 differs)")
    by_title = {c["title"]: c["paragraphs"][0] for c in json.loads(raw)["data"]}

    contracts, golden = [], []
    for contract_id, title in PICKS:
        paragraph = by_title[title]
        labels = {qa["id"].split("__")[-1]: qa for qa in paragraph["qas"]}
        name = labels["Document Name"]["answers"][0]["text"].strip()
        contracts.append(
            {
                "contract_id": contract_id,
                "title": clean(name).title(),
                "text": clean(paragraph["context"]),
            }
        )
        present = [k for k, label in KINDS.items() if not labels[label]["is_impossible"]]
        golden.append(
            {
                "contract_id": contract_id,
                "cuad_title": title,
                "clauses": present,
                # The first words of the clause that the lawyers marked, as a guide.
                "evidence": {
                    k: clean(labels[KINDS[k]]["answers"][0]["text"])[:160] for k in present
                },
            }
        )

    Path("agent_workflow/contract_reviewer/agent_io/staging/contracts.json").write_text(
        json.dumps(contracts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    Path("seed_data/golden_contracts.json").write_text(
        json.dumps(golden, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(contracts)} contracts and their golden records")  # noqa: T201


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python data/build_contracts.py <CUAD_v1.json>")
    main(sys.argv[1])
