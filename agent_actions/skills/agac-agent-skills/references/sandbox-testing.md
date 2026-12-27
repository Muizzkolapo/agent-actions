# Sandbox testing

`agac run --sandbox` runs a workflow end to end with no model call, no API key and no
cost. The offline mock `agac-provider` answers each LLM action in seconds. You do not edit
the workflow. A sandbox run never mixes its output with the output of a real run.

Full reference, with the table of each scenario key: `docs.agent-actions/docs/guides/sandbox.md`.

## When to use it

Use a sandbox run to test the wiring of a workflow before you pay for a real model:
the DAG, guards, `context_scope`, versions, loops, routers, batch actions, retry, repair
and HITL actions. Run it again after each change to the workflow.

A sandbox run does not test the prompts or the quality of the answers. The mock answers
with generated values.

## Commands

All commands run from the project root.

```bash
agac run -w {workflow} -u tools --sandbox                       # sandbox.{workflow}.yml, else sandbox.yml, else happy
agac run -w {workflow} -u tools --sandbox --fresh               # clear the sandbox output first
agac run -w {workflow} -u tools --sandbox --scenario chaos      # a preset, or a file path
agac run -w {workflow} -u tools --sandbox --wait                # batch actions: run every pass
agac retry -w {workflow} --sandbox                              # retry the failed sandbox records
agac inspect -w {workflow} -u tools --sandbox action {action}   # the action as the sandbox runs it
agac sandbox check -w {workflow} -u tools                       # run --sandbox --fresh --abandon-in-flight --wait, compare with sandbox_expected.yml
agac init my_sandbox --template sandbox                         # a starter project that uses each feature once
```

Through the MCP server (`agac mcp`), `run_workflow`, `retry_workflow`, `inspect_workflow` and `sandbox_check` do the same. They run in the sandbox by default.

## What is mocked and what is real

| Part | In a sandbox run |
|------|------------------|
| LLM action | The mock answers. The answer meets the schema and the deterministic `expect:` rules. An output field copies the upstream field of the same name when observe names that field exactly (not with a wildcard; under `context_block: auto`, not a field the prompt prints). The same input gets the same answer in each run |
| `llm_judge` rule | The judge passes, unless the scenario sets `judge.pass_rate` |
| Tool action | Runs its own code. A tool that the scenario stubs does not run: the mock builds its output from its schema. A stubbed terminal tool runs nothing and passes its records on. agac moves only its own output: a tool that writes its own file checks `agent_actions.is_sandbox_run()` and writes elsewhere when it is `True` |
| HITL action | Approves each record. No review UI opens |
| Guards, context scope, dispositions, store | Real |
| Output | `agent_io/sandbox/` and `agent_io/store/{workflow}.sandbox.db` |
| Run lock | Shared with real runs. A sandbox run and a real run of one workflow cannot run at the same time |

A sandbox run does not wait for backoff or `Retry-After`. Without `--poll`, `--wait` does
not wait between two passes, except when the scenario sets `batch.complete_after_seconds`:
then it waits that time, at most 1 second. A `--poll` that you give is used. A workflow with
`outputs:` writes no database table in a sandbox run.

## The scenario file

A scenario makes the mock fail, change or delay calls on purpose. Put it in
`sandbox.{workflow}.yml` or `sandbox.yml` at the project root, or give `--scenario <path>`
to `run`, `retry`, `inspect` or `sandbox check`. A relative `<path>` is from the current
directory. `--scenario happy` and `--scenario chaos` always mean the preset, also when a
file of that name exists. The `agac batch` commands have no `--sandbox`. A sandbox run of
`{workflow}` reads `sandbox.{workflow}.yml` when it exists, else `sandbox.yml`, else the
`happy` preset. A real run does not read it.
Each decision is per record and repeats run to run.

