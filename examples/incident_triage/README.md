# incident_triage

Triages incident reports: the component, the severity, the team to page and the first
steps. A team is paged only after a person approves. It runs on a local model with no
API key, or on OpenAI.

The model reports facts; tools decide. The model writes the facts of a report and quotes
the words that show them. Three voters answer the impact questions. A tool takes the
majority, and the policy in `seed_data/oncall_policy.json` turns the facts into the
severity: no model picks a severity. The plan copies steps from a similar past incident,
and a tool checks each copied step. A tool sets the status: `page_now`, `ticket`, or
`needs_person` with the reasons. A tool compares each result with a golden record, and a
person approves or rejects each triage last.

```mermaid
flowchart LR
  E[extract_incident_details] --> C[check_details]
  E --> V1[assess_impact_1] & V2[assess_impact_2] & V3[assess_impact_3] --> A[aggregate_severity]
  A & C --> T[assign_response_team] --> X[generate_executive_summary<br/>SEV1 and SEV2]
  E --> P[generate_response_plan<br/>retrieve past_incidents] --> K[check_plan]
  K & X --> F[format_triage_output] --> G[golden_check] --> H[approve_page<br/>HITL]
```

## 1. Run it

Offline, with no model and no key (a mock answers each model call):

```bash
agac sandbox check -w incident_triage
```

On a local model: install [Ollama](https://ollama.com/download), then:

```bash
bash use_model.sh local                        # pulls gemma4:e2b (7.5 GB) once
agac run -w incident_triage --wait
python agent_workflow/incident_triage/report.py
```

The run stops at `approve_page` and prints `HITL approval UI ready at:
http://localhost:3001`. Open it, approve or reject each triage, and submit. On a Mac with
an M2 Pro chip, the run of 12 incidents took about 2 minutes.

`bash use_model.sh openai` switches to `gpt-6-luna` (put `OPENAI_API_KEY` in `.env`), and
`bash use_model.sh status` shows the current model. The script changes only the lines
marked `# use_model`. `AGAC_OLLAMA_MODEL` sets another model, and `OLLAMA_HOST` another
server. See the [Ollama docs](https://docs.ollama.com/) and [supported GPUs](https://docs.ollama.com/gpu).

## 2. The steps

| Step | Kind | What it does |
|---|---|---|
| `extract_incident_details` | LLM | Component, environment, symptom and two quotes. `expect` rules with repair, and an `llm_judge` rule |
| `check_details` | tool | Each quote must be in the report. The policy picks the team of the component |
| `assess_impact` → `aggregate_severity` | 3 LLM versions, tool | Three voters answer the outage, customer-facing and security questions. The tool takes the majority of each fact and the severity from the policy, and marks a split vote |
| `assign_response_team` | tool | The teams, the channel, page or ticket, and the response time |
| `generate_response_plan` → `check_plan` | LLM with retrieval, tool | Copies the first steps of the past incident with the same fault (`knowledge/past_incidents.jsonl`). Each step must be in that past incident |
| `generate_executive_summary` | LLM, guard | Two sentences for the leaders, for SEV1 and SEV2 only. The guard skips the others, and they go on |
| `format_triage_output` | tool | `page_now`, `ticket`, or `needs_person` when a check failed, with the reasons |
| `golden_check` | tool | Compares the component, the severity and the first team with the golden record, and passes the golden values on |
| `approve_page` | HITL | The on-call lead sees the result next to the golden values, and approves or rejects the triage |

The severity rules, in order (the first rule that matches wins):

| Facts | Severity |
|---|---|
| security: compromise | SEV1 |
| environment: test | SEV4 |
| outage: down, customer-facing | SEV1 |
| outage: degraded, customer-facing | SEV2 |
| outage: down, not customer-facing | SEV2 |
| outage: degraded, not customer-facing | SEV3 |
| security: weakness | SEV3 |
| anything else | SEV4 |

## 3. Outputs

`output/incident_triage.db` gets two tables: `triage` (one row per incident) and `golden`
(the match with the golden record, and each difference). `report.py` writes `triage.csv`
(with empty columns for the person who decides) and `eval.md`.

## 4. Data and results

The 12 incidents come from a public dataset of IT tickets (MIT). A person labelled each
one: the component, the environment and the three impact facts. The policy gives the
golden severity and team from these labels, with the same rules as the workflow. The 60
past incidents are other rows of the same dataset, with the resolution that an engineer
wrote. Only `golden_check` reads the golden records (`seed_data/golden_incidents.json`);
no prompt sees them. `data/README.md` gives the sources.

Gemma 4 E2B is small. Its JSON is always valid, because agac sends Ollama the schema, but
its facts can be wrong, and they change from run to run. In two runs it matched 7 of the
12 golden records each time:

1. The voters split on 2 or 3 incidents. Those incidents go to a person, with the votes as
   the reason.
2. INC-01845 (Nginx: no live upstreams) got SEV2, not SEV1. The right team is paged.
3. INC-02577 (CoreDNS cannot be scheduled) got `containers` and SEV3, not `dns` and SEV2:
   a ticket, not a page.
4. INC-01401 (a 504 on `/checkout`) got `containers`, not `web_proxy`, because its log
   names a Kubernetes router.

The checks are now stricter than in those two runs: a failed judge or voter, a ticket
quote shorter than 2 words and a page with no summary also send an incident to a person.
So a run can show more `needs_person` incidents than the list above.

Read the reasons in `output/triage.csv`. This is why a person approves each page.

## 5. Use your own incidents

1. Put incidents in `agent_workflow/incident_triage/agent_io/staging/` (JSON with
   `incident_id`, `ticket` and `log`).
2. Put your resolved incidents in `knowledge/past_incidents.jsonl` (one JSON object on
   each line, with `incident_id`, `ticket`, `diagnosis` and `resolution`).
3. Set the components, teams and severity rules in `seed_data/oncall_policy.json`.
4. Write golden records for a sample in `seed_data/golden_incidents.json`.
5. Run `agac run -w incident_triage --wait --fresh`, then `report.py`, and read `eval.md`.
