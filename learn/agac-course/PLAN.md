# agac course: the plan

A folder of Jupyter notebooks that teaches agac (Agent Actions) v5.1.0 from the first
workflow to every advanced feature. Status: **approved; being built** (the notebooks are in `src/` and `notebooks/`).

## 1. Where the plan comes from

| Source | What was done | Result |
|---|---|---|
| Docs | All 89 pages under `docs.agent-actions/docs/` read, surprising claims checked against the code and with real commands | A catalog of about 90 features in 10 areas (section 4) |
| Skills | All four bundled skills read, with every reference and script | 40 rules, patterns, anti-patterns, checklists and the 9-step design method |
| Examples | All 12 example projects run offline from copies | All 12 run offline. 11 exit 0 at once. `ticket_triage_warehouse` exits 1 until its seed script runs, as its README says. All 7 `sandbox_expected.yml` checks pass |
| Starter | `agac init my_sandbox --template sandbox` (workflow `support_desk`) | Passes 58 of 58 checks offline in about 5 seconds |
| Courses | 11 courses (DeepLearning.AI, LangChain Academy, Hugging Face, fast.ai, dbt, Dagster, Temporal, FSDL, Google MLCC, Anthropic) and the teaching research behind them | The lesson template and the course shape (sections 5 and 6) |
| Toolchain | A separate environment with Jupyter, matplotlib and `agent-actions==5.1.0` from PyPI | A notebook ran `agac init` and a sandbox run in a fresh kernel in 15 s, and kept its figure inside the file |

## 2. Assumptions (the template fields were empty)

| Field | Assumption |
|---|---|
| SUBJECT | agac v5.1.0 (`main` at `ea208d584`) and every feature in section 4 |
| SOURCE | This repo: the docs, the four skills, the 12 examples, the code and its `_MANIFEST.md` files. Where the docs and the code disagree, the code wins, and section 9 lists each case |
| GOAL | Explain and defend agac's design decisions in an interview |
| WHAT YOU KNOW | Python, YAML, the shell and calling an LLM API. agac's internals are new |
| WHERE TO SAVE | `learn/agac-course/` in this repo. Not committed unless you ask |
| ENVIRONMENT | `learn/agac-course/.venv` with pinned `agent-actions==5.1.0`, Jupyter and matplotlib. The repo's own environment stays unchanged |
| NO API KEY | Every notebook runs offline (section 7) |

## 3. Your asks, numbered

1. **Goal:** 1a a folder of notebooks; 1b all advanced features; 1c end to end.
2. **Before writing:** 2a read all sources, trust the code; 2b number the asks; 2c order the decisions; 2d show the outline and wait.
3. **Structure:** 3a one system diagram, the ask table and the plan; 3b the problem first, the original failing; 3c small versions; 3d repeat the ask and the reason in each section; 3e final code, a change table, limits and practice questions.
4. **Each decision:** 4a the question; 4b the options with gain and cost; 4c the choice and why; 4d the production change and the sign that triggers it.
5. **Explanations:** 5a short and simple; 5b define each term at first use; 5c name the subject; 5d one name for one thing; 5e a real example before the rule; 5f compare with what you know.
6. **Experiments:** 6a numbered, three lines first; 6b predict; 6c tables with a reading line; 6d failures in detail; 6e say if a failure is wanted; 6f explain the meaning.
7. **Diagrams:** 7a only where they help; 7b explain every part; 7c before and after on one example; 7d check each image.
8. **Interview boxes:** problem, cause, solution and limits, in your words.
9. **Truth:** 9a real numbers only; 9b label assumptions and untested claims; 9c recheck "all", "never", "only", "because"; 9d report mistakes.
10. **Technical:** 10a runs top to bottom, fixed seeds; 10b sources unchanged, new files apart; 10c short cells, hidden helpers; 10d images inside; 10e a notes cell.
11. **Later questions:** answer first, then fix the notebook; back up first; never change your notes.
12. **Before "done":** run all, look at the diagrams, check every ask and term, report.

