# The seven author agents

They ran in parallel, each with its own notebooks and files. Each read `02_author_brief.md` first.

> The prompts are copied word for word from the session. Paths under `/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/` were a temporary folder of that session: `course_swarm_brief.md` there is `prompts/02_author_brief.md` here, and `tools/dump.py` printed a notebook's outputs.

## Write notebooks 03-05

````text
You are a notebook author for the agac course. First read your brief completely:
/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/course_swarm_brief.md
Then read STYLE.md, PLAN.md and the model notebooks it names. Follow them exactly.

Your notebooks (write, build, check and fix each until `tools/check_course.py NN` prints OK):

1. `src/03_records_and_store.md`: "Records and the store". You need: 02.
   - Asks: B9 Input formats and staging checks (offline partly: text splitting may need a download; use the `chars` and `markdown` split methods); B11 `chunk_config` and split methods; J1 The store, `.agent_status.json`, resume; J2 Dispositions and `agac dispositions`; J5 Record states, history and lineage.
   - Decisions: D4 "Why a stable record id, an append-only record, and a durable SQLite store?"; D5 "Why does each record keep its own outcome, so one failure does not stop the run?"
   - Hints: notebook 01 showed that `source_guid` comes from the content and that a failed record stays with `_state: failed`. Show what the store holds (tables; read with `agac records`, not sqlite3, as `agac records --help` says the store is compressed — check it). Show resume after a run that stopped (find a reliable way to stop a run part-way, for example a scenario fault or a record limit, and verify what resume means in the code). Show `_state_history` and `lineage` of a record across two actions (the `data_flow` stage has three actions).

2. `src/04_data_flow.md`: "Data flow between actions". You need: 02, 03.
   - Asks: B2 The DAG, levels, `-e auto/parallel/sequential`, `--concurrency-limit`; B3 `{{ action.field }}` references and their preflight check; B4 `context_scope`: `observe`, `passthrough`, `drop` (required); B6 `context_block: auto/all/none`; B8 Seed data and `select_by`.
   - Decision: D3 "Why must every action declare its context, and why check it before the run?"
   - Hints: this notebook ends at the shared stage `data_flow` (see `course_helpers/running_example.py`): `classify` and `summarize` run in parallel, `draft_reply` reads both plus seed data `policy.yml`. Planned failure: `draft_reply` without `dependencies: [classify, summarize]` is refused with exit 1 (read the real message). Show a wrong reference (`{{ clasify.category }}`) refused before any call. Notebook 02 showed the context block with `prompt_debug`.

3. `src/05_guards_routes_joins.md`: "Guards, routes and joins". You need: 04.
   - Asks: B5 Optional observe (`a.f?`, `optional` with `default`); D1 Guards: `skip`, `filter`, `warn`, UDF guards, timeouts; D3 `- route:` and `- join:`; `sent_elsewhere`. (Here D1 and D3 are feature ids of area D "Control flow", not decisions.)
   - Decisions: D6 "Why guards, and why `filter` and `skip` as two different defaults?"; D7 "Why a router and a join instead of parallel guards?"
   - Hints: the running example: spam tickets (T-04, T-11, T-19 are spam in `running_example.gold()`) should get no reply. Known trap: a bare-string guard is accepted (check what it does). Show `guard_skipped`, `filtered` and `sent_elsewhere` in `agac dispositions`. Because the mock's categories are fake, decide what the guard reads so the counts are meaningful (for example a field from the input, or pin values with a scenario; check `pin` in the sandbox docs).

Your helper modules are `course_helpers/extra/nb03.py`, `nb04.py`, `nb05.py`; your glossary files `glossary/03.yml`, `04.yml`, `05.yml`. Work in `work/_scratch_03` (etc.) for exploration. Do not commit or push. End with the report described in section 7 of the brief.
````

## Write notebooks 06-09

````text
You are a notebook author for the agac course. First read your brief completely:
/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/course_swarm_brief.md
Then read STYLE.md, PLAN.md and the model notebooks it names. Follow them exactly.

