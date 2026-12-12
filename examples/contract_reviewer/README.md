# contract_reviewer

Reviews contracts: it finds 8 kinds of clause that a company checks before it signs, and
sends a contract to a lawyer only when the policy says so. A person approves each review.
It runs on a local model with no API key, or on OpenAI.

The pattern is map, then reduce. agac splits each contract into parts (`chunk_config`),
so a small model with a short context can read a long contract. The model reads one part
at a time and reports each clause kind that the part states, with a quote. A tool keeps a
clause only when its quote is in the part, and a second model call confirms that the
quote answers the question of its kind. A file tool joins the parts of each contract
again, and the policy in `seed_data/contract_policy.json` sets the flags and the status:
no model decides them. The model writes a short memo from the flags, a tool compares each
contract with the labels of lawyers, and a person approves or rejects each review last.

```mermaid
flowchart LR
  S[contract] -- chunk_config --> F[find_clauses<br/>one call per part]
  F --> Q[check_quotes] --> K[confirm_clauses<br/>parts with a clause]
  K --> A[assemble_contract<br/>one call per file]
  A --> M[write_memo] & G[golden_check]
  M & G --> H[approve_review<br/>HITL]
```

## 1. Run it

Offline, with no model and no key (a mock answers each model call):

```bash
agac sandbox check -w contract_reviewer
```

On a local model: install [Ollama](https://ollama.com/download), then:

```bash
bash use_model.sh local                        # pulls gemma4:e2b (7.5 GB) once
agac run -w contract_reviewer --wait
python agent_workflow/contract_reviewer/report.py
```

The run stops at `approve_review` and prints `HITL approval UI ready at:
http://localhost:3001`. Open it, approve or reject each review, and submit. On a Mac with
an M2 Pro chip, the run of 6 contracts (32 parts) took about 2 minutes.

`bash use_model.sh openai` switches to `gpt-6-luna` (put `OPENAI_API_KEY` in `.env`), and
`bash use_model.sh status` shows the current model. The script changes only the lines
marked `# use_model`. `AGAC_OLLAMA_MODEL` sets another model, and `OLLAMA_HOST` another
server. See the [Ollama docs](https://docs.ollama.com/) and [supported GPUs](https://docs.ollama.com/gpu).

## 2. The steps

| Step | Kind | What it does |
|---|---|---|
| `find_clauses` | LLM, one call per part | `chunk_config` splits `source.text` into parts of about 2,800 characters, with 300 of overlap. The model reports each clause kind of the part, with a quote. The schema limits the kind to the names of the policy (`enum`). An `llm_judge` rule |
| `check_quotes` | tool | Keeps a clause only when its quote is in the part |
| `confirm_clauses` | LLM, guard | For each kept quote: does it answer the question of its kind, yes or no? It sees the quote and the question, not the part. The guard skips a part with no kept clause |
| `assemble_contract` | tool, one call per file | Joins the parts of each contract into one row. A clause stays only when it was confirmed. The policy gives the flags, the notes and the status. The row names all the parts in `source_index`, so it keeps the identity of the contract |
| `write_memo` | LLM | A short memo for the owner of the contract, from the flags only. `expect`: the length, and a judge |
| `golden_check` | tool | Compares the clauses and the status with the CUAD labels, and passes the golden values on |
| `approve_review` | HITL | The legal lead sees the result next to the golden values, and approves or rejects the review |

The clause kinds and their review (`seed_data/contract_policy.json`). Each kind is
defined by its question in CUAD:

| Clause kind | Review |
|---|---|
| `non_compete`, `exclusivity`, `minimum_commitment` | `lawyer`: the contract gets `lawyer_review` |
| `renewal_term`, `termination_for_convenience`, `anti_assignment`, `cap_on_liability`, `audit_rights` | `note`: a line in the notes |
| no `cap_on_liability` | a note |

A contract with no lawyer flag gets `standard`, or `check_by_hand` when a quote was
dropped, because the dropped quote can hide a clause. To change a kind, change it in the
policy and in the `enum` of `schema/contract_reviewer/clause_findings.yml`.

## 3. Outputs

`output/contract_reviewer.db` gets two tables: `contracts` (one row per contract) and
`golden` (the match with the CUAD labels, and each difference). `report.py` writes
`contracts.csv` (with empty columns for the person who decides) and `eval.md`.

## 4. Data and results

The 6 contracts come from CUAD v1 (CC BY 4.0): commercial contracts from public SEC
filings, labelled by lawyers. They are a sponsorship, an agency, an outsourcing, a
distributor, a second sponsorship and an IP agreement, of 7,500 to 15,500 characters.
The golden record of each contract is the CUAD label of the 8 kinds: present or not.
Nobody labelled them for this example. Only `golden_check` reads the golden records
(`seed_data/golden_contracts.json`); no prompt sees them. `data/README.md` gives the
source.

Gemma 4 E2B is small. With no confirmation step, it found 15 of the 21 labelled clauses,
but 10 of its 25 clauses were wrong. For example, it filed "This Agreement shall be
governed by ... the laws" as a cap on liability. The quote check cannot catch that,
because the quote is real. With `confirm_clauses`, two runs gave:

1. Recall: 13 of 21 labelled clauses found.
2. Precision: 13 of 14, then 13 of 15 reported clauses are labelled.
3. Status: 3 of 6 contracts get the golden status. The misses are clauses that Gemma
   did not find: the exclusivity of C-SYKES ("appoints SHPS as the exclusive provider"),
   and the minimum commitment of C-TICKETS ("a guaranteed minimum of 3,000,000
   Impressions per month").
4. C-KNOWLABS gets `check_by_hand`: some of its quotes were not in the contract.

A missed clause is the costly error here, so a person approves each review. Read the
lawyer flags, the notes, the dropped quotes and the unconfirmed clauses in
`output/contracts.csv`.

## 5. Use your own contracts

1. Put contracts in `agent_workflow/contract_reviewer/agent_io/staging/` (JSON with
   `contract_id`, `title` and `text`).
2. Set the clause kinds, their questions and their review in
   `seed_data/contract_policy.json`, and the same names in the `enum` of
   `schema/contract_reviewer/clause_findings.yml`.
3. Write golden records for a sample in `seed_data/golden_contracts.json`.
4. Run `agac run -w contract_reviewer --wait --fresh`, then `report.py`, and read `eval.md`.
