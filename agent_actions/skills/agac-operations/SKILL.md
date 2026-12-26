---
name: agac-operations
description: Run large agent-actions workflows safely and find a run that ends with no error but with bad output. Triggers on batch or online mode, run_mode, resume after a crash, --rerun, retry --all, --wait, exit codes, agac usage, agac dispositions --json, API keys, vendor settings, which key or setting an action sends, seed, reasoning or thinking level, cost, memory, context window limits, oversized inputs, a sandbox rehearsal, or "the run succeeded but the output is wrong or too small".
---

# Agent Actions Operations

Run large agent-actions workflows safely, and find a run that ends with no error but with bad output.

Use this skill when a workflow runs over many records (hundreds to many thousands), runs for hours, or costs real money. The `agac-agent-skills` skill tells you how to build a workflow. This skill tells you how to run it, recover it and check it.

**Paths:** `scripts/*.py` are relative to this skill's directory. Run them from the project root (where `agent_actions.yml` is).

## Terms

| Term | Meaning in this skill |
|---|---|
| step | One level of the run plan. A step holds one action, or more than one action that run at the same time |
| record | One unit of input data that moves through the actions |
| output | What an action wrote for a record |
| usable output | An output that the next action can use: not empty, not failed, not a placeholder |

## Rules

1. **Check the output, not only the exit code.** A run can end with exit code 0 and keep a small part of its records. Every part of the run can do what its config allows: an `llm_judge` votes FAIL, the repair rounds are used up, `on_exhausted: return_last` keeps the last output, and the next guard filters the record. Run `scripts/run_health.py` after each pass (see [Health check](#health-check)).
2. **Test the run mode that the full run uses.** Run a small sample in batch mode before a full batch run. Do not assume that an online test predicts a batch run.
3. **Edit the staging input of a workflow that can resume only on purpose.** A changed, new or removed staging file is answered or forgotten at every action, and the records the change left alone keep their answers. A change made while a batch is open is answered after that batch is collected. `--fresh` throws away all output, and while a batch is open it needs `--abandon-in-flight`, which throws away the paid batch too. A `database` data source reads its query once into a snapshot; to pick up new rows, use `--refresh-input`, which answers only the rows that are new or changed.
4. **Never change the agent-actions code that a live run imports.** A run started from an editable install reads the code at each import.
5. **Keep paid output.** To change one action, use `agac run -w <workflow> --rerun <action>`. It runs that action and every action that reads it again on every record. The other actions keep their output. To change only some records, add `--where '<guard expression>'` or `--records ids.txt`: the records that do not match keep their answers at every action, and `--dry-run` shows the count first. `--fresh` throws away all output.
6. **Read each preflight warning before you pay.** A warning about a key or a setting is true for every record of the run. The vendor may refuse each request, or ignore the setting (see [Keys and vendor settings](#keys-and-vendor-settings)).
7. **Rehearse a large run offline first.** Run `agac run -w <workflow> -u tools --sandbox --scenario chaos --wait` before you pay. It tests retry, repair and recovery with no model call (see [Rehearse offline](#rehearse-offline)).

## Commands

All commands run from the project root. `-u tools` names the tools folder when neither `agent_actions.yml` nor the workflow file sets `tool_path`. `-w` names the workflow and `-A` names an action in every command.

```bash
agac run -w <workflow> -u tools                    # run, or resume from the last finished action
agac run -w <workflow> -u tools --wait             # wait for open batches, then exit with the final code
agac run -w <workflow> -u tools --rerun <action>   # run <action> and its readers again; keep the rest
agac run -w <workflow> -u tools --rerun <action> --where '<guard expression>'   # only the matching records; --dry-run counts them first
agac run -w <workflow> -u tools --rerun <action> --records ids.txt             # only the listed source_guids
agac run -w <workflow> -u tools --rerun <action> --model <action>=<model>     # one run with another model (vendor stays); '*=<model>' sets every LLM action
agac retry -w <workflow> --all                     # retry from the earliest failure until no pass helps
agac retry -w <workflow> --filter <action>:<record_id> --reason "<why>"   # stop retrying one record
agac run -w <workflow> -u tools --refresh-input    # read a database source's query again (refused while a batch is open)
agac knowledge build --refresh                     # re-read the database sources of the knowledge bases; then --rerun <action>__<entry>, as the run warns
agac export -w <workflow>                          # write the workflow's `outputs:` tables again, no model calls
agac dispositions -w <workflow> --json             # counts per action, for scripts
agac status -w <workflow> --json                   # status of each action and of the run
agac inspect -w <workflow> action <action>         # its key, server and request settings, and where each comes from
agac usage -w <workflow>                           # model calls and tokens per action
agac tune -w <workflow> -A <action> --dry-run      # the records and the most calls a prompt tuning makes
agac tune -w <workflow> -A <action>                # rewrite the prompt from the last run's failures; held-back records decide
agac tune -w <workflow> -A <action> --accept       # write a `better` proposal into its prompt_store block
agac run -w <workflow> -u tools --sandbox --scenario chaos --wait   # offline rehearsal with faults
agac retry -w <workflow> --sandbox --all           # retry the failed records of sandbox runs
```

Exit codes of `agac run` and `agac retry`:

| Code | Meaning |
|---|---|
| 0 | The run finished. Every action succeeded |
| 1 | The run failed |
| 2 | The command line is not valid. Nothing ran |
| 3 | The run finished, but some records failed |
| 4 | The run paused for a batch (or `--wait-timeout` passed). Run again later |
| 5 | A provider quota or credit stopped the run |
| 75 | Another command of the workflow holds its run lock, so nothing ran. Run again later |
| 130 | You stopped the command (Ctrl+C). The batch jobs stay open |

See run (docs: `reference/cli/run`), retry (docs: `reference/cli/retry`), dispositions (docs: `reference/cli/dispositions`) and usage (docs: `reference/cli/usage`).

A workflow with `context_scope.retrieve` entries searches knowledge bases or the records of an earlier action. A changed base or new records do not search again: the run warns, and `--rerun <action>__<entry>` searches again. See knowledge (docs: `guides/knowledge`, `reference/cli/knowledge`) and `references/knowledge-retrieval.md` of the `agac-agent-skills` skill.

## Batch or online

`run_mode: batch` sends one provider batch per action and file, at about half the online price. The run pauses (exit code 4) until the batch ends. `run_mode: online` calls the model record by record.

| Choose batch when | Choose online when |
|---|---|
| The run is large and can wait hours | You need the output in minutes |
| Cost matters more than time | You test a prompt on 2 or 3 records |
| The action makes one call per record | An action has few records left (a repair round of 3 records waits a full batch cycle) |

You can set `run_mode` in `defaults:` and override it on one action. `llm_judge` calls follow the action's mode, or `expect: {judge_mode: batch | online}`. See Run modes (docs: `reference/execution/run-modes`) and Batch recovery (docs: `reference/execution/batch-recovery`).

The batch and online paths read an answer, call the judge and check the context window in the same way. Before a large batch run, run your sample in batch mode once, and compare it with an online run of the same records.

## Keys and vendor settings

A key or a request setting can be in four places. The first one that has it wins:

1. The action
2. `vendors:` in `agent_actions.yml`, for the actions of one vendor: `api_key`, `base_url` and `vendor_params`
3. `defaults:` of the workflow
4. `default_agent_config:` in `agent_actions.yml`

`vendor_params` join key by key in this order. Before a paid run, look at what each LLM action sends:

```bash
agac inspect -w <workflow> action <action>                             # section Settings: each value and its source
agac inspect -w <workflow> action <action> --json | jq '.settings'     # the same, for scripts
agac run -w <workflow> -u tools --verify-keys                          # ask each vendor if its key works, before the first record
```

The output shows the name of the key variable, never the key.

Rules for the keys:

- With no `api_key` anywhere, an action reads the usual variable of its vendor: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `COHERE_API_KEY` or `OLLAMA_API_KEY` (Ollama Cloud).
- An `api_key` in `defaults:` goes to every vendor. In a workflow with two vendors, remove it, or preflight warns: `Action '<a>' sends the key in OPENAI_API_KEY to vendor 'anthropic'`.
- For a key with a name of your own, a gateway, or a parameter of one vendor, use `vendors:`:

```yaml
# agent_actions.yml
vendors:
  anthropic:
    api_key: TEAM_CLAUDE_KEY       # the name of the variable, not the key
  openai:
    api_key: GATEWAY_KEY           # a base_url needs its api_key beside it
    base_url: https://gateway.example.com/v1
    vendor_params: {service_tier: flex}
```

The generation settings have one name for every vendor, but not every vendor takes each one. Check this before you change the vendor of an action:

| Setting | What it does | Which vendors take it |
|---|---|---|
| `top_k` | The model selects each token from that number of most likely tokens only | Claude before 4.7, Gemini before 3.6, Cohere (1 to 500), Ollama, and servers with the API of OpenAI (`base_url`, `llamafile`, an endpoint) |
| `seed` | The vendor tries to give the same answer to the same prompt again | All except Anthropic |
| `frequency_penalty`, `presence_penalty` | Make a repeated word less likely; make a new word more likely | OpenAI, Cohere (0 to 1, and only one of the two), Ollama, and servers with the API of OpenAI. No Groq model uses them |

What a preflight warning about a setting means:

| The warning says | What happens on each record | What to do |
|---|---|---|
| `vendor '<v>' takes no <setting>, so it has no effect` | The request does not have the setting | Write `<setting>: null` on the action |
| `takes only the default temperature` (Claude 4.7 and later; also `top_p` and `top_k`) | The vendor refuses the request | Write `<setting>: null`, or use another model |
| `Gemini 3.6 and later ignore it` | The vendor ignores the setting | Write `<setting>: null` |
| `takes a frequency_penalty from 0 to 1` (Cohere) | agac does not send the value | Write a value in the range |
| `takes frequency_penalty or presence_penalty, not both` (Cohere) | agac sends one, and not the one that the warning names | Write `null` for the one that you do not need |
| `sends the key in <variable> to vendor '<v>'` | The vendor refuses the key | Remove the shared `api_key`, or name the right variable |
| `reasoning: <level> with no max_tokens` (Claude), or `leaves too few for the answer` (Cohere) | The thinking can take the whole limit, and the answer is cut off | Write a higher `max_tokens` on the action |

`seed` makes a comparison of two runs more exact. Write the same `seed`, and a `temperature` that the model takes, in both runs, before you compare them with `agac traces --diff`. The vendor tries to give the same answer, but does not promise it. Claude takes no seed. Give the versions of one action different seeds (`seed: "{{ i }}"`), or they can give one answer. A judge never gets a seed.

`reasoning` sets how much a model thinks before it answers: `off`, `low`, `medium`, `high` or `max`, the same words for every vendor. The vendor bills the thinking as output tokens, so in a large run the level is a cost setting:

- Write `reasoning: off` on an action that copies, labels or rewrites, where the model can switch it off. Write a level only on an action that must weigh or calculate.
- With no `reasoning`, the model uses its own default, and many models think then.
- Preflight refuses a level that the model does not have, and names the lowest one that it has.
- The thinking counts against `max_tokens` on Claude, OpenAI, Gemini and Cohere. An answer that names `stop_reason=max_tokens` (or `length`) needs a higher `max_tokens` or a lower level.
- To choose a level, answer the same few records with each one, and compare the tokens and the answers:

```bash
agac run -w <workflow> -u tools --rerun <action> --records ids.txt --label high   # with reasoning: high in the YAML
agac run -w <workflow> -u tools --rerun <action> --records ids.txt --label low    # after a change to reasoning: low
agac traces -w <workflow> --runs                       # the id of each run, beside its label
agac usage -w <workflow> --run <run id>                # the tokens of one run; it takes the id, not the label
agac traces -w <workflow> -A <action> --diff high low
```

While a batch is out:

- Do not change `model_vendor`, `model_name` or `base_url` without a reason. After a change of the vendor, `agac run` still collects the open batch from the old vendor. The retry, repair and judge batches that follow go to the new one. If the new vendor or server takes no batch (Cohere, `llamafile`, an endpoint, an `openai` action with `base_url`), no retry or repair follows: the answered records stay, and the others follow `on_exhausted`. The judge calls then go out online.
- After a change of the vendor, the old vendor gets the key that `vendors.<old vendor>.api_key` names, or its usual variable.
- `agac batch status` and `agac batch retrieve` send the key of the action. Keep that variable set until the batch is collected.

An edit of a request setting runs nothing again. The next run names it, and `--rerun <action>` answers the records with it. A new key is no edit. See Vendor settings (docs: `reference/configuration/vendors`). The example `mixed_vendors` (`agac init example mixed_vendors`) has three vendors in one workflow, with a level for each task and each setting in its place. It runs with `--sandbox` and no key.

## Resume and recovery

agent-actions stores each finished action in `agent_io/store/<workflow>.db` and the status of each action in `agent_io/.agent_status.json`. After a crash, a reboot or a stop, run the same `agac run` command again. Finished actions stay finished.

To recover from a bad action without paying again for the actions before it, read [references/recovery.md](references/recovery.md). It shows the "recovery tool action + `--rerun`" pattern.

## Health check

`scripts/run_health.py` reads `agac dispositions --json` and `.agent_status.json`. It stops your loop when an action keeps far less usable output than normal.

agac can also do this check itself: set `failure_limit` (`max_share`, `min_records`, `count`) in `defaults:` or on an action, and `agac run` and `agac retry` stop after an action above it and exit 1. The script stays useful to check every action after the run, with limits of your own.

```bash
python3 scripts/run_health.py -w <workflow>                    # default limits
python3 scripts/run_health.py -w <workflow> --max-bad 0.2 --min-records 20
python3 scripts/run_health.py -w <workflow> --sandbox          # the output of sandbox runs
```

1. For each action, it counts `success` against `failed`, `failed_checks` and `exhausted`.
2. It reports an action whose bad share is above `--max-bad` (default 0.2), when the action has at least `--min-records` checked records (default 20).
3. It exits 1 when an action is above the limit, 0 when none is, and 2 when it cannot read the counts.
4. It checks only actions that `.agent_status.json` marks `completed` or `completed_with_failures`. An action that `--rerun` reset is not finished, and its counts can still show the old run until it runs again.

Put it in your run loop after each `agac run` and `agac retry`:

```bash
agac run -w my_workflow -u tools --wait; code=$?
python3 .claude/skills/agac-operations/scripts/run_health.py -w my_workflow || exit 1
```

Calibrate `--max-bad` on a good run of your own workflow. Some actions fail many records on purpose (a strict filter), so set the limit per workflow, not from this file.

The health check reads counts. It does not read the content of the output. For a content rate (for example, the share of outputs with at least one extracted line item), add a small tool action that counts it, and guard or check on that count.

## Rehearse offline

`agac run --sandbox` runs the workflow with the offline mock `agac-provider` in place of each LLM action. It needs no API key, costs nothing and takes seconds. Its output goes to `agent_io/sandbox/` and `agent_io/store/<workflow>.sandbox.db`, never mixed with real runs. Give `--sandbox` to `retry`, `status`, `records`, `traces`, `dispositions` and `usage` to act on it. A sandbox run and a real run of one workflow share the run lock.

```bash
agac run -w <workflow> -u tools --sandbox --scenario chaos --wait
python3 scripts/run_health.py -w <workflow> --sandbox --min-records 1
```

1. The `chaos` preset sends transport errors, cut-off and empty answers, broken rules and dropped batch results, and the judge passes 0.7 of its calls. Each error and broken rule heals on the second attempt of its record. The judge verdict does not heal.
2. A `chaos` run completes only when each LLM action has `retry:` with two attempts or more, `expect:` with `repair: auto`, and `severity: warn` on each `llm_judge` rule. An `llm_judge` rule with `severity: error` can fail a record in each repair round. A record that fails shows a gap in your retry or repair settings.
3. The run prints one line that counts the faults, for example `SANDBOX scenario chaos: 3 errors, 2 rules broken, 1 batch results dropped`. The exit codes are those of a real run.
4. A preset keeps the tool stubs of the project: the `stub` entries (with their `pin`) of `sandbox.<workflow>.yml`, else `sandbox.yml`, and nothing else of that file. A tool that the project does not stub runs its own code. If a tool calls a service, put `stub: true` on it in the project file. A scenario file given as `--scenario <file>` is used alone, so put the `stub` entries in it.
5. To rehearse one recovery, script the faults in a scenario file. See [references/recovery.md](references/recovery.md), section 5.

A sandbox run says nothing about cost, quota, real latency or the quality of the answers. Its data is fake. Test those on a small real sample (Rule 2). The `agac-agent-skills` skill has the full scenario format in `references/sandbox-testing.md`.

## Scale limits

| Limit | What happens | What to do |
|---|---|---|
| Context window | agent-actions estimates a prompt as characters / 4 and refuses a prompt above the model's window. A model name that it does not know gets 128,000 tokens. `context_window` on the action or in `defaults:` sets the window | Set `context_window` when the model reads more than agent-actions knows. Split oversized inputs (below). Keep large fields out of `observe` where a distilled field exists. Keep `context_block: auto` (the default), so a field the prompt prints is not sent twice |
| Memory | Batch preparation holds the records of the action in memory. Very large records times many records can fill the machine | Close other large programs. Watch the process memory during the first large batch step |
| Disk | The store grows with each action. Old workflow stores and virtual environments add up | Remove old stores with `agac clean --all` or `scripts/reset_workflow.py --full` (agac-agent-skills) when you no longer need them |
| Rate limits | Online mode with high `record_concurrency` gets HTTP 429 from some providers | Set `retry` and `request_timeout` in `defaults:`. Lower `record_concurrency` for providers with low limits |

See Context handling (docs: `reference/execution/context-handling`) and Chunking (docs: `reference/data-io/chunking`).

### Splitting an oversized input

For a JSON, CSV, TSV or Excel record with one very long top-level field, set `chunk_config: {field: source.<name>}` on the first action or in the workflow's `defaults:`. Each part becomes a record of its own, with every other field and `chunk_index` and `chunk_count`. It uses the same `chunk_size`, `chunk_overlap` and `split_method` as text files.

For a record that `field` cannot split (the long text is nested, or spread over many fields):

1. Split it before staging, into parts with a unique key each (for example, `url#part-2`). Two records with the same key collide.
2. Put the parts in a new staging file, so the existing files do not change (Rule 3).
3. Mark the original record filtered, so retries stop: `agac retry -w <workflow> --filter <action>:<record_id> --reason "input larger than the context window"`.

## Reading what happened

| To find | Command |
|---|---|
| How many records of each action succeeded or failed? | `agac dispositions -w <workflow> --json` |
| Which records failed, and why? | `agac dispositions -w <workflow> --quarantined` |
| Why is one record missing from an action's output? | `agac dispositions -w <workflow> --record <source_guid>` |
| How does the run see one action (guard, reads, writes, prompt)? | `agac inspect -w <workflow> action <action>` |
| Which key, server and settings does an action send, and where does each come from? | `agac inspect -w <workflow> action <action>`, section Settings (`--json`: `.settings`) |
| What did one action output? | `agac records -w <workflow> -A <action>` |
| What prompt did the model get? | `agac traces -w <workflow> -A <action>` |
| Which records got an empty answer, in any action? | `agac traces -w <workflow> --empty --list` |
| Which calls got no response (a failed call, a batch still out)? | `agac traces -w <workflow> --unanswered --list` |
| Which answers hold a phrase? | `agac traces -w <workflow> -A <action> --grep "<phrase>" --grep-in response --list` |
| How many traces of one model are there? | `agac traces -w <workflow> --vendor <vendor> --model <model> --count` |
| Which runs does the store keep, and their labels? | `agac traces -w <workflow> --runs` |
| What did an earlier run prompt and answer? | `agac traces -w <workflow> -A <action> --run <run id or label> --list` |
| What changed after I edited the prompt? | `agac traces -w <workflow> -A <action> --diff previous current` |
| Which model answers better on the same records? | `agac run -w <workflow> --rerun <action> --model <action>=<model>`, then `agac traces -w <workflow> -A <action> --diff previous current` |
| Did the change move a field by more than chance? | `agac traces -w <workflow> -A <action> --diff previous current --stats` |
| Gate CI on rule pass rates and empty answers after a model swap | `agac traces -w <workflow> -A <action> --diff baseline.json.gz current --stats --margin 0.03 --fail-on inferior` |
| How do I keep a baseline past retention or for CI? | `agac traces -w <workflow> -A <action> --run <label> --save-run baseline.json.gz` |
| What did the run cost in tokens? | `agac usage -w <workflow>` |
| Can a better prompt fix the rule failures of one action? | `agac tune -w <workflow> -A <action>`; read `agent_io/tune/<action>/diff.txt`, then `--accept` and `agac run --rerun <action>` |

`agac traces` shows the current traces by default: those of the answers that stand now. A rerun keeps the traces of the run it replaces until retention removes them, so `--run all` shows the history and `--run <run id or label>` shows one run. Before you change a prompt, give the run a label (`agac run --label <name>`), so that you can find it again by name. A label cannot be `current`, `all` or `previous`.

`--diff <a> <b>` compares two runs of one action, record by record: the prompt and the answer of each pair that changed. A side is a run id, a label, `current`, `previous` (the run before the newest), or a file that `--save-run` wrote. `--stat` prints only the summary. `--exit-code` exits 1 on a change; use it only for a step that must not change, since a model rarely answers the same twice. `--stats` tests each field and the answer length, empty rate and parse-error rate with a paired test, corrected for the number of metrics; it needs at least 20 pairs for a test. `--margin <points>` gives each rate with a direction (`answer.empty`, `answer.parse_error`, `rule.all` and each `rule.<id>`, the pass rate of an `expect:` rule read from the verdict each answer carries) a non-inferiority verdict, and `--fail-on inferior|worse` exits 1 on a failing metric and 2 when there are too few pairs to judge. An action's `compare:` block (or one in `defaults:`) sets these for CI with no flags: `exclude`, `metrics` (a `direction`, a `margin` in the field's unit, a `kind` for each named metric), `margin`, `fail_on`, `alpha`, `min_pairs` and `correction` (`holm` or `benjamini-hochberg`). A `compare:` edit runs nothing again. `@compare_metric(kind=, description=, direction=)` in the workflow's tools adds a pure metric of one record (`{"answer", "context"}`), named `metric.<name>` in `compare: metrics:`.

The filters of `agac traces` combine with AND, and `-A` is optional when you give another filter. No match is a result, not an error: the command exits 0 and prints the message on stderr. An `-A` that names no action with traces is an error (exit code 2), and the message lists the actions that have traces. To gate a script on bad answers, use `--count`, so that a nonzero exit code means only that the check itself failed.

Do not read the store tables directly. Their payload columns are compressed, and their layout can change between releases. Use the commands above.

## Through the MCP server

When you reach agac through its MCP server (`agac mcp`), you have tools, not a shell. Each command above has a tool:

| Command | Tool |
|---|---|
| `agac run` (also `--rerun`, `--where`, `--records`, `--dry-run`, `--fresh`, `--scenario`, `--label`) | `run_workflow` (`label`) |
| `agac retry` (also `--label`) | `retry_workflow` (`label`) |
| `agac sandbox check` | `sandbox_check` |
| `agac inspect`, `inspect action`, `inspect context` | `inspect_workflow` (`action`, `view`) |
| `agac status --json` | `workflow_status` |
| `agac dispositions --json`, `--quarantined`, `--record` | `dispositions` (`quarantined`, `record`) |
| `agac records`, `--snapshots` | `records` (`failed_inputs`) |
| `agac traces` (also `--empty`, `--unanswered`, `--grep`, `--vendor`, `--model`, `--run`, `--runs`, `--diff`) | `traces` (the same filters, `runs`, and `diff` with `stat`, `stats`, `margin`, `all`, `diff_context`; `action` is optional when another filter is given; no `--save-run`, since the server writes no files) |
| `agac usage` | `usage` |
| `agac expect report` | `expect_report` |
| `agac schema` | `workflow_schema` |
| `agac export` | `export_outputs` |

Differences:

- Each run and retry is a sandbox run unless you set `sandbox: false`. The server refuses a real run, a real retry and an export unless it was started with `--allow-real-runs`. Do not ask the person to restart it with that flag until the sandbox run is clean.
- A real run does not wait for a batch unless you set `wait: true`. It returns exit code 4 while a batch is open: call `run_workflow` again later to collect it.
- The read tools read sandbox output by default. Set `sandbox: false` to read what real runs stored.
- `scripts/*.py` need a shell. Do the health check with `dispositions` (counts per action) and `records` (the output of one action).
- The server cannot write files. To change a workflow, tell the person what to change.

## Gotchas

1. **Exit code 0 does not mean the output is complete.** Run the health check after each pass (Rule 1).
2. **The health check reads counts, not content.** For a content rate, add a small tool action that counts it.
3. **An action that `--rerun` reset can show the counts of the old run** until it runs again. The health check skips it until then.
4. **`--fresh` while a batch is open needs `--abandon-in-flight`,** and that throws away the paid batch. Collect the batch first with `--wait`.
5. **A `database` source reads its query once.** New rows reach the run only with `--refresh-input`.
6. **A sandbox run says nothing about cost, quota, real latency or the quality of the answers.** Test those on a small real sample.
7. **A sandbox run sends no key and no request setting.** Only `agac inspect` and a real run on 2 or 3 records show a wrong key, or a setting that the vendor refuses.

## References

| File | Read it when |
|---|---|
| `references/recovery.md` | An action produced bad output and the actions before it were expensive: the decision, the recovery tool action with `--rerun`, the checks before you run again, a stop in the middle of a run, and an offline rehearsal of a recovery |
| `scripts/run_health.py` | After each `agac run` and `agac retry`: it reports each finished action whose share of bad records is above a limit (exit 0, 1 or 2) |

## Docs

- agac run (docs: `reference/cli/run`)
- agac retry (docs: `reference/cli/retry`)
- agac dispositions (docs: `reference/cli/dispositions`)
- agac usage (docs: `reference/cli/usage`)
- agac tune (docs: `reference/cli/tune`)
- Vendor settings (docs: `reference/configuration/vendors`) and agac inspect (docs: `reference/cli/inspect`)
- Run modes (docs: `reference/execution/run-modes`)
- Batch recovery (docs: `reference/execution/batch-recovery`)
- Context handling (docs: `reference/execution/context-handling`)
- Sandbox runs (docs: `guides/sandbox`)
- The MCP server (docs: `reference/cli/mcp`)

## Related skills

- `agac-agent-skills`: build the workflow, the full sandbox scenario format, and `scripts/reset_workflow.py`
- `agac-expectations`: the rules whose failed checks the health check counts
- `agac-workflow-design`: the design review, when a run's cost or failures point to a design fault; also blind verifiers, whose vote counts a large run produces
