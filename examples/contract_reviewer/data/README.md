# The contract_reviewer data

This folder tells where the contracts of `contract_reviewer` come from, and where their
golden records come from.

## The source

[CUAD v1](https://huggingface.co/datasets/theatticusproject/cuad), the Contract
Understanding Atticus Dataset (CC BY 4.0), revision
`a3c393f5d103fd0c516374e4fdff676c8176dcb1`, file `CUAD_v1/CUAD_v1.json`. It holds 510
commercial contracts from public SEC filings. Lawyers labelled each contract for 41
kinds of clause, and marked the text of each clause that they found. The questions in
`seed_data/contract_policy.json` are the CUAD definitions of the 8 kinds.

`build_contracts.py` builds every file again from the source, and checks the source by
its sha256. Its docstring gives the commands.

## The contracts

`agent_workflow/contract_reviewer/agent_io/staging/contracts.json` holds 6 contracts. A
person picked short contracts of different kinds, with a mix of the 8 clause kinds; one
contract (C-KNOWLABS) has none of them. The text of the source has layout spaces, which
`build_contracts.py` removes; it keeps the paragraphs.

## The golden records

`seed_data/golden_contracts.json` gives each contract the CUAD label of each of the 8
kinds: `clauses` lists the kinds that the lawyers found. `evidence` gives the first words
of the clause that they marked, as a guide for a person. The golden status comes from
the policy: `lawyer_review` when a `lawyer` kind is present, else `standard`.

The labels follow the CUAD definitions, which are wider than the names. For example,
CUAD counts "in no event will either party be liable for any special, indirect,
incidental or consequential damages" as a cap on liability. The last action of the
workflow, `golden_check`, compares each result with its golden record. It is a tool, and
it is the only action that reads the file: no prompt sees it.
