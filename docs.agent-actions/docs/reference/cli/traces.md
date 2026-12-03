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
| `--record TEXT` | Only the traces of this record. Give its `target_id` (or its `parent_target_id` if an expansion produced the record), or its `source_guid`. The `source_guid` stays the same from run to run. |
| `--vendor TEXT` | Only the traces of this vendor, such as `openai`. Case does not matter. |
| `--model TEXT` | Only the traces of this model, such as `gpt-6-luna`. Case does not matter. |
| `--run-mode [online\|batch]` | Only the traces of online calls, or of batch calls. |
| `--run TEXT` | Which run: `current` (the default), `all`, or a run id. For a run id, its last 8 characters are enough. See [Which Run](#which-run). |
| `--min-length INTEGER` | Only answers of at least this many characters. |
| `--max-length INTEGER` | Only answers of at most this many characters. `--max-length 0` finds the empty answers, and the calls that got no answer. |
| `--min-prompt-length INTEGER` | Only prompts of at least this many characters. |
| `--max-prompt-length INTEGER` | Only prompts of at most this many characters. |
| `--grep TEXT` | Only traces whose text contains this text. Case does not matter. |
| `--grep-in [prompt\|context\|response]` | Where `--grep` looks. Give it more than one time for more than one place. The default is all three. |
| `--list` | Print one line for each trace in place of its text, then a count. |
| `--json` | Print the traces as a JSON list |

All filters must match (AND). A length is the length of the text before the store compressed it.

Without `-w`, the command stops with exit code 2 and prints `Error: Missing option '-w' / '--workflow' / '-a'.` Without `-A` and without a filter, the command stops with exit code 2 and prints `Error: Give -A/--action, or a filter such as --vendor or --max-length`. See [The Workflow and the Action](./index.md#the-workflow-and-the-action).

## Which Run

A record can have traces from more than one run. For example, `agac retry` asks some records again and keeps the traces of the others.

- `--run current` (the default) shows, for each record, the traces of the newest run that answered it. Every attempt of that run is shown. A record that the newest run did not answer shows its traces from the run before.
- `--run all` shows every trace that the store keeps.
- `--run <run id>` shows the traces of one run. Each line of `--list` ends with the run id.

An action that runs again over every record clears its older traces, and storage maintenance prunes old traces. See [Prompt Traces](../data-io/prompt-traces.md) for when traces are cleared.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | The command found one or more traces |
| 1 | No trace matches, or the workflow has no store |
| 2 | A usage error: an option is missing, two options contradict each other, or `--run` names no run |

When you look for bad answers, exit code 1 is the good result. A script can stop on it:

```bash
if agac traces -w my_workflow -A classify_issue --max-length 0 --list; then
  echo "Some records got an empty answer"
  exit 1
fi
```

## Examples

```bash
# Every trace of an action
agac traces -w my_workflow -A classify_issue

# One record's traces, all attempts
agac traces -w my_workflow -A classify_issue --record <target_id>

# The empty answers of every action, one line each
agac traces -w my_workflow --max-length 0 --list

# The traces of one model, in every run that the store keeps
agac traces -w my_workflow --vendor openai --model gpt-6-luna --run all --list

# The responses that mention a refund
agac traces -w my_workflow -A classify_issue --grep refund --grep-in response

# A JSON list, for a script
agac traces -w my_workflow -A classify_issue --json
```

`--list` prints one line for each trace, then a count:

```text
classify_issue  <target_id>  attempt 0  openai gpt-6-luna  online  412 chars  <run id>
classify_issue  <target_id>  attempt 0  openai gpt-6-luna  online    0 chars  <run id>
2 traces (1 with an empty answer)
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
| `No store for workflow '<name>' at <path>` | The workflow did not run. Thus it has no store. |
| `No prompt traces for action '<action>' in <path>` | The action wrote no traces. The action is a tool action that runs over a whole file (`granularity: file`), or it did not run, or `--fresh` cleared its traces. |
| `No prompt traces for action '<action>' with <filters> in <path>` | No trace matches the filters. The message names each filter that you gave. Try `--run all` to look at older runs too. |
| `--run <run> matches no run with traces. Runs with traces, newest first: ...` | No run with traces has this id or ends with these characters. The message lists the runs (at most 10). |
| `--run <run> names more than one run. ...` | More than one run ends with these characters. Give more of the run id. |
| `--min-length <n> is above --max-length <m>` | The two bounds leave no length. The same is true for the prompt bounds. |
| `--run needs a run id, 'current' or 'all'` | `--run` was given an empty value. |
| `--grep-in needs --grep` | `--grep-in` was given without `--grep`. |
| `--list and --json cannot be used together` | Give one of the two. |

For the contents of a trace and when it is cleared, see [Prompt Traces](../data-io/prompt-traces.md).