The names in a scenario are checked strictly against the workflow that runs: a name of
another workflow's action stops the command. In a project with more than one workflow, put
each workflow's scenario in its own `sandbox.{workflow}.yml`.

```yaml
seed: 7                                   # another seed makes other decisions
defaults:                                 # every LLM action
  errors: {rate: 0.1, kinds: [rate_limit, timeout], heal_on_attempt: 2}
actions:
  extract:
    break_rules: {rules: [matches_regex], rate: 1.0, heal_on_attempt: 2}
    latency_ms: [20, 120]                 # online only
  score:                                  # the base name of a version group
    judge: {pass_rate: 0.5}
  classify:
    pin: {label: urgent}                  # a fixed value for a schema field
  search_catalog:                         # a tool action that calls a service
    stub: true                            # its code does not run
records:
  - match: {source.page_id: p3}           # a dotted path into the record's input
    actions:
      extract: {error: refusal}           # this record fails each attempt
batch:
  polls_until_complete: 1                 # status checks that report in progress
  drop_rate: 0.1                          # results left out of the first batch
  fail: [summarize]                       # actions whose batch fails
  expire: {classify: 0.5}                 # the first batch expires with this share answered
```

- `errors` kinds: `rate_limit`, `timeout`, `server_error`, `refusal`, `truncated`, `empty`,
  `invalid_json`.
- `heal_on_attempt: 2` fails the first attempt of a record and passes the next one: the
  retry, the repair round or `agac retry --sandbox`. `null` never heals.
- The sandbox store counts the attempts of each record, so `agac retry --sandbox` continues
  the count. `--fresh` starts the count again.
- A tool action takes only `stub` and `pin`, and `pin` only with `stub: true`.
- A `records` entry replaces `actions`, and `actions` replaces `defaults`, key by key.
- An action in a loop has one name for each iteration. Give one entry for each
  iteration (`round_iter1__check`, `round_iter2__check`, ...). The bare name `check` is
  refused, and the refusal lists the valid names.
- A change to the scenario does not run a completed action again. Use `--fresh` or
  `--rerun <action>`.
- `--rerun <action> --where '<expression>'` works with `--sandbox`: rehearse a filtered rerun
  offline, and check with `--dry-run` how many records it selects.
- The run reads and checks the scenario before the first call. A wrong key stops the command
  and names the file and the key. `agac inspect -w {workflow} --sandbox` checks it with no run.
  It prints no stub notice; `agac inspect -w {workflow} --sandbox action {tool}` marks a
  stubbed tool `stubbed by the sandbox scenario`.

## Presets

| Preset | What it does |
|--------|--------------|
| `happy` | No faults. The judge passes. The default when there is no `sandbox.{workflow}.yml` and no `sandbox.yml` |
| `chaos` | Transport errors, cut-off and empty answers, broken rules, judge pass rate 0.7, a delayed batch and dropped batch results. Each error and broken rule heals on the second attempt. The judge verdict does not heal |

`chaos` completes only when each LLM action has `retry:` with two attempts or more, an
`expect:` block with `repair: auto`, and `severity: warn` on each `llm_judge` rule. An
`llm_judge` rule with `severity: error` can fail a record in each repair round.

A preset keeps the tool stubs of the project: it reads `sandbox.{workflow}.yml` (else
`sandbox.yml`) and keeps each `actions` entry that sets `stub`. So `--scenario chaos` does
not call a stubbed tool, and the stub notice names the file the stubs come from. A kept
entry takes only `stub` and `pin`: any other key (an unknown key, or a model-call key such
as `errors` or `latency_ms`) stops the command, as it does without a preset. The preset
ignores the rest of the file, also when it is not valid. A file that cannot be read or is
not a mapping stops the command. `--scenario <path>` uses only that file: put the `stub`
entries in it.

## Read the results

1. The run prints `SANDBOX` lines on stderr when it starts, and on stdout after its result.
   One line, once per command, names the stubbed tools. The last one counts the faults:
   `SANDBOX scenario chaos: 3 errors, 2 rules broken, 1 batch results dropped`. With
   `--scenario <path>`, the line names the path as you typed it.