Your notebooks (write, build, check and fix each until `tools/check_course.py NN` prints OK):

1. `src/06_tools.md`: "Tools". You need: 04, 05.
   - Asks: E1 Record tools: `kind: tool`, `impl`, `@udf_tool`; E2 FILE tools, `FileUDFResult`, `source_index`, lineage; E3 `args:` and `terminal: true` sinks; E4 Check tools: `agac.check_distinct`, `check_distribution`, `check_length_spread`; E5 `list-udfs`, `validate-udfs`, the DAG-fit preflight; E7 `is_sandbox_run()`.
   - Decision: D8 "Why let code decide what code can decide, and why two tool granularities?"
   - Hints: in the running example, code can decide the team (from `policy.yml` teams and the category) and the first-reply deadline (from the tier); a model should not. Start from `running_example.stage("data_flow", ...)`. Tools go in `tools/triage/*.py` (check `tool_path`). A sink that writes a file must not write during a sandbox run: show `is_sandbox_run()`. Show a tool that breaks the DAG-fit preflight.

2. `src/07_expectations.md`: "Expectations". You need: 06.
   - Asks: F1 `expect:`: repair, `structural`, `max_iterations`, `on_exhausted`; F2 The rule types, `severity`, `row_condition`, `hint`; F4 Rules in schema files and suites; `agac expect list/report`; F6 The validation layers; schema-echo detection.
   - Decision: D9 "Why rules on outputs, repair with hints, and calibration before a rule may block?"
   - Hints: a reply over `max_words` (90, from `policy.yml`) is the natural rule. Repair sends a hint back to the model: the mock does not follow a hint, so use `StubModel` (an answer function that reads the hint in the repair prompt) to show a real repair, and the mock to show `on_exhausted`. Show the layers in order (parse, schema, rules).

3. `src/08_judges_custom_checks.md`: "Judges and your own checks". You need: 07.
   - Asks: F3 `llm_judge`: `votes`, `model`, `context`, budget, judge batches (offline partly: seeded verdicts); F5 `@expectation_check`: your own rule type; D6 Fix only the failed records: repair, a guarded fix action, or a loop (D6 here is a feature id of area D, not a decision). Also golden records (a check against `running_example.gold()`).
   - Decision: D10 "Why judges with votes and budgets, and never an action that grades itself?"
   - Hints: a judge's verdict must follow the reply's meaning to be worth teaching: use `StubModel` for the judge where needed, and say which parts use the mock.

4. `src/09_checkpoint.md`: "Checkpoint project". You need: 02–08.
   - No new asks; a review notebook. A new small task (a domain other than tickets, for example sorting short product reviews), with a faded scaffold: the learner fills in marked gaps in the YAML and the prompt, and `agac sandbox check` with a `sandbox_expected.yml` grades the result. It must run from top to bottom: keep the learner's answers in variables that default to `None`, and fall back to a model solution (in `course_helpers/extra/nb09.py`) when they are `None`, printing clearly which one ran. Include a rubric table and hidden solutions.

Your helper modules are `course_helpers/extra/nb06.py` … `nb09.py`; your glossary files `glossary/06.yml` … `09.yml`. Work in `work/_scratch_06` (etc.) for exploration. Do not commit or push. End with the report described in section 7 of the brief.
````

## Write notebooks 10-13

````text
You are a notebook author for the agac course. First read your brief completely:
/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/course_swarm_brief.md
Then read STYLE.md, PLAN.md and the model notebooks it names. Follow them exactly.

Your notebooks (write, build, check and fix each until `tools/check_course.py NN` prints OK):