The feature asks come from section 4: each notebook section repeats the full text of
the feature ask it answers (ask 3d), for example "F1: `expect:` rules and repair".

## 4. The feature catalog (the content asks)

Level: B basic, I intermediate, A advanced. Offline: Y yes, P partly. NB: the notebook
that teaches it. From the docs survey; each line is checked again against the code
when its notebook is written.

### A. Project, setup and tooling
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| A1 | `agac init` and its templates; the `agent_actions.yml` marker | B | Y | 02 |
| A2 | `agac example` / `init list` (needs GitHub; local copies in `examples/`) | B | P | 02 |
| A3 | Config levels: `default_agent_config` → `defaults:` → action; `schema_path`, `tool_path`, seed paths | B | Y | 02 |
| A4 | Workflow top-level keys (strict: an unknown key is refused) | B | Y | 02 |
| A5 | Jinja in workflow files: `templates/` macros, `env()`, rendered workflows | A | Y | 15 |
| A6 | Logging: `--debug`, `-v`, `-q`, `logging:`, `events.json`, `errors.json` | I | Y | 20 |
| A7 | Editor: `agac-lsp`, the VS Code extension | I | Y (outside a notebook) | 22 |
| A8 | Skills and the Claude Code plugin | I | Y | 22 |
| A9 | `agac mcp`: the MCP server for AI assistants | A | Y | 22 |
| A10 | The stability policy | B | Y | 22 |

### B. Actions, context and input
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| B1 | Action fields: `name`, `intent`, `kind`, `dependencies`, `prompt`, `schema` | B | Y | 02 |
| B2 | The DAG, levels, `-e auto/parallel/sequential`, `--concurrency-limit` | B | Y | 04 |
| B3 | `{{ action.field }}` references and their preflight check | B | Y | 04 |
| B4 | `context_scope`: `observe`, `passthrough`, `drop` (required) | B | Y | 04 |
| B5 | Optional observe (`a.f?`, `optional` with `default`) | I | Y | 05 |
| B6 | `context_block: auto/all/none` | A | Y | 04 |
| B7 | Fan-in and its pairing rules | A | Y | 14 |
| B8 | Seed data and `select_by` | I | Y | 04 |
| B9 | Input formats and staging checks | B | P (text splitting may need a download) | 03 |
| B10 | `data_source`: local, api, database; `--refresh-input` | I | P | 18 |
| B11 | `chunk_config` and split methods | I | P (`chars`, `markdown`) | 03 |

### C. Prompts, schemas and models
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| C1 | The prompt store, inline prompts, `prompt_debug` | B | Y | 02 |
| C2 | Prompt Jinja: filters, `load_prompt`, macros | I | Y | 16 |
| C3 | Schemas: shorthand, JSON Schema, inline | B | Y | 02 |
| C4 | Non-JSON mode (`json_mode: false`, `output_field`) | I | Y | 16 |
| C5 | `dispatch_task`: Python picks the prompt or the schema per record | A | Y | 16 |
| C6 | Prompt caching (`enable_prompt_caching`, `{% cache_point %}`) | A | P (warnings only) | 13 |
| C7 | Vendors and model fields, `agac-provider` | I | P | 13 |
| C8 | `endpoints:` for your own OpenAI-compatible server | A | Y with a local server | 13 |
| C9 | `--model ACTION=MODEL` for one run | I | Y | 13 |

### D. Control flow
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| D1 | Guards: `skip`, `filter`, `warn`, UDF guards, timeouts | B→I | Y | 05 |
| D2 | Versions and `version_consumption: merge` | I | Y | 14 |
| D3 | `- route:` and `- join:`; `sent_elsewhere` | I | Y | 05 |
| D4 | Branch files and `- include:` (`as`, `inputs`, `override`, `remove`) | A | Y | 15 |
| D5 | `- loop:` (`until`, `feedback`, `max_iterations`) | A | Y | 15 |
| D6 | Fix only the failed records: repair, a guarded fix action, or a loop | A | Y | 08 |

