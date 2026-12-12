# output

What a run of contract_reviewer writes here:

| File | Written by | Contents |
|---|---|---|
| `contract_reviewer.db` | the `outputs:` block of the workflow | the table `contracts` (one row per contract, from `assemble_contract`) and the table `golden` (from `golden_check`) |
| `contracts.csv` | `agent_workflow/contract_reviewer/report.py` | one row per contract: status, clauses, lawyer flags, notes, dropped quotes, the memo, approval, and three empty columns for the person who decides |
| `eval.md` | `report.py` | each contract against the CUAD labels, with the clause recall and precision and the status matches |

This folder ships with the project, because SQLite does not create the folder of its
database file.
