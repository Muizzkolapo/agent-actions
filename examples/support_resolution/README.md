# Support Resolution

Triage a help-desk ticket one narrow step at a time. Each model step answers one question
with one JSON field: the type, the severity, the product area, the team, a one-line summary
and a reply. A rule checks each answer. A tool applies the routing rules to the model's own
facts and decides whether the triage is `ready` or `needs_person`. A person approves each
triage last.

This is the workflow that the [Task Decomposition](../../docs.agent-actions/blog) series
walks through.

## Run it

Offline, with no model and no key:

```bash
agac init example support_resolution my_desk && cd my_desk
agac sandbox check -w support_resolution
```

On a local model, Gemma 4 E2B on [Ollama](https://ollama.com/download):

```bash
bash use_model.sh local                  # pulls gemma4:e2b (7.5 GB) once
agac run -w support_resolution --wait
python agent_workflow/support_resolution/report.py
```

The run stops at `review_triage` and prints `HITL approval UI ready at:
http://localhost:3001`. Open it, approve or reject each triage, and submit. On a Mac with an
M2 Pro chip, the run of 12 tickets took 43 to 54 seconds.

`bash use_model.sh openai` switches to `gpt-6-luna` (put `OPENAI_API_KEY` in `.env`), and
`bash use_model.sh status` shows the current model. The script changes only the lines
marked `# use_model`.

## The steps

| Action | Kind | What it does |
|---|---|---|
| `classify_issue` | LLM | `issue_type`: bug, feature_request, question, account_issue or performance |
| `assess_severity` | LLM | `severity`: critical, high, medium or low. It drops the reporter's labels |
| `identify_area` | LLM | `product_area`: one of eight. Runs at the same time as `assess_severity` |
| `assign_team` | LLM | `assigned_team`: one of six, read from the routing rules |
| `summarize_issue` | LLM | `summary`: one line, 5 to 25 words |
| `draft_response` | LLM | `suggested_response`: 30 to 180 words. Skipped when the severity is low |
| `format_output` | tool | Applies the routing rules, sets the status and the reasons |
| `golden_check` | tool | Compares each result with its golden record |
| `review_triage` | HITL | A person approves or rejects each triage |

Each model step has a one-field schema file in `schema/support_resolution/` with an `enum`,
and an `expect:` rule. The `expect:` block in `defaults:` sends a broken answer back to the
model with the reason (`repair: auto`), up to 3 tries. After the last try, agac keeps the
answer with its failed rules (`on_exhausted: return_last`), and `format_output` sends the
ticket to a person.

## The model reports, code decides

`assign_team` reads the routing rules and names a team, but the decision is in code.
`format_output` applies the same rules (`route_team` in
`tools/support_resolution/package_triage_result.py`) to the model's type, severity and
area:

1. A critical ticket goes to `backend`.
2. Else the team whose areas hold the area and whose handles hold the type.
3. Else the first team whose areas hold the area.
4. Else `support`.

When the model's team differs, the status is `needs_person` with the reason, for example
`the model chose backend, the routing rules give docs`. A rule in a tool can be
unit-tested; a rule in a prompt cannot.

## The data

12 tickets from [IT-helpdesk-synthetic-tickets](https://huggingface.co/datasets/Console-AI/IT-helpdesk-synthetic-tickets)
(MIT), three for each priority. The golden severity is the priority of the source, and a
person set the type and the area. See [data/README.md](data/README.md).

## Results

`report.py` writes `output/triage.csv` and `output/eval.md`. Two runs of Gemma 4 E2B gave
the same result:

| Field | Matches the golden record |
|---|---|
| `issue_type` | 10 of 12 |
| `severity` | 5 of 12 |
| `product_area` | 9 of 12 |
| `assigned_team` | 10 of 12 |
| All four | 4 of 12 |

Severity is the weak step: Gemma rated the three urgent tickets high or medium. 10 tickets
were `ready` and 2 `needs_person`. One `ready` ticket, T-442, has the wrong team, because
Gemma chose the wrong area and the rules followed it. The rule check catches a team that
breaks the rules, not a wrong fact. That is why a person reviews each triage.

## Use your own tickets

1. Put your tickets in `agent_workflow/support_resolution/agent_io/staging/` as JSON, each
   with `id`, `title`, `body` and `labels`.
2. Change the teams in `seed_data/routing_rules.json`, and the lists in the prompts, the
   schema `enum`s and the `accepted_values` rules to match.
3. Write golden records for a sample in `seed_data/golden_tickets.json`, or remove
   `golden_check` and its fields from `review_triage`.
4. Run `agac sandbox check -w support_resolution` after each change. Update `sandbox.yml`
   when the tickets change.
