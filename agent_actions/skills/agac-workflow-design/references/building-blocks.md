# Building Blocks

Every building block of an agent-actions workflow, in one place: what it does, when to use it, when not, and where its syntax is. The syntax pages are in the docs (`docs:` pointers) and in the `agac-agent-skills` skill.

## Steps

| Block | What it does | Use it when | Not when | Syntax |
|---|---|---|---|---|
| LLM action | Sends a prompt and the observed fields to a model, and stores the answer under its own name. Record granularity only | A step needs judgment, language or extraction from free text | Code can decide it. For judgment across records, pack them into one record with a file tool first | docs: `reference/configuration/index` |
| Schema | Declares the fields an action writes; `required: true` makes a field guaranteed | Always, for an LLM or tool action whose output a later step reads | A sink (`terminal: true`) or a check tool: they write no schema | docs: `reference/schemas/index` |
| Non-JSON mode | The model answers in plain text, stored under one `output_field` | The output is one free text and needs no structure | A later step reads more than one field | docs: `guides/non-json-mode` |
| Record tool | `kind: tool`: a Python function gets one record and returns its fields | A lookup, a transform, a join of fields, a limit, a format | The step must read meaning | docs: `guides/custom-tools` |
| File tool | `kind: tool`, `granularity: file`: a function gets all the records of one input file | Deduplicate, rank, split one record into many (`FileUDFResult`), merge records | Each record can be done alone | docs: `reference/execution/granularity` |
| Check tool | `impl: agac.check_distinct`, `agac.check_distribution` or `agac.check_length_spread` at file granularity: measures one field across the records | Outputs must vary, no value may take over, lengths must not spread | The rule is about one record: use `expect:` | docs: `reference/tools/index` |
| Sink | A tool with `terminal: true`: an export or a message; records pass on unchanged | The last step writes to a file, a queue or another system | A later action must read its output | docs: `reference/tools/index` |
| MCP action | `kind: mcp`: calls one tool of an MCP server for each record | An outside system already offers the call as an MCP tool | You need logic around the call: write a tool | docs: `reference/configuration/mcp-servers` |
| HITL action | `kind: hitl`: a person approves or rejects the records of a file, with a comment, in a browser UI on localhost while the run waits (`timeout` at most 3600 seconds) | A decision no rule or judge can make, or one a person must own, during the run | The decision can be a rule, or the reviewer answers later: keep the decisions as data a later run reads | docs: `guides/human-in-the-loop` |

## Context

| Block | What it does | Use it when | Not when | Syntax |
|---|---|---|---|---|
| `observe` | Sends named upstream fields to the action, and makes the action read them | Always: each field the prompt or tool reads | Only to guard on it: a guard reads any upstream field | docs: `reference/context/context-scope` |
| `passthrough` | Carries a field on the bus without sending it to the model | A later step needs a field this action does not | — | docs: `reference/context/context-scope` |
| `drop` | Hides a field from this action's model | A wildcard observe would send a field the action must not see | — | docs: `reference/context/context-scope` |
| Seed data | Reference data for every record, from `seed_data/`: declared under `context_scope.seed`, read as `{{ seed.key }}` | A policy, a list of values, a style guide that is the same for every record | It is large and only a part fits each record: retrieve it | docs: `reference/context/seed-data` |
| Retrieval | `context_scope.retrieve`: searches a knowledge base, or the records of an earlier action, for each record | The answer must come from a large reference, or from similar records | The reference is small: seed data is simpler | docs: `guides/knowledge`; patterns: [retrieval-patterns.md](retrieval-patterns.md) |
| Prompt store | Prompts in `prompt_store/<workflow>.md`, named `$workflow.Prompt` | Always, for prompts longer than a line | — | docs: `reference/prompts/prompt-store` |
| Templates | Jinja macros that render parts of the workflow file | Many actions share a long block of configuration | A branch fits better: it shares actions, not lines | docs: `reference/configuration/templates` |

## Control flow

| Block | What it does | Use it when | Not when | Syntax |
|---|---|---|---|---|
| `dependencies` | Makes an action run after another and read it | Always: each action an action reads | — | docs: `reference/configuration/index` |
| Guard, `on_false: skip` | The action is not run for the record; it writes null, and the record goes on. A later action observes its fields as optional (`action.field?`) | A step applies to some records only | Downstream cannot handle a null: then filter or route | docs: `reference/execution/guards` |
| Guard, `on_false: filter` | The record stops here | A record that fails the condition has no further use | A later step must gather every record | docs: `reference/execution/guards` |
| `- route:` and `- join:` | Each record enters one branch by the value of a string field; a join gathers the branches under one name | Records need different handling by type, and the paths meet again | Some steps apply to some records, with one path: a guard is enough | docs: `reference/configuration/routes` |
| Branch and `- include:` | A group of actions written once in `branches/<name>.yml`, used in several places (`as:` for each copy) | The same steps appear more than once | They appear once | docs: `reference/configuration/branches` |
| `- loop:` | Runs a branch again for a record until a check passes, at most `max_iterations` (1 to 10), with the last verdict as `feedback` | A later step finds the fault, and the steps before it must run again with that finding | The action's own rules decide: an `expect:` repair is lighter | docs: `reference/configuration/loops` |
| Versions | `versions:` runs one action several times in parallel; a merge action (`version_consumption`) reads them all | Independent attempts: diversity, a vote, a pool of candidates | Each attempt must see the last: a loop | docs: `reference/execution/versions` |

## Checks

