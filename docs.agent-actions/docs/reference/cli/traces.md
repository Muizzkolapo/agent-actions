---
title: traces Command
description: Print the prompt, the context and the response that each record of an action used
sidebar_position: 7
---

# traces Command

The `traces` command prints prompt traces as plain text. For each record, a trace contains the prompt that the action sent, the context of the prompt, and the response that came back. Filters select the traces: an action, a record, a vendor, a model, a run, the length of the answer or of the prompt, and words in the text.

```bash
agac traces -w <workflow-name> [options]
```

The store keeps this text compressed. Thus `sqlite3` shows the `compiled_prompt`, `llm_context` and `response_text` columns as blobs. Read them with this command. The command opens the store read-only.

## Options

| Option | Description |
|--------|-------------|
| `-w, --workflow TEXT` | The workflow name: the name of its configuration file (required). `-a` names the same option. |
| `--sandbox` | Read the output of sandbox runs (`agac run --sandbox`) in place of the output of real runs. See [Sandbox Runs](../../guides/sandbox.md) |
| `-A, --action TEXT` | Only the traces of this action. Give `-A`, or one of the filters below, or both. |
| `--record TEXT` | Only the traces of this record. Give its `target_id` (or its `parent_target_id` if an expansion produced the record), or its `source_guid`. |
| `--vendor TEXT` | Only the traces of this vendor, such as `openai`. Case does not matter. |
| `--model TEXT` | Only the traces of this model, such as `gpt-6-luna`. Case does not matter. |
| `--run-mode [online\|batch]` | Only the traces of online calls, or of batch calls. |
| `--run TEXT` | Which run. `current` (the default) shows the traces of the answers that stand. `all` shows every run that the store keeps. To show one run, give its run id, its label, or enough of its last characters to name one run. See [Which Run](#which-run). |
| `--empty` | Only the answers with no words in them. The store keeps a response as JSON, so `""`, `[]`, `[{}]` and `{"summary": ""}` are empty. |
| `--unanswered` | Only the calls that have no response recorded: a batch that is still out, a call that failed, or a run that stopped before the answer came. |
| `--min-length INTEGER` | Only answers of at least this many characters, as stored. |
| `--max-length INTEGER` | Only answers of at most this many characters, as stored. An empty answer is stored as JSON, so use `--empty` to find empty answers. |
| `--min-prompt-length INTEGER` | Only prompts of at least this many characters. |
| `--max-prompt-length INTEGER` | Only prompts of at most this many characters. |
| `--grep TEXT` | Only traces whose text contains this text. Case does not matter. The command reads the text as it shows it: a JSON response or context is decoded, and its keys are not searched. |
| `--grep-in [prompt\|context\|response]` | Where `--grep` looks. Give it more than one time for more than one place. The default is all three. |
| `--list` | Print one line for each trace in place of its text, then a count. |
| `--count` | Print only the number of traces that match. |
| `--runs` | List the runs that wrote traces, newest first: the run id, its label, the number of traces and the time of the first one. `-A` narrows the list to one action. Takes `--json`. |
| `--json` | Print the traces as a JSON list |

All filters must match (AND). A length is the length of the text before the store compressed it. Give one of `--list`, `--count` and `--json`, or none of them for the full text.

Without `-w`, the command stops with exit code 2 and prints `Error: Missing option '-w' / '--workflow' / '-a'.` Without `-A` and without a filter, the command stops with exit code 2 and prints `Error: Give -A/--action, or a filter such as --vendor or --empty`. See [The Workflow and the Action](./index.md#the-workflow-and-the-action).

## Which Run

A run that answers an action again keeps the traces of the earlier run, so the store can hold several runs of an action. Storage maintenance removes old ones. See [Prompt Traces](../data-io/prompt-traces.md#how-long-traces-are-kept).

`--run current`, the default, shows the traces of the answers that stand now:

- A trace is current when the record that it answered is stored now. Every attempt of that record is current, also the repair rounds of a batch that a later run collected.
- A record with no stored answer shows the traces of its newest prompt when it is still open (failed, exhausted, a batch still out, or not processed), or when that prompt is in the newest run of the action. A failed call thus shows, and a record that a later run replaced does not.
- A run that asked a record again but got no answer leaves the stored answer current.

`--run all` shows every trace that the store keeps. `--run <run>` shows the traces of one run. Each line of `--list` ends with the run id and its label.

A label is a name that you give a run: `agac run --label baseline` (or `agac retry --label`). It need not be unique. A label names every run that carries it, and `--run <label>` reads all of them, with a note on stderr when there are several. Under `agac run --wait`, each pass is a run with the label, so a batch's submit pass and its collect passes are read together. Give each command its own label to keep two commands apart. `--runs` lists the runs with their labels.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | The command read the store. This includes no match: the command then prints `No prompt traces ...` on stderr, `[]` with `--json`, or `0` with `--count`. |
| 1 | The command could not read the traces. For example, the workflow has no store, or the store cannot be read. |
| 2 | A usage error: an option is missing or blank, two options contradict each other, or `--run` names no run |

To stop a script when it finds bad answers, use `--count`. Exit code 1 then means that the check itself failed:

```bash
empty=$(agac traces -w my_workflow -A classify_issue --empty --count) || exit 1
if [ "$empty" -gt 0 ]; then
  echo "$empty records got an empty answer"
  exit 1
fi
```

## Examples

```bash
# The current traces of an action
agac traces -w my_workflow -A classify_issue

# Every trace of an action, in every run that the store keeps
agac traces -w my_workflow -A classify_issue --run all --list

# The runs that the store keeps, with their labels
agac traces -w my_workflow --runs

# The traces of the run labelled baseline
agac traces -w my_workflow -A classify_issue --run baseline --list

# One record's traces, all attempts
agac traces -w my_workflow -A classify_issue --record <target_id>

# The empty answers of every action, one line each
agac traces -w my_workflow --empty --list

# The calls of one run that have no answer yet
agac traces -w my_workflow --run <run_id> --unanswered --list

# The traces of one model
agac traces -w my_workflow --vendor openai --model gpt-6-luna --list

# The responses that mention a refund
agac traces -w my_workflow -A classify_issue --grep refund --grep-in response

# A JSON list, for a script
agac traces -w my_workflow -A classify_issue --json
```

`--list` prints one line for each trace, then a count:

```text
classify_issue  <target_id>  attempt 0  openai gpt-6-luna  online  412 chars  <run id>
classify_issue  <target_id>  attempt 0  openai gpt-6-luna  online    4 chars  <run id>
classify_issue  <target_id>  attempt 0  openai gpt-6-luna  batch     0 chars  <run id>
3 traces (1 empty, 1 unanswered)
```

The command prints each trace in this format:

```text
=== classify_issue record <target_id> attempt 0 (openai gpt-6-luna) ===
--- PROMPT ---
<the prompt the record was sent>
--- CONTEXT ---
<the context it was rendered from, or (none)>
--- RESPONSE ---
<the response, or (none) if it has not arrived>
```

A record that [`expect:`](../validation/expectations.md) repaired has one trace for each attempt, online and in batch. Attempt 0 is the first prompt. Each attempt after it is the prompt that the call sent, next to the response that the call got.

After a failed rule, the prompt depends on the repair setting:

- Under `repair: auto`, the prompt has the previous response and the failed rules added at the end.
- Under `repair: retry`, the prompt is the original prompt again.
- Under a `prompt:` of your own, the prompt is your template.

After a schema failure, the prompt follows `structural:`. By default, `structural:` sends the original prompt again.
The response that was sent on, with its verdict, is on the attempt that got it. That attempt is the last one, or the one before it when a repair call failed.
In a batch run, each repair round writes the prompt that the round sent. The last attempt holds the response that was sent on.

## Errors

| Message | Cause |
|---------|-------|
| `No store for workflow '<name>' at <path>` | The workflow did not run. Thus it has no store. Exit code 1. |
| `No prompt traces for action '<action>' in <path>` | The action wrote no traces. The action is a tool action that runs over a whole file (`granularity: file`), or it did not run, or `--fresh` cleared its traces. Exit code 0. |
| `No prompt traces for action '<action>' with <filters> in <path>` | No trace matches the filters. The message names each filter that you gave. Exit code 0. |
| `--run <run> matches no run with traces. Runs with traces, newest first: ...` | No run with traces has this id or ends with these characters. The message lists the runs (at most 10). |
| `--run <run> names more than one run: ...` | More than one run ends with these characters. The message lists them. Give more of the run id. |
| `--run <label> names <n> runs; reading all of them: ...` | A note on stderr, not an error: more than one run has this label, and the command reads them all. |
| `--runs lists runs; ...` | `--runs` takes `-A` and `--json` only. |
| `<option> needs a value` | An option such as `-A`, `--record` or `--vendor` was given a blank value. |
| `--min-length <n> is above --max-length <m>` | The two bounds leave no length. The same is true for the prompt bounds. |
| `--grep-in needs --grep` | `--grep-in` was given without `--grep`. |
| `--empty and --unanswered cannot be used together` | Give one of the two. |
| `Give one of --list, --json and --count` | Give one of the three. |

For the contents of a trace and when it is cleared, see [Prompt Traces](../data-io/prompt-traces.md).