### E. Tools
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| E1 | Record tools: `kind: tool`, `impl`, `@udf_tool` | B | Y | 06 |
| E2 | FILE tools, `FileUDFResult`, `source_index`, lineage | A | Y | 06 |
| E3 | `args:` and `terminal: true` sinks | I | Y | 06 |
| E4 | Check tools: `agac.check_distinct`, `check_distribution`, `check_length_spread` | I | Y | 06 |
| E5 | `list-udfs`, `validate-udfs`, the DAG-fit preflight | B | Y | 06 |
| E6 | `kind: mcp` actions and `mcp_servers:` | A | P (sandbox mock; a local server to verify) | 22 |
| E7 | `is_sandbox_run()` | I | Y | 06 |

### F. Quality and review
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| F1 | `expect:`: repair, `structural`, `max_iterations`, `on_exhausted` | I | Y | 07 |
| F2 | The rule types, `severity`, `row_condition`, `hint` | I | Y | 07 |
| F3 | `llm_judge`: `votes`, `model`, `context`, budget, judge batches | A | P (seeded verdicts) | 08 |
| F4 | Rules in schema files and suites; `agac expect list/report` | I | Y | 07 |
| F5 | `@expectation_check`: your own rule type | A | Y | 08 |
| F6 | The validation layers; schema-echo detection | I | Y | 07 |
| F7 | `kind: hitl`: human review | I | P (auto-approve; HTTP drive to verify) | 19 |
| F8 | Prompt evaluation: versions × models | A | Y with a local server | 21 |
| F9 | `agac tune` | A | Y with a local server | 21 |

### G. Execution, recovery and batch
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| G1 | `retry:` (off until the block exists) | I | Y | 10 |
| G2 | `on_empty`, `request_timeout`, `context_window`, concurrency knobs | A | P | 13 |
| G3 | `run_mode: batch`, `--wait`, exit 4 | A | Y | 13 |
| G4 | Batch recovery: missing records, then repairs, then judge batches | A | Y | 13 |
| G5 | `agac batch status/retrieve` | A | N (no `--sandbox`) | 13 (read only) |
| G6 | An edit re-runs nothing; `--rerun`, `--where`, `--records`, `--dry-run` | I→A | Y | 11 |
| G7 | `agac retry` and its options | I | Y | 10 |
| G8 | `--fresh`, `agac clean` (and the staging trap) | B | Y | 11 |
| G9 | Record and file limits | I | Y | 11 |
| G10 | `failure_limit` | I | Y | 10 |
| G11 | Exit codes and the run lock | B | Y | 10 |

### H. Sandbox
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| H1 | `--sandbox` and the mock vendor | B | Y | 02 |
| H2 | Scenarios: faults, `break_rules`, `pin`, `stub`, `records`, `batch`, presets | I | Y | 12 |
| H3 | `agac sandbox check` and `sandbox_expected.yml` | I | Y | 12 |
| H4 | The sandbox starter project | B | Y | 24 |

### I. Knowledge and retrieval
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| I1 | `knowledge:` bases, `keyword` and `fuzzy` indexes | A | Y | 17 |
| I2 | `context_scope.retrieve` entries; the `<action>__<entry>` step | A | Y | 17 |
| I3 | `from: <action>`: search an earlier action's records | A | Y | 17 |
| I4 | `agac knowledge list/build/search` | I | Y | 17 |

### J. Store, state, observability and outputs
| ID | Feature | Lvl | Offline | NB |
|---|---|---|---|---|
| J1 | The store, `.agent_status.json`, resume | I | Y | 03 |
| J2 | Dispositions and `agac dispositions` | B | Y | 03 |
| J3 | Traces, labels, `--diff`, `--stats`, `compare:`, `@compare_metric` | I→A | Y | 20 |
| J4 | `records`, `preview`, `status`, `schema`, `inspect` | B | Y | 02 |
| J5 | Record states, history and lineage | I | Y | 03 |
| J6 | `agac usage` and `prices:` | I | P (0 tokens in a sandbox) | 13 |
| J7 | The dashboard: `agac docs` | I | Y | 20 |
| J8 | `connections:`, `outputs:` and `agac export` | I | Y (a real run on `agac-provider`) | 18 |

