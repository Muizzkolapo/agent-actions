---
title: tune Command
description: Tune the prompt of one LLM action on a few records of its last run, and check the result on held-back records
sidebar_position: 10
---

# tune Command

The `tune` command tunes the prompt of one LLM action. It uses a few records of the last run of the workflow. A tuner model rewrites the prompt from the failures, and other records check if the rewrite is better. The command writes a proposal. It does not change `prompt_store/` until you give `--accept`.

```bash
agac tune -w <workflow-name> -A <action> [options]
```

For the concepts, the cost and the safeguards, see [Prompt Tuning](../../guides/prompt-tuning.md).

## How It Works

1. The command chooses the sample and the held-back records from the last run. The sample covers the failures of the last run. The held-back records are random. A record that has the same input as a record of the sample is not held back: the tuner reads the sample. A `--record-key` field that the prompt does not read is not a part of the input.
2. Round 0 scores the current prompt on the sample.
3. Each round, the tuner model rewrites the best prompt so far. The command scores the rewrite on the sample.
4. The loop stops at `--target`, after two rounds without a better score, or when the tuner cannot give a usable rewrite.
5. The current prompt and the best rewrite run on the held-back records. The verdict is `better` only if the rewrite scores higher there.

Each scoring run answers its records in a copy of the store, in `agent_io/tune/<action>/runs/`. The run loads only the action and the actions that it reads. Thus the store, the status file, the run history and the outputs of your real runs do not change. No action that reads the tuned action runs, and no scoring run writes the `outputs:` tables of the workflow.

## Options