| Block | What it does | Use it when | Not when | Syntax |
|---|---|---|---|---|
| `expect:` code rules | Rules on one record's fields of the action's own output: `not_null`, `accepted_values`, `matches_regex`, `word_count_between`, `no_forbidden_phrases` and others | Code can decide the rule from the output alone | The rule is across records: a check tool | `agac-expectations`; docs: `reference/validation/expectations` |
| `llm_judge` rule | A model call decides a rule that code cannot, with votes; `context:` adds fields of upstream actions (not `source`) | Only a reader can see the fault | Code can decide it: it costs one call for each vote, record and round | `agac-expectations` |
| `repair: auto` | Asks the action again, with the failed rules as feedback | An LLM action's output can fail its own rules and a new attempt may pass | A tool action, or file granularity: both are refused | `agac-expectations` |
| `structural:` | What a reply that does not fit the schema does | The model often breaks the shape | — | docs: `reference/validation/output-validation` |
| Blind verifiers | Several verifiers answer from the source alone; a tool compares them with a reference they never see | A grader that sees the expected value would agree with it | A rule or one judge can decide | [blind-verification.md](blind-verification.md) |
| `retry` | Sends a request again after a rate limit, a timeout or a network error | Always, for a real run | It is not a quality check: use `expect:` for that | docs: `reference/execution/retry` |

## Data in and out

| Block | What it does | Use it when | Not when | Syntax |
|---|---|---|---|---|
| Local data source | Reads records from files in `agent_io/staging/` (JSON, CSV and others) | The input is files | — | docs: `reference/data-io/input-formats` |
| Database data source | `data_source: {type: database, connection:, sql:}` reads rows from a database, as a snapshot | The input lives in a database | — | docs: `reference/data-io/databases` |
| `outputs:` | Writes an action's results to a database table when the run completes every action; a filtered record writes no row, and a sandbox or sampled run writes no table | The outcome is rows in a table | The outcome is a file: a sink, or `agent_io/target/` | docs: `reference/data-io/databases` |
| Chunking | Splits a large text document (`.txt`, `.md`, `.html`, `.pdf`, `.docx`), or one long field of a record, into parts that fit a prompt | One input is too large for one prompt | The records are small rows: they are not chunked | docs: `reference/data-io/chunking` |

## Cost and scale

| Block | What it does | Use it when | Not when | Syntax |
|---|---|---|---|---|
| `run_mode: batch` | Sends the requests as a provider batch: cheaper, done in hours | Large runs that can wait | The answer is needed now, or while you build | docs: `reference/execution/run-modes` |
| `record_limit` | Stops each file after N records, at any action | Testing a design on a few records | — | docs: `reference/configuration/index` |
| Prompt caching | `enable_prompt_caching: true` (Anthropic) and `{% cache_point %}` mark the shared start of a prompt | Many records send the same long text | Each prompt is different from the start | docs: `reference/prompts/prompt-caching` |
| `on_empty` | What an empty answer does: `warn`, `error` or `skip` | An empty answer must stop the run, or must be skipped quietly | — | docs: `reference/configuration/defaults` |
| Vendor settings | `vendors:` in `agent_actions.yml` gives the actions of one vendor their `api_key`, `base_url` and `vendor_params`; it wins over `defaults:` | One vendor needs a key with another name, its own server or its own request parameters | The usual variable of the vendor holds the key: write nothing. Only one action differs: write it on the action | docs: `reference/configuration/vendors` |
| Generation settings | `temperature`, `max_tokens`, `top_p`, `top_k`, `seed`, `stop`, `frequency_penalty` and `presence_penalty` mean the same on every vendor; preflight warns of one that the vendor or the model does not take | An extraction needs the same answer again (`seed`, a low `temperature`); a long answer needs more room (`max_tokens`) | The setting exists at one vendor only: `vendor_params` | docs: `reference/configuration/index` |
| `reasoning` | How much the model thinks before it answers: `off`, `low`, `medium`, `high` or `max`, for every vendor; preflight refuses a level that the model does not have | One action must weigh facts or calculate, and the actions beside it only copy, label or write: give each its own level | The model has no level, or the level of its default is right: write nothing | docs: `reference/configuration/index` |
| Endpoints | A model behind your own URL that answers OpenAI chat completions with structured output, declared once in `agent_actions.yml` | You run your own model server | A built-in vendor fits | docs: `reference/configuration/endpoints` |

## Test and compare

| Block | What it does | Use it when | Not when | Syntax |
|---|---|---|---|---|
| Sandbox run | `agac run --sandbox`: an offline mock answers every LLM action, at no cost | After each change to the wiring | You need to judge quality: the mock answers at random | docs: `guides/sandbox` |
| Scenario | `sandbox.yml`: errors, broken rules and stubs for the mock | Test retry, repair and failure paths offline | — | docs: `reference/cli/sandbox` |
| `sandbox_expected.yml` | The exit code, counts and statuses that `agac sandbox check` asserts | Pin what the wiring must produce, for CI | — | docs: `reference/cli/sandbox` |
| Run labels | `agac run --label <name>` names a run's traces | Before and after each change you want to compare | — | docs: `reference/cli/traces` |
| `--diff --stats` | `agac traces -A <action> --diff A B --stats`: tests each field, rule and the answer between two runs | A prompt, model or rule change must prove itself | Fewer than 20 pairs: it shows effects with no test | docs: `reference/cli/traces` |
| `compare:` and `@compare_metric` | Per-action settings of the comparison, and metrics of your own | The default metrics miss what matters, or CI needs a gate | — | docs: `reference/cli/traces` |
| Compare runs view | The same comparison in `agac docs`, with the changed records of each metric | You want to read the comparison and its records in a browser | — | docs: `reference/cli/utilities` |