1. `src/10_failures_retry.md`: "Failures and retry". You need: 03, 07.
   - Asks: G1 `retry:` (off until the block exists); G7 `agac retry` and its options; G10 `failure_limit`; G11 Exit codes and the run lock.
   - Decision: D11 "Why keep retry apart from repair, and why is retry off by default?"
   - Hints: notebook 01 already showed a rate-limit run (exit 3, 15/9) and `agac retry`. Go deeper: the in-run `retry:` block with backoff against the same scenario (count attempts from traces or logs), which error kinds are retried, `exhausted`, the options of `agac retry` (`--help`; note PLAN.md section 9 item 17 about `--label` and `--wait`), `failure_limit` stopping a run, and the run lock (start two runs of one workflow at the same time and show the second refused; verify the exit code).

2. `src/11_edits_reruns_resume.md`: "Edits, reruns and resume". You need: 10.
   - Asks: G6 An edit re-runs nothing; `--rerun`, `--where`, `--records`, `--dry-run`; G8 `--fresh`, `agac clean` (and the staging trap); G9 Record and file limits.
   - Decision: D12 "Why does an edit re-run nothing, and why must a rerun be named?"
   - Hints: notebook 01 says "one step cannot run again alone" is shown here: change the prompt of `draft_reply` only and re-run only it (and what happens downstream). Known trap: `agac clean --all` deletes `staging/` (show it on a copy, and how to protect the input). `record_limit` and `AGAC_RECORD_LIMIT`.

3. `src/12_sandbox_testing.md`: "The sandbox as a test harness". You need: 11.
   - Asks: H2 Scenarios: faults, `break_rules`, `pin`, `stub`, `records`, `batch`, presets; H3 `agac sandbox check` and `sandbox_expected.yml`.
   - Decision: D13 "Why a mock vendor with scenarios, and outcomes checked as tests?"
   - Hints: compare with pytest (fixtures, assertions, a test suite in CI). Write a `sandbox_expected.yml` for the ticket project, make it fail on purpose, read the failure, fix it. The presets `happy` and `chaos`. Per-workflow files `sandbox.{workflow}.yml` and `sandbox_expected.{workflow}.yml`.

4. `src/13_run_modes_scale_cost.md`: "Run modes, scale and cost". You need: 12.
   - Asks: G2 `on_empty`, `request_timeout`, `context_window`, concurrency knobs; G3 `run_mode: batch`, `--wait`, exit 4; G4 Batch recovery: missing records, then repairs, then judge batches; G5 `agac batch status/retrieve` (read only: no `--sandbox`; explain without running, labelled **Not tested here:**); C6 Prompt caching (`enable_prompt_caching`, `{% cache_point %}`; offline partly: warnings only); C7 Vendors and model fields, `agac-provider`; C8 `endpoints:` for your own OpenAI-compatible server (use `StubModel`); C9 `--model ACTION=MODEL` for one run; J6 `agac usage` and `prices:` (0 tokens in a sandbox: use `StubModel` answers with a `usage` block if it reports tokens — check `course_helpers/stub_model.py`; if it does not, write your own small server in `extra/nb13.py`).
   - Decision: D14 "Why batch and online modes, and recovery in phases?"
   - Hints: nine asks, so group them into at most four sections (for example: model choice, batch, limits and timeouts, cost), but give each ask its own `📌 Ask` box. Batch in the sandbox: check the `batch` scenario section.

Your helper modules are `course_helpers/extra/nb10.py` … `nb13.py`; your glossary files `glossary/10.yml` … `13.yml`. Work in `work/_scratch_10` (etc.) for exploration. Do not commit or push. End with the report described in section 7 of the brief.
````

## Write notebooks 14-17

````text
You are a notebook author for the agac course. First read your brief completely:
/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/course_swarm_brief.md
Then read STYLE.md, PLAN.md and the model notebooks it names. Follow them exactly.

Your notebooks (write, build, check and fix each until `tools/check_course.py NN` prints OK):

1. `src/14_versions_voting.md`: "Versions and voting". You need: 04, 07.
   - Asks: B7 Fan-in and its pairing rules; D2 Versions and `version_consumption: merge` (D2 here is a feature id of area D "Control flow", not a decision). Also blind verification (a check action that does not see the answer it verifies was produced by which version).
   - Decision: D15 "Why versions for fan-out, and a vote in code?"
   - Hints: three versions of `classify` and a vote in a tool action (code, not a model) is the natural example. The mock seeds its answers with the action name, so sibling versions answer differently (see `agent_actions/llm/providers/agac/client.py`, the comment at `seed_key`). Known crash case from the UAT list: version-merge when all versions are filtered (check if v5.1.0 still fails, and show it only if it is real).