## 5. The design decisions, in order

Each decision follows from the one before. Each gets a decision record in its notebook:
the question, the real options with gain and cost, the choice and why, and what would
change in production and the sign for it.

| # | Question | NB |
|---|---|---|
| D1 | Why write workflows as YAML, prompts and schemas instead of code? | 01 |
| D2 | Why is an action one unit of outcome, with a required `intent`, in a static graph? | 02 |
| D3 | Why must every action declare its context, and why check it before the run? | 04 |
| D4 | Why a stable record id, an append-only record, and a durable SQLite store? | 03 |
| D5 | Why does each record keep its own outcome, so one failure does not stop the run? | 03 |
| D6 | Why guards, and why `filter` and `skip` as two different defaults? | 05 |
| D7 | Why a router and a join instead of parallel guards? | 05 |
| D8 | Why let code decide what code can decide, and why two tool granularities? | 06 |
| D9 | Why rules on outputs, repair with hints, and calibration before a rule may block? | 07 |
| D10 | Why judges with votes and budgets, and never an action that grades itself? | 08 |
| D11 | Why keep retry apart from repair, and why is retry off by default? | 10 |
| D12 | Why does an edit re-run nothing, and why must a rerun be named? | 11 |
| D13 | Why a mock vendor with scenarios, and outcomes checked as tests? | 12 |
| D14 | Why batch and online modes, and recovery in phases? | 13 |
| D15 | Why versions for fan-out, and a vote in code? | 14 |
| D16 | Why branches and loops unrolled into a static graph? | 15 |
| D17 | Why local keyword and fuzzy indexes, and retrieval as its own step? | 17 |
| D18 | Why a database snapshot, three output modes, and no tables from a sandbox run? | 18 |
| D19 | Why is human review a step in the graph, with decisions kept as data? | 19 |
| D20 | Why a trace for every call, labelled runs, and a statistical comparison? | 20 |
| D21 | Why tune from failures, decide on held-back records, and accept only through the CLI? | 21 |
| D22 | Why expose agac to assistants (MCP, skills) and publish a stability policy? | 22 |

## 6. The notebooks

About 30–45 minutes each, with at most four new ideas per notebook. 28 notebooks,
about 15–20 hours in total. Prerequisites are named at the top of each notebook, so the
advanced parts can be taken in another order.

