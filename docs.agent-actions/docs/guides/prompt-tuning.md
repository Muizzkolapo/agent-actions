---
title: Prompt Tuning
description: Let a tuner model rewrite the prompt of one action from the failures of its last run, and keep the rewrite only if held-back records prefer it
sidebar_position: 9
---

# Prompt Tuning

`agac tune` improves the prompt of one LLM action from the failures of its last run. A tuner model reads the records that failed, the rules that they broke and the hints of these rules, and it rewrites the prompt. Other records, which the tuner never sees, decide if the rewrite is better than the current prompt. The result is a proposal: `prompt_store/` does not change until you accept it.

Use prompt tuning when an action fails the same `expect:` rules on many records, or needs a repair on many records. A [repair](../reference/validation/expectations.md) fixes one answer and costs one more call for each record. A better prompt fixes the cause for each later record.

| Part | Feature |
|------|---------|
| The records to learn from | The verdicts and the repairs of the last run |
| The score | The `expect:` rules of the action, and optional gold labels |
| The isolation | A copy of the store for the rounds, and one for the held-back runs |
| The decision | Held-back records, with 3 votes for each judge |
| The change | A proposal, and `agac tune --accept` |

## Before You Start

The action needs:

- An `expect:` block with at least one rule of severity `error`. The rules are the score. If a field is free text, add an [`llm_judge`](../reference/validation/expectations.md#llm_judge) rule that says what a good answer is. A weak rule gives a weak prompt.
- A last run that answered enough records. The default sample is 3 records and the default held-back set is 5 records, so the run needs at least 8 answers.

If the rules include a custom check from your tools folder, and neither `agent_actions.yml` nor the workflow sets `tool_path`, give the folder to `agac tune` with `-u tools`, as you do for `agac run`.

## Tune a Prompt

1. Run the workflow, if it did not run yet. Give the run a label, so that you can compare with it later:

   ```bash
   agac run -w support --label before
   ```

2. See which records the tuning uses and how many calls it can make:

   ```bash
   agac tune -w support -A classify_ticket --dry-run
   ```

3. Tune the prompt:

   ```bash
   agac tune -w support -A classify_ticket
   ```

4. Read the verdict on the last lines of the output. If it is `better`, read `diff.txt` in `agent_io/tune/classify_ticket/`.

5. Write the tuned prompt into its block:

   ```bash
   agac tune -w support -A classify_ticket --accept
   ```

6. Answer every record with the new prompt:

   ```bash
   agac run -w support --rerun classify_ticket
   ```

7. Compare the run before the tuning with the new run. The [dashboard](../reference/documentation-site.md#prompt-tuning) (`agac docs`) also shows each proposal and compares its two held-back runs.

   ```bash
   agac traces -w support -A classify_ticket --diff before current --stats
   ```

## How It Works

```
last run ──> choose records ──> sample (failures)      held-back (random)
                                    │                         │
                round 0: score the current prompt             │
                round n: tuner rewrites the best prompt       │
                         score the rewrite                    │
                                    │                         │
                        best prompt on the sample ──> current and best on held-back
                                                              │
                                              better ──> proposal you can --accept
```

### The Records

The sample comes from the failures of the last run. The command reads the stored verdicts, so the choice costs no model call. Each pick adds the kinds of failure that the sample does not hold yet: a failed `error` rule, an answer that needed a repair, or a field that does not match its gold label. If there are not enough failing records, other records fill the sample.

A random sample of three records often holds only easy records. Such a sample gives the tuner nothing to learn from.

The held-back records are random, from the records that are not in the sample. `--seed` makes the choice repeatable.

### The Score

A score is a number from 0 to 1: the share of `error` rules that passed. With [gold labels](../reference/cli/tune.md#gold-labels), the score is the mean of that share and the share of gold fields that are correct.

A scoring run reads the first answer of each record: repair is off. With repair on, the repair would hide what the prompt did. A record that has no answer fails all its rules and all its gold fields. Thus a prompt that makes some calls fail cannot score higher because it lost those records.

### The Rewrite

For each record of the sample that failed, the tuner model gets the input of the record, the answer, each failed rule with its reason and its hint, and the correct values when you give gold labels. It also gets the prompt and the output fields of the action. It does not get the definitions of the rules, so it cannot change them.

The tuner must keep each template variable of the prompt. A rewrite that drops a variable, adds a variable or does not parse is refused. The command asks the tuner one more time, with the reason. A second refusal stops the loop.

Each round rewrites the best prompt so far. The loop stops when the sample score reaches `--target` (default `1.0`), after two rounds without a better score, or after `--rounds` rounds (default 3).

### The Decision

The best prompt on the sample can be worse on other records. A prompt tuned on three records can score 1.0 on them and lose on the rest. Thus the sample selects the best rewrite, but the held-back records decide.

The current prompt and the best rewrite run on the held-back records, and each `llm_judge` rule votes 3 times, also a rule in the output schema or a suite. One small judge model can fail a good answer, and the majority of 3 votes makes the result steadier. The verdict is `better` only if the rewrite scores higher than the current prompt. If no round beat the current prompt on the sample, the verdict is `unchanged`, and the command makes no held-back run.

### The Isolation

The rounds answer their records in a copy of the store in `agent_io/tune/<action>/runs/sample/`. The two held-back runs use another copy in `runs/holdout/`. Each scoring run loads only the tuned action and the actions that it reads. Thus:

- The store, the status file, the run history and the outputs of your real runs do not change. No scoring run writes the `outputs:` tables of the workflow.
- No action that reads the tuned action runs. For example, a tool that writes a file from the answers does not run.
- The answers of the actions upstream stay the same in each scoring run. Only the prompt under test changes.

## The Tuner Model

The tuner call uses the vendor and the credentials of the action. Name the model in one of these places. The first one that is set is used:

1. `--tuner-model` on the command line
2. `tuner_model` in `agent_actions.yml`
3. The model of the action

```yaml
# agent_actions.yml
tuner_model: gpt-6-luna
```

A tuning makes one or two tuner calls for each round. A stronger model for these calls costs little, and it can write a better rule than the model of the action. The tuner asks for structured output (the new prompt and a one-sentence note), so it works with each vendor and with each [declared endpoint](../reference/configuration/endpoints.md).

## Cost

`--dry-run` prints the maximum number of calls before any call. With `j` judge rules on the action:

| Part | Calls, at most |
|------|----------------|
| Sample | `sample × (1 + j) × (1 + rounds)` |
| Held-back records | `2 × holdout × (1 + 3j)` |
| Tuner | `2 × rounds` |

For example, with the defaults (sample 3, holdout 5, rounds 3) and one judge rule, the maximum is 24 + 40 + 6 = 70 calls. The loop often stops before the last round, and an `unchanged` verdict makes no held-back calls. `proposal.json` gives the calls that the tuning made, for each kind.

A better prompt can also lower the cost of later runs, because fewer records need a repair. In a test on 20 records with a simulated model, the rerun with the tuned prompt made 26 calls in place of 44.

## Sandbox

`agac tune --sandbox` runs the loop on the output of sandbox runs, with the mock and a rule-based tuner. It makes no model call. The answers of the mock do not depend on the prompt, so a sandbox tuning cannot find a better prompt. Use it to test the wiring offline: the records, the rounds, the files and the refusals. See [Sandbox](../reference/cli/tune.md#sandbox).

## Limits

- A tuning changes one action. To tune several actions, tune them one at a time, in the order of the workflow. Accept each proposal and run again before you tune the next action, because its input comes from the earlier action.
- The tuner changes the prompt only. It does not change few-shot examples in other files, the output schema or the model.
- `--accept` writes only a prompt that is the text of exactly one `prompt_store/` block. If an include builds the prompt, copy `prompt.txt` into it manually.
- The held-back records are few, so a small difference between two scores can be chance. For a firm comparison on all records, accept the prompt, run again with `--rerun` and use `agac traces --diff ... --stats`.

## See Also

- [tune Command](../reference/cli/tune.md): the options, the output, the proposal files and the errors
- [Prompt Evaluation](./prompt-evaluation.md): measure a prompt on a fixed set of inputs across several models
- [Expectations](../reference/validation/expectations.md): the rules that score each answer
- [traces Command](../reference/cli/traces.md): compare two runs of an action