2. `src/15_branches_includes_loops.md`: "Branches, includes and loops". You need: 05, 14.
   - Asks: D4 Branch files and `- include:` (`as`, `inputs`, `override`, `remove`); D5 `- loop:` (`until`, `feedback`, `max_iterations`); A5 Jinja in workflow files: `templates/` macros, `env()`, rendered workflows.
   - Decision: D16 "Why branches and loops unrolled into a static graph?"
   - Hints: show the rendered workflow in `artefact/rendered_workflows/` and how a loop becomes a fixed number of actions (`agac inspect`). PLAN.md section 9 item 14 says failed renders go to `.agent-actions/cache/`, not `rendered_workflows/`; verify. The sandbox starter (`agac init X --template sandbox`) has a branch file `branches/reply_round.yml` you can study.

3. `src/16_dynamic_prompts_text_mode.md`: "Dynamic prompts and text mode". You need: 04.
   - Asks: C2 Prompt Jinja: filters, `load_prompt`, macros; C4 Non-JSON mode (`json_mode: false`, `output_field`); C5 `dispatch_task`: Python picks the prompt or the schema per record.
   - No decision record (PLAN.md says "—"), but still explain the trade-offs. PLAN.md section 9 item 15: the non-JSON page contradicts itself on validation; show what the code does.

4. `src/17_knowledge_retrieval.md`: "Knowledge and retrieval". You need: 04.
   - Asks: I1 `knowledge:` bases, `keyword` and `fuzzy` indexes; I2 `context_scope.retrieve` entries; the `<action>__<entry>` step; I3 `from: <action>`: search an earlier action's records; I4 `agac knowledge list/build/search`.
   - Decision: D17 "Why local keyword and fuzzy indexes, and retrieval as its own step?"
   - Hints: give the ticket project a small help centre (the sandbox starter has `knowledge/help_center/*.md`; you may copy those files into your work folder). PLAN.md section 9 item 4: `guides/knowledge.md:591-597` names the step wrongly; show the real step name. Built indexes go in `.agac/knowledge/{base}/`.

Your helper modules are `course_helpers/extra/nb14.py` … `nb17.py`; your glossary files `glossary/14.yml` … `17.yml`. Work in `work/_scratch_14` (etc.) for exploration. Do not commit or push. End with the report described in section 7 of the brief.
````

## Write notebooks 18-20

````text
You are a notebook author for the agac course. First read your brief completely:
/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/course_swarm_brief.md
Then read STYLE.md, PLAN.md and the model notebooks it names. Follow them exactly.

Your notebooks (write, build, check and fix each until `tools/check_course.py NN` prints OK):

1. `src/18_databases_outputs.md`: "Databases and outputs". You need: 03, 06.
   - Asks: B10 `data_source`: local, api, database; `--refresh-input` (offline partly: use a local SQLite database as the source; an `api` source can use a tiny local HTTP server on port 0, or be explained as **Not tested here:**); J8 `connections:`, `outputs:` and `agac export` (offline with a real run on `agac-provider`, because a sandbox run writes no output tables).
   - Decision: D18 "Why a database snapshot, three output modes, and no tables from a sandbox run?"
   - Hints: show that the same `outputs:` block writes nothing in a sandbox run and writes tables in a real run on the mock vendor. `examples/ticket_triage_warehouse` uses a database (it needs `python seed_warehouse.py` first; copy it into `work/` before you run it). PLAN.md section 9 item 16: the store's `run_label` table is missing from the data-io docs.