| NB | Title | Teaches (feature IDs) | Decisions |
|---|---|---|---|
| **Part 0: Start** | | | |
| 00 | Start here | The system diagram, the ask table, the coverage matrix, how the notebooks work, the setup check, the glossary | all |
| 01 | Why agac exists | A plain Python script over a mock model fails: a crash loses paid answers, a record has no id, one step cannot run again, nothing checks the output. Then the same job as one agac action | D1 |
| **Part A: Core (the running example grows)** | | | |
| 02 | Project and first action | A1–A4, B1, C1, C3, H1, J4; the two offline modes | D2 |
| 03 | Records and the store | B9, B11, J1, J2, J5 | D4, D5 |
| 04 | Data flow between actions | B2, B3, B4, B6, B8 | D3 |
| 05 | Guards, routes and joins | B5, D1, D3 | D6, D7 |
| 06 | Tools | E1–E5, E7 | D8 |
| 07 | Expectations | F1, F2, F4, F6 | D9 |
| 08 | Judges and your own checks | F3, F5, D6; golden records | D10 |
| 09 | Checkpoint project | A new small task with a faded scaffold, graded by `sandbox check` | review |
| **Part B: Reliability and operations** | | | |
| 10 | Failures and retry | G1, G7, G10, G11 | D11 |
| 11 | Edits, reruns and resume | G6, G8, G9 | D12 |
| 12 | The sandbox as a test harness | H2, H3 | D13 |
| 13 | Run modes, scale and cost | G2–G5, C6–C9, J6 | D14 |
| **Part C: Composition** | | | |
| 14 | Versions and voting | B7, D2; blind verification | D15 |
| 15 | Branches, includes and loops | D4, D5, A5 | D16 |
| 16 | Dynamic prompts and text mode | C2, C4, C5 | — |
| **Part D: Data and integrations** | | | |
| 17 | Knowledge and retrieval | I1–I4 | D17 |
| 18 | Databases and outputs | B10, J8 | D18 |
| 19 | Human review | F7 | D19 |
| 20 | Observability | A6, J3, J7 | D20 |
| 21 | Evaluation and prompt tuning | F8, F9 | D21 |
| 22 | Integrations | A7–A10, E6 | D22 |
| **Part E: Design, capstones and interview** | | | |
| 23 | The design method | The 9 steps, 12 anti-patterns, the 10-line review; `release_notes` grown version by version | review |
| 24 | Capstone A: the starter project | Explain each step of `support_desk`, then break and fix it, graded by its 58 checks | review |
| 25 | Capstone B: a new domain | A brief and a rubric; you design and build; a hidden model solution | transfer |
| 26 | Interview review | The question bank, model answers, the decision index, the limits to admit | all |
| 27 | Appendix: where the docs and the code disagree | Each case from section 9, with a cell that shows the real behavior | — |

**The running example.** A support-ticket triage project with 24 records, built from
nothing in 01 and grown one version per section. 24 records is above the 20 pairs that
`agac traces --stats` needs before it runs a test. Each version solves one problem and
shows the next one.

**The case study and the capstones.** Notebook 23 uses `examples/release_notes`, the
skills' own worked design. The research saw its real gaps fail (no `retry:` exits 3
under the chaos preset; its sink writes a file during a sandbox run), so each repair is
a real "before and after". Capstone A uses the shipped starter in the same domain as
the running example, so you can compare your design with the reference. Capstone B is a
new domain, to test transfer.

## 7. Running offline

| Mode | Used for |
|---|---|
| Sandbox mock (`--sandbox`) | Most notebooks: wiring, faults, guards, routes, loops, checks, batch |
| A real run on the `agac-provider` vendor | Output tables and `agac export` (a sandbox run writes no tables) |
| A small local model server, through `endpoints:` | Where an answer must follow the prompt's meaning: repair with hints, evaluation, tuning, golden accuracy |
| Local servers started by the notebook | The dashboard API, the MCP server, the review server (to verify) |

**To verify first** (risks to the plan): driving the human-review server over HTTP;
driving `agac mcp` over standard input; a `kind: mcp` action against a tiny local
server; a dashboard picture without your browser. If one does not work, its notebook
explains the feature with a recorded output, labelled as recorded.

## 8. The lesson template

Every notebook has the same parts, in this order:

1. **Header:** the questions it answers, the goals, the prerequisites, the time.
2. **Spaced review:** three questions on notebooks one to three back, answers hidden.
3. **Each section:**
   - the full text of the ask, and why the section exists;
   - the problem, shown failing first;
   - experiments, each with a number, a title, three lines (test, action, what to look at), a "predict first" box where useful, a result table with a reading line, and a line that says if a failure is the wanted result;
   - a decision record for each decision;
   - a check: a fill-in, a shuffled-block ordering, a multiple-choice question that explains every option, or a small change to try;
   - a "Say it in the interview" box: the problem, the cause, the solution, the limits.
4. **Key points**, written as answers to the header's questions.
5. **Retrieval quiz:** five to eight questions, answers hidden.
6. **My notes:** an empty cell for you.

Helper code lives in `course_helpers/` and is imported, so code cells stay short. The
mechanism each notebook teaches is never hidden.