2. The exit codes are those of a real run: 0 every action succeeded, 1 the run failed,
   3 some records failed, 4 paused for a batch.
3. Give `--sandbox` to the read commands: `agac status`, `agac records`, `agac traces`,
   `agac dispositions`, `agac preview`, `agac usage`, `agac expect report`.
4. `agac usage --sandbox` shows an online call under the model `agac-mock` with zero tokens.
   A batch action shows its own `model_name` and the token counts of the mock batch provider.

## Assert the outcome: `agac sandbox check`

`agac sandbox check -w {workflow}` runs the workflow as `agac run --sandbox --fresh --abandon-in-flight --wait`
in the same process, then compares the result with `sandbox_expected.{workflow}.yml`, else
`sandbox_expected.yml`, at the project root (`--expected <path>` names another file; a
relative path is from the project root). It
takes `--scenario`, `-u` and `-e` as `agac run` does. It prints one row per stated value.

| Exit | Meaning |
|------|---------|
| 0 | Each stated value holds |
| 1 | One or more values do not hold; the `FAIL` rows name each: `ticket_facts__similar filtered: expected 3, got 2`. Also when the run wrote no result: `run: wrote no result (the run stopped with exit code 1)` |
| 2 | The file is missing, is not YAML, has an unknown key or an action entry with no value (`ticket_facts: {}`). These are checked before the run. Also when the file names an action the workflow does not have: this is found after the run, and only when the run wrote a result. Also when the check could not run (outside a project, or an unexpected error; one `Error:` line) |
| 130 | Interrupted (Ctrl-C) |

```yaml
# sandbox_expected.yml: only what you state is checked
exit_code: 0                              # the exit code of the run
scenario: {errors: 24, rules_broken: 12}  # the SANDBOX scenario line
actions:                                  # names as agac dispositions shows them
  ticket_facts__similar: {status: completed, success: 12, filtered: 2}
  score_1: {success: 12}                  # each version by its own name
  reply_round_iter2__draft_reply: {success: 1, sent_elsewhere: 11}  # each loop iteration
  tag_reply: {records: 12}
```

`exit_code` is one of 0, 1, 3, 4, 5 (the exit codes of `agac run`). Per action: `status`
(`pending`, `running`, `batch_submitted`, `checking_batch`, `completed`,
`completed_with_failures`, `failed`, `skipped`, `interrupted`), `records` (stored), and the
counts of `agac dispositions --json`:
`total`, `sent_elsewhere`, `success`, `failed_checks`, `failed`, `exhausted`, `guard_skipped`,
`unprocessed`, `passthrough`, `filtered`, `skipped`, `deferred`.

To write the file: run the workflow with `--sandbox --fresh --wait`, read
`agac dispositions -w {workflow} --sandbox` and the `SANDBOX scenario` line, and state the
counts that prove the wiring (what a guard filters, what a router sends where, what a loop
runs again). The values are deterministic, also with `-e parallel`. The check writes only the
sandbox output and leaves it for the read commands. Run it in CI.

The check reads only what its own run wrote, before the run lock is released. A run that stops
before it loads the workflow (a scenario or a config that does not load, the lock held by
another command) wrote no result: the check compares only `exit_code` and fails, whatever the
file states, so a stale sandbox output can never pass.

## The starter project

`agac init my_sandbox --template sandbox` creates the workflow `support_desk`. It answers
support tickets from a help centre, and says which tickets a person must answer. It passes
`agac sandbox check -w support_desk` offline in a few seconds. The model writes facts and
copies answers; tools check them and decide:

| Action | Feature |
|--------|---------|
| `read_ticket` | Tool action (pure Python, no network) |
| `ticket_facts` | Guard (filters spam), `expect:` with `repair: auto`, `llm_judge` with `severity: warn`, retrieve from an earlier action (`retrieve.similar` searches the records of `read_ticket`; step `ticket_facts__similar`) |
| `check_facts` | Tool: the quote must be in the ticket; the policy seed picks the desk |
| `score` → `merge_scores` | Versions (`score_1`, `score_2`) and their merge |
| `answer_card` → `check_card` | Help-article retrieval from the knowledge base `help_center` (real search in a sandbox run; step `answer_card__help`; see `knowledge-retrieval.md`). The tool keeps the copied sentences only when each one is in the article |
| `reply_round` | Loop of `branches/reply_round.yml`: write the reply from the checked sentences, then check it with a tool |
| `by_desk` → `assigned` | Router with three branches, and the join |
| `decide` | Tool: `ready_to_send` or `needs_person`, with the reasons |
| `tag_reply` | LLM action: tags for each reply |
| `golden_check` | Tool: compares each result with its golden record (`seed_data/golden_tickets.json`). No prompt reads the golden records |
| `approve_reply` | HITL, the last step: a person reads the decision, the tags and the golden check (auto-approved in a sandbox run) |

The workflow writes the tables `decisions` and `golden` to `output/support_desk.db` with an
`outputs:` block. It uses Gemma 4 E2B on a local Ollama by default (`ollama_local`,
`gemma4:e2b`); `bash use_model.sh local` pulls it, and `bash use_model.sh openai` switches to
OpenAI.

Its `sandbox.yml` gives each rater one rate limit (retry heals it), breaks the `not_null` rule
of the first reply round once per record (repair heals it), and pins the facts of each ticket
from its golden record with `records[].match`, so the tool checks pass. One ticket gets a reply
with a time that no article gives, so `decide` sends it to a person. Copy its patterns into a
new workflow, or change it and run the check.

## Testing recipes

| To test | Do this |
|---------|---------|
| A guard filters what it should | `pin` the field that the guard reads. Pin a failing value for one record with `records[].match`. Count with `agac dispositions -w {workflow} --sandbox` |
| Repair heals a broken rule | `break_rules: {rules: [<type>], rate: 1.0, heal_on_attempt: 2}` on the action. The summary counts the broken rules, and the action completes |
| `on_exhausted` and the failure path | The same `break_rules` with `heal_on_attempt: null` |
| `agac retry` | `errors: {rate: 1.0, kinds: [server_error], heal_on_attempt: N}`, with N one more than `retry.max_attempts`. The run exits 1 or 3. Then `agac retry -w {workflow} --sandbox --scenario <file>` heals the records |
| The paths after a judge | `judge: {pass_rate: 0.5}` on the action |
| A network tool, offline | `stub: true` on the tool action. The line of the tool shows `(stubbed)` after the time, then its notes, for example `(stubbed) — 1 skipped by guard` |
| One record path | `records[].match` on an input field, with `pin` or `error` for that record |
| Batch recovery | `run_mode: batch`, then `batch.drop_rate`, `batch.expire` or `batch.fail`, and `agac run --sandbox --wait` |

## Limits

- The data is fake. A sandbox run checks wiring, not prompt quality or real model behaviour.
- An `empty` fault on a text-mode action (no JSON output schema) does not recover. The retry
  policy does not retry it, and text has no repair.
- A FILE tool cannot be stubbed, unless it is terminal (`terminal: true`). A RECORD tool that returns a list gives one record when stubbed.
- A stubbed tool gives the same output to two records whose observed input is the same. The
  mock seeds the output with the action name and the observed input of the record.
- A tool that is not stubbed runs its code. If the code calls a service, the sandbox run calls it.
- The mock cannot meet every rule (for example an `expression` rule). It logs a warning.
- A sandbox run says nothing about cost, quota or real latency.
- `scripts/reset_workflow.py {workflow} --full` removes the sandbox output, together with the
  real output.