2. `src/19_human_review.md`: "Human review". You need: 05, 07.
   - Asks: F7 `kind: hitl`: human review (offline partly: auto-approve; driving the review server over HTTP is to be verified).
   - Decision: D19 "Why is human review a step in the graph, with decisions kept as data?"
   - Hints: try to drive the review server over HTTP from the notebook (start it on a free port, approve some records and reject others with plain HTTP calls, stop it). If that does not work reliably, use the documented offline way and say exactly what was not tested. Show where the decisions are stored and how a rejected record flows on. The UAT history mentions HITL GET auth and review overwrite conflicts: check what v5.1.0 does only if it fits the lesson.

3. `src/20_observability.md`: "Observability". You need: 03, 10.
   - Asks: A6 Logging: `--debug`, `-v`, `-q`, `logging:`, `events.json`, `errors.json`; J3 Traces, labels, `--diff`, `--stats`, `compare:`, `@compare_metric`; J7 The dashboard: `agac docs`.
   - Decision: D20 "Why a trace for every call, labelled runs, and a statistical comparison?"
   - Hints: `agac traces --stats` needs at least 20 pairs (24 tickets is enough). `agac traces` has no `--limit` (it suggests `--list`). PLAN.md section 9 item 5: the troubleshooting guide says tool actions write no traces; they do, with vendor `tool`. For the dashboard (`agac docs`), generate or serve it and read its data without a browser (for example its JSON API with HTTP calls, or a Playwright screenshot: Chromium and Playwright are installed and `require('playwright')` works from Node, or use Python if available); embed any picture in the notebook.

Your helper modules are `course_helpers/extra/nb18.py` … `nb20.py`; your glossary files `glossary/18.yml` … `20.yml`. Work in `work/_scratch_18` (etc.) for exploration. Do not commit or push. End with the report described in section 7 of the brief.
````

## Write notebooks 21, 22, 27

````text
You are a notebook author for the agac course. First read your brief completely:
/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/course_swarm_brief.md
Then read STYLE.md, PLAN.md and the model notebooks it names. Follow them exactly.

Your notebooks (write, build, check and fix each until `tools/check_course.py NN` prints OK):

1. `src/21_evaluation_tuning.md`: "Evaluation and prompt tuning". You need: 08, 20.
   - Asks: F8 Prompt evaluation: versions × models (offline with a local server); F9 `agac tune` (offline with a local server).
   - Decision: D21 "Why tune from failures, decide on held-back records, and accept only through the CLI?"
   - Hints: scores mean something only if the model follows the prompt, so use `StubModel` with an answer function whose quality depends on the prompt text (for example, it gets the urgency right only when the prompt defines "high"). Read `docs.agent-actions/docs/reference/cli/tune.md`, `docs/guides/prompt-tuning.md` and the code in `agent_actions/tune/`. Generated files go in `agent_io/tune/{action}/` (`agent_io/sandbox/tune/{action}/` in a sandbox tuning). PLAN.md section 9 item 1: these tune docs say the mock's answers "do not depend on the prompt"; that is wrong (the mock seeds with the action name and the prompt text); show it.

2. `src/22_integrations.md`: "Integrations". You need: 02.
   - Asks: A7 Editor: `agac-lsp`, the VS Code extension (outside a notebook: you may drive `agac-lsp` over standard input with a few JSON-RPC messages if that works reliably; otherwise explain and label **Not tested here:**); A8 Skills and the Claude Code plugin (read `agent_actions/skills/`; PLAN.md section 9 items 2, 7, 21, 22); A9 `agac mcp`: the MCP server for AI assistants (drive it over standard input with JSON-RPC: initialize, tools/list, one tool call; verify first); A10 The stability policy (`docs.agent-actions/docs/reference/stability.md`); E6 `kind: mcp` actions and `mcp_servers:` (sandbox mock first; then, if it works, a tiny local MCP server written in Python in `extra/nb22.py`).
   - Decision: D22 "Why expose agac to assistants (MCP, skills) and publish a stability policy?"