## 9. Mistakes found in the sources

| # | Where | The problem |
|---|---|---|
| 1 | My own docs and messages (tune reference, tuning guide, skill reference, `tune/proposal.py`, `cli/tune.py`) | They say the sandbox mock's answers "do not depend on the prompt". The mock seeds its answers with the action name and the prompt text, so a new prompt gives other answers by chance |
| 2 | `agac-workflow-design` skill (3 files) | It says the mock answers at random, changing from run to run. The answers are the same for the same action and prompt |
| 3 | `installation.md:156` | It shows `v3.0.0`; the CLI prints `v5.1.0` |
| 4 | `guides/knowledge.md:591-597` | It names a step `reply_round_iter1__draft_reply__help`; the real step is `answer_card__help` |
| 5 | `guides/troubleshooting.md:324-326` | It says tool actions write no traces; they do, with vendor `tool` |
| 6 | `reference/cli/index.md:176` | It lists a `dependencies` drill-down for `inspect`; there is none |
| 7 | `guides/skills/index.md:174` | "the other four"; there are four skills in total |
| 8 | `reference/cli/run.md` | `--use-tools` is stored and never read |
| 9 | `guides/record-lifecycle.md:163-165` | It mixes up `on_exhausted: return_last` of `retry:` and of `expect:` |
| 10 | `guides/design-patterns.md` | Some "full" workflows lack `intent` or `context_scope`, and a copy is refused |
| 11 | `reference/validation/output-validation.md` | Its diagram says a schema mismatch fails the action. In v5.1.0 it fails only that record (disposition `failed`, reason `parse_error`, retry answers it again), and the warning says "the answer did not parse" for an answer that parsed but broke the schema |
| 12 | `reference/documentation-site.md:297` vs `:333` | The page contradicts itself about the server |
| 13 | `reference/configuration/index.md` vs `run-modes.md` | They disagree on Ollama batch |
| 14 | `reference/execution/artifacts.md:23` | It says failed renders go to `rendered_workflows/`; they go to `.agent-actions/cache/` |
| 15 | `guides/non-json-mode.md:321-327` | The page contradicts itself on validation |
| 16 | `reference/data-io/index.md`, `output-format.md` | The store's `run_label` table is missing |
| 17 | `agac retry --help` | `--label` mentions `--wait`, which `retry` does not have |
| 18 | `examples/README.md` | "Six workflows" (12 exist), `record_limit: 2` (none has it), `docs/flow.png` (none exists), `qwen3:8b` (examples use `gemma4:e2b`), and several wrong rows in the pattern index |
| 19 | `examples/release_notes` | Its sink writes `release/RELEASE_NOTES.md` into the project during a sandbox run |
| 20 | `examples/species_id_cards` README | A macOS-only `sed -i ''` command |
| 21 | `agac-agent-skills` rule 1 | It says the anchor must be in `observe`; preflight also accepts `passthrough` |
| 22 | `agent_actions/skills/ARCHITECTURE.md` | The file counts in its diagram are out of date |

Plus smaller ones: `expectations.md:71` ("seventeen small projects" is one project),
`reference/tools/index.md` ("return data" needs every namespace in the schema). Fixing
these is separate work, offered as separate PRs.

Writing the notebooks found 31 more cases (a–d and e1–e27). Notebook 27 checks all 55
against v5.1.0: 54 still hold, and case 13 (Ollama batch) is fixed.

## 10. Build order and checks

1. **Batch 1:** the environment, `course_helpers/`, the local model server, the run-all
   script, notebooks 00–02. You review the style before the rest.
2. **Batch 2:** 03–09. **Batch 3:** 10–16. **Batch 4:** 17–22. **Batch 5:** 23–27.
3. After each batch, every notebook runs top to bottom in a fresh kernel, and I look at
   every figure.
4. At the end: a full run, a check that every ask in sections 3 and 4 has an answer and
   every term is defined, then a report of what was checked, what was not, and the
   limits.