| Option | Description |
|--------|-------------|
| `-w, --workflow TEXT` | The workflow name: the name of its configuration file, with no path or extension (required). |
| `-A, --action TEXT` | The LLM action whose prompt to tune (required). |
| `-u, --user-code DIRECTORY` | The tools folder: custom `expect:` rules and tool functions. Give it when neither `agent_actions.yml` nor the workflow sets `tool_path`, as for `agac run`. |
| `--sample INTEGER` | The number of records that the tuner rewrites the prompt on. Default: `3`. Minimum: `1`. |
| `--holdout INTEGER` | The number of other records that check the result. The tuner never sees them. Default: `5`. Minimum: `1`. |
| `--rounds INTEGER` | The maximum number of rewrites. Default: `3`. Range: `1` to `10`. |
| `--target FLOAT` | The sample score that stops the loop. Default: `1.0`. Range: `0` to `1`. |
| `--seed INTEGER` | The seed of the record choice. The same seed and the same last run give the same records. Default: `1`. |
| `--gold TEXT` | A JSON file that gives the correct field values of some records. See [Gold Labels](#gold-labels). |
| `--record-key TEXT` | The source field that names each record, in the output and in `--gold`. A record that does not have this field is named by its id (`source_guid`). Default: `id`. |
| `--tuner-model TEXT` | The model that rewrites the prompt. The call uses the vendor and the credentials of the action. Default: `tuner_model` in `agent_actions.yml`, else the model of the action. |
| `--dry-run` | Print the records and the maximum number of model calls. Make no model call and write no tuning file. |
| `--accept` | Write the tuned prompt of the last proposal into its `prompt_store/` block. See [Accept a Proposal](#accept-a-proposal). |
| `--sandbox` | Tune on the output of sandbox runs, with the mock and a rule-based tuner. See [Sandbox](#sandbox). |

## Requirements

The command refuses to tune an action that does not meet these conditions. It refuses before it makes a model call.

- The workflow has a store: the workflow ran at least one time.
- The action is an LLM action (`kind: llm`) with a prompt.
- The action has an `expect:` block with at least one rule of severity `error`. A `warn` or `info` rule does not decide a record, so the score does not count it.
- The last run answered at least `--sample` plus `--holdout` records of the action.

## Output

The command prints the records that it chose, one line for each round, and the result:

```
classify_message: 20 answered record(s) in the last run, 20 with a failure or a repair.
Sample: M-15, M-17, M-18
Held back: M-12, M-14, M-01, M-06, M-11
round 0 (current prompt): sample score 0.389
round 1: sample score 0.667 (added 2 rule line(s))
round 2: sample score 0.389 (added 1 rule line(s))
round 3: sample score 0.389 (added 1 rule line(s))
held-back records: current 0.600, tuned 0.950 -> better

Sample score: 0.389 -> 0.667 (best round 1)
Held-back score: current 0.600, tuned 0.950
Model calls: 70 (main 22, judge 42, tuner 6)
Proposal: /path/to/project/agent_workflow/csv_classify/agent_io/tune/classify_message/proposal.json (prompt.txt, diff.txt)
The tuned prompt is better on the held-back records. Read diff.txt, then:
  agac tune -w csv_classify -A classify_message --accept
```

A score is a number from 0 to 1. It is the share of `error` rules that passed. With `--gold`, it is the mean of that share and the share of gold fields that are correct. A record that has no answer, for example because its call failed, fails all its rules and all its gold fields.

The last line gives one of three verdicts:

| Verdict | Meaning |
|---------|---------|
| `better` | The tuned prompt scored higher than the current prompt on the held-back records. `--accept` can write it when one `prompt_store/` block holds the prompt. Else the result tells you to copy `prompt.txt` into the prompt manually. |
| `not_better` | The tuned prompt scored the same or lower on the held-back records. Keep the current prompt. |
| `unchanged` | No round scored higher than the current prompt on the sample. The command made no held-back run. Keep the current prompt. |

The exit code is `0` for each verdict. A verdict is a result, not an error.

## Proposal Files

The command writes three files in `agent_io/tune/<action>/` (`agent_io/sandbox/tune/<action>/` with `--sandbox`). A new tuning of the action removes the files of the earlier tuning first.

| File | Content |
|------|---------|
| `proposal.json` | The verdict, the two prompts, the scores and the calls. See the keys below. |
| `prompt.txt` | The tuned prompt |
| `diff.txt` | A unified diff from the current prompt to the tuned prompt |

The folder also keeps the scoring runs in two folders, each with one copy of the store:

| Folder | Runs |
|--------|------|
| `runs/sample/` | The rounds on the sample: `round-0`, `round-1` and so on |
| `runs/holdout/` | The two runs on the held-back records: `holdout-current` and `holdout-tuned` |

Each run is a run of its label in that store. `<label>.log` keeps what the run printed, and `records.txt` keeps the record ids of the last run in the folder. The [dashboard](../documentation-site.md#prompt-tuning) shows the proposals and compares the two held-back runs.

Keys of `proposal.json`:

| Key | Meaning |
|-----|---------|
| `verdict` | `better`, `not_better` or `unchanged` |
| `stopped` | Why the loop stopped: `target`, `no_gain` (two rounds without a better score), `refused` (no usable rewrite) or `rounds` (all rounds done) |
| `current_prompt`, `tuned_prompt` | The two prompts. When one `prompt_store/` block holds the prompt (`prompt_source`), they are written as that block is written: a prompt that reads `retrieve.<entry>` keeps that name. Else they are the prompt that the load makes, with `retrieve.<entry>` for each retrieve step. For example, the prompt of a loop or of an `as:` include starts with `{% set %}` aliases. They are the same when the verdict is `unchanged`. |
| `best_round` | The round of the tuned prompt. `0` is the current prompt. |
| `prompt_source` | The `prompt_store/` file and block of the prompt, or `null` if no single block holds it |
| `sample`, `holdout` | The records, by their `--record-key` |
| `rounds` | One entry for each round: `score`, `rules`, `gold`, `clean_records`, `records`, `calls`, `changes` (the tuner's note), `lines` and `run` (its folder) |
| `holdout_check` | The scores and the calls of the two held-back runs, and `judge_votes`. `null` when the verdict is `unchanged`. |
| `calls` | The model calls of the tuning, for each kind (`main`, `judge`, `tuner`), and `total` |
| `model`, `tuner_model` | The model of the action, and the model that rewrote the prompt (`null` in a sandbox tuning) |
| `settings` | The options of the tuning |
| `created_at`, `accepted_at` | When the tuning ended, and when `--accept` wrote the prompt |

## Accept a Proposal

`--accept` reads `proposal.json` and writes the tuned prompt into the `prompt_store/` block of the action. It changes no other block and no other file. It makes no model call.

```bash
agac tune -w support -A classify_ticket --accept
```

```
Wrote the tuned prompt into {prompt Classify_Ticket} in prompt_store/support.md.
Run agac run -w support --rerun classify_ticket to answer every record with it.
```

The command refuses and writes nothing in these cases:

- The verdict is not `better`.
- The prompt of the action is not the text of exactly one block. For example, an include builds the prompt, or two blocks hold the same text. Copy `prompt.txt` into the prompt manually.
- The block changed after the tuning. For example, you edited it, or you accepted the proposal already. Tune again.
- The proposal comes from a sandbox tuning (`--accept --sandbox`). See [Sandbox](#sandbox).

An accepted prompt is an ordinary edit of the prompt. The answers that the store holds stay until you run again with `--rerun <action>`.

## Gold Labels

`--gold` gives the correct value of some fields of some records. The score then includes the share of these fields that the answer gets right. The file is a JSON object. Each key names a record by its `--record-key` value (or by its id), and each value maps fields to their correct values:

```json
{
  "M-01": {"category": "billing", "urgency": "high"},
  "M-07": {"category": "spam", "urgency": "low"}
}
```

A record without an entry is scored on its rules only. `agac tune` refuses a field that the action does not have, and a file that names no answered record of the last run. If the file names some records that the last run did not answer, a warning names them. A gold miss in the last run also makes the record a candidate for the sample.

## Sandbox

With `--sandbox`, the command reads the store of sandbox runs (`agent_io/store/<workflow>.sandbox.db`) and writes under `agent_io/sandbox/tune/<action>/`. The mock answers each call, and a rule-based tuner adds one line for each failed rule (the hint of the rule, else its id and reason). The tuner makes no model call.

The answers of the mock do not depend on the prompt. Thus a sandbox tuning cannot find a better prompt, and `--accept` refuses its proposal. The result and `--dry-run` count the answers of the mock as mock calls, and the result prints no `--accept` command. Use it to test the wiring of a tuning offline: the records, the rounds, the files and the refusals.

Each scoring run follows the scenario of the project (`sandbox.<workflow>.yml`, else `sandbox.yml`), cut to the actions that the run loads. Without a scenario file, it uses the `happy` preset. The mock sees each record as a first attempt, so a fault that heals on a later attempt applies again.

## Examples

```bash
# The records and the maximum number of calls; no call
agac tune -w support -A classify_ticket --dry-run

# Tune with a larger sample and a stronger tuner model
agac tune -w support -A classify_ticket --sample 5 --holdout 10 --tuner-model gpt-6-luna

# Tune with gold labels, named by the source field ticket_id
agac tune -w support -A classify_ticket --gold gold.json --record-key ticket_id

# Write the tuned prompt, then answer every record with it
agac tune -w support -A classify_ticket --accept
agac run -w support --rerun classify_ticket

# Test the loop offline
agac tune -w support -A classify_ticket --sandbox
```

## Errors

| Message | Cause |
|---------|-------|
| `No store for workflow '<name>' at <path>: agac tune uses the records of the last run.` | The workflow did not run. Run it first. |
| `'<action>' is not an action of '<name>'. Its LLM actions: ...` | `-A` names no action of the workflow. The message lists the LLM actions. |
| `'<action>' is a tool action: only an LLM action has a prompt to tune.` | `-A` names an action of another kind. |
| `'<action>' has no expect: rules, so nothing can score a prompt.` | The action has no `expect:` block. Add a rule, for example an `llm_judge` rule for a free-text field. |
| `'<action>' has no error-level expect: rule.` | Each rule of the action has severity `warn` or `info`. |
| `'<action>' has <n> answered record(s) in its last run; --sample <s> and --holdout <h> need <s+h>.` | The last run has too few answers. Lower `--sample` or `--holdout`, or run more records first. |
| `run <label> stopped: <reason> (log: <path>)` | A scoring run stopped. The log at that path has the output of the run. |
| `Nothing written: ...` | `--accept` refused. The message gives the reason. See [Accept a Proposal](#accept-a-proposal). |
| `No tuning proposal at <path>: run agac tune first.` | `--accept` found no proposal for the action. |