3. `src/27_appendix_docs_vs_code.md`: "Appendix: where the docs and the code disagree". You need: 02.
   - No asks. One section per case of PLAN.md section 9 (22 cases, plus the smaller ones under the table), each with: what the docs say (path and line), a cell that shows what the code really does (a run, or a short quote of the code with its file and line when a run is not possible), and why it matters. Number the cases as in PLAN.md. Re-check every case against the installed v5.1.0: if a case is no longer true, say so plainly. Add these cases found while writing notebooks 01 and 02: (a) the schema-mismatch warning says "the answer did not parse" for an answer that parsed but broke the schema (notebook 01, Experiment 1.6); (b) `agac schema` lists observed fields by name under "Output"; (c) `agent_actions.yml` ignores unknown keys silently while the workflow file refuses them; (d) the mock's answer also depends on the attempt number, so a retry's answer can differ (client.py `contract.generate(schema, attempt)`). Leave a clearly marked final section "Cases found by the other notebooks" with one placeholder sentence; the course lead will add those cases. End with a summary table: case, docs path, status (still true / fixed), notebook that meets it.

Your helper modules are `course_helpers/extra/nb21.py`, `nb22.py`, `nb27.py`; your glossary files `glossary/21.yml`, `22.yml`, `27.yml`. Work in `work/_scratch_21` (etc.) for exploration. Do not commit or push. End with the report described in section 7 of the brief.
````

## Write notebooks 23-25

````text
You are a notebook author for the agac course. First read your brief completely:
/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/course_swarm_brief.md
Then read STYLE.md, PLAN.md and the model notebooks it names. Follow them exactly.

Your notebooks (write, build, check and fix each until `tools/check_course.py NN` prints OK):

1. `src/23_design_method.md`: "The design method". You need: 02–15.
   - No new feature asks; a review notebook. Teach the skills' design method: the 9 steps, the 12 anti-patterns and the 10-line review (find them in `/home/user/agent-actions/agent_actions/skills/`, especially the workflow-design skill and its references; count them yourself and use the real numbers and names). Use `examples/release_notes` (copy it into `work/23_design_method/` before you run anything) as a case study grown version by version: each version fixes one real gap and shows the next one. Known real gaps: it has no `retry:`, so the `chaos` preset gives exit 3; its sink writes `release/RELEASE_NOTES.md` into the project during a sandbox run (show both failing first, then the repair, as a before and after). PLAN.md section 9 items 2 and 21 are mistakes in the skills (the skill says the mock answers at random; rule 1 says the anchor must be in `observe`, but preflight also accepts `passthrough`): verify and note them.

2. `src/24_capstone_support_desk.md`: "Capstone A: the starter project". You need: 02–22 (it can be taken after 13 with forward pointers).
   - Ask: H4 The sandbox starter project (`agac init X --template sandbox`, workflow `support_desk`).
   - Explain each action of `support_desk` and which earlier notebook teaches its feature (a table and a diagram). Then break it in 3–4 realistic ways (one at a time: a wrong reference, a dropped dependency, a guard that filters everything, a scenario fault without retry...), let `agac sandbox check` (58 expectations, about 6 s) show what breaks, and fix it. Learner tasks with hidden answers. Compare its design with the ticket project of the course.

3. `src/25_capstone_new_domain.md`: "Capstone B: a new domain". You need: 23.
   - A brief in a new domain (not support tickets; for example screening job applications or checking expense claims), a rubric (what a good design has, tied to the decisions D1–D22 and the anti-patterns), and steps for the learner to design and build it. A hidden model solution that the notebook builds and runs so it runs top to bottom (learner answers in variables defaulting to `None`, falling back to the model solution in `course_helpers/extra/nb25.py`, printing which one ran), graded by `agac sandbox check` with a `sandbox_expected.yml` you write. Include a design review of the model solution against the rubric.

Your helper modules are `course_helpers/extra/nb23.py`, `nb24.py`, `nb25.py`; your glossary files `glossary/23.yml`, `24.yml`, `25.yml`. Work in `work/_scratch_23` (etc.) for exploration. Do not commit or push. End with the report described in section 7 of the brief.
````

