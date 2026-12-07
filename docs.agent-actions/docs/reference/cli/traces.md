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
| `--grep TEXT` | Only traces whose text contains this text. Case does not matter. The command reads the text as it shows it: a JSON response or context is decoded, and its keys are not searched. The prompt is searched as written. |
| `--grep-in [prompt\|context\|response]` | Where `--grep` looks. Give it more than one time for more than one place. The default is all three. |
| `--list` | Print one line for each trace in place of its text, then a count. |
| `--count` | Print only the number of traces that match. |
| `--runs` | List the runs that wrote traces, newest first: the run id, its label, the number of traces and the time of the first one. `-A` narrows the list to one action. Takes `--json`. |
| `--diff A B` | Compare two runs of the action that `-A` names. See [Compare Two Runs](#compare-two-runs). |
| `--stat` | With `--diff`: print only the summary. |
| `--stats` | With `--diff`: test whether each metric moved by more than chance, and print the metric table. See [Is the Change Real?](#is-the-change-real). |
| `--margin SIZE` | With `--stats`: how far a rate with a direction may move the bad way, in points (`0.03` = 3 points). Adds a non-inferiority verdict. |
| `--fail-on [inferior\|worse]` | With `--stats`: exit 1 when a metric fails, 2 when there are too few pairs to judge. See [Directions, Margins and a CI Gate](#directions-margins-and-a-ci-gate). |
| `--all` | With `--diff`: print the unchanged pairs too. |
| `--diff-context` | With `--diff`: compare the context of each prompt too. |
| `--exit-code` | With `--diff`: exit 1 when a pair changed, as `git diff --exit-code` does. |
| `--save-run PATH` | Save the traces that `--run` selects for `-A` to a file, for a later `--diff`: the current traces, or one run (not `--run all`). A path that ends in `.gz` (any case) is compressed. It takes no `--json`, `--list`, `--count` or `--runs`. |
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

## Compare Two Runs

`--diff A B` pairs the records of two runs of one action and shows what changed in each pair: the model, the prompt and the answer.

```bash
agac traces -w my_workflow -A classify_issue --diff previous current
```

Each side is one of these:

- `current`: the current traces of the action (see [Which Run](#which-run)).
- `previous`: the run before the newest run that wrote traces for the action. A pass that prepared no record of the action, such as a collect pass of `agac run --wait` that wrote only repair attempts, counts with the run it finished, so `--diff previous current` compares two commands, not two passes of one.
- A run id, a label, or the last characters of a run id.
- A file that `--save-run` wrote.

How records pair:

1. Each side keeps the last attempt of each record: the answer that was sent on.
2. Records pair by `source_guid`, which stays the same from run to run.
3. When one `source_guid` has several records in a run (an expansion), they pair by their order in the run. The output marks such a pair `paired by position`.
4. A record in one run only is reported as `only in A` or `only in B`. For example, a guard filtered it in one run.

What the diff shows for each pair:

- The prompt: a unified diff, with 3 lines of context.
- The answer: when both answers are JSON objects, each field that was added, removed or changed. A long text field gets a line diff. Any other answer gets a unified diff of its text. A call with no answer shows `(no answer)`, and a capped field shows `(truncated)`.
- The context of the prompt, with `--diff-context` only.

The command prints a summary, then each pair that changed:

```text
--- A: run_my_workflow_7e20a913 (baseline)
+++ B: current
  40 pairs: 31 prompt changed, 12 answer changed, 0 model changed, 9 unchanged, 0 only in A, 0 only in B
  model: anthropic claude-haiku-5-5 in both runs

=== record <target_id> (source <source_guid>) prompt changed, answer changed ===
--- prompt
@@ -1,3 +1,3 @@
-Answer the question from the source text.
+Answer the question from the source text only. If the text does not answer it, say so.
--- answer
  answer: "The USB-C port and the HDMI port." -> "The USB-C port."
```

`--stat` prints only the summary, and `--all` adds the unchanged pairs. The filters (`--record`, `--vendor`, `--model`, `--grep` and the others) keep the pairs whose record matches on either side. `--json` prints one object: the two sides, the summary counts, and the list of the pairs that changed, each with its status and its diffs. `--all` adds the unchanged pairs to the list, and `--stat` leaves the list out.

To keep a baseline past retention, or in a CI job that starts with an empty store, save a run to a file and compare with it later:

```bash
agac traces -w my_workflow -A classify_issue --run baseline --save-run baseline.json.gz
agac traces -w my_workflow -A classify_issue --diff baseline.json.gz current
```

The file is versioned JSON (`schema_version`), read as gzip by its first bytes whatever its name. A file of another version is refused, with its version named.

`--diff` exits 0 when it ran, whether or not a pair changed. `--exit-code` makes a change exit 1, and a diff that could not run (a side with no traces, a store that cannot be read) exit 2, so a CI step can tell them apart. Use it for a step that must not change, such as a tool action. A model rarely gives the same answer twice, so a gate on a model's answers needs a statistic, not `--exit-code`.

## Is the Change Real?

`--diff` shows what changed, record by record. `--stats` answers the next question: across all the records, did the change move a field or the answer by more than chance?

```bash
agac traces -w my_workflow -A classify_issue --diff baseline current --stats
```

```text
--- A: run_my_workflow_1a2b3c4d (baseline)
+++ B: current
  60 pairs; p-values corrected (benjamini-hochberg); a change is named when its corrected p-value is below 0.05

  metric              kind     pairs  changed      A      B     effect  95% interval                   p  corrected  change
  answer.length       number      60     100%  227.2  271.7     +44.45  [+26.57, +62]             0.0001    0.00035  up
  field.urgent        boolean     60      38%  10.0%  38.3%  +28.3 pts  [+15.0 pts, +41.7 pts]  0.000488    0.00114  up
  field.severity      label       60      63%   high   high       0.15  -                          0.222      0.389
  answer.empty        boolean     60       0%   0.0%   0.0%   +0.0 pts  [+0.0 pts, +0.0 pts]           1          1
  not measured: field.tags (holds lists or objects, which have no automatic metric)
```

Each metric gets one value for each pair of records, from the pairs that `--diff` makes. The metrics are:

| Metric | Kind | Effect | Test |
|--------|------|--------|------|
| `answer.empty` | boolean | change in the rate of answers with no words, no response, or no text from the provider | exact McNemar test on the pairs that flipped |
| `answer.parse_error` | boolean | change in the rate of answers that the model wrote but agac could not read as JSON | exact McNemar test |
| `answer.length` | number | mean change in the stored length | paired sign-flip permutation test |
| `rule.all` | boolean | change in the rate of records that passed every error rule of `expect:` | exact McNemar test |
| `rule.<id>` | boolean | change in the pass rate of one `expect:` rule; a pair where either side skipped the rule is left out. A rule with the id `all` has no row of its own, since `rule.all` names every rule: give it another id to compare it | exact McNemar test |
| `field.<name>`, true or false | boolean | change in the rate of true | exact McNemar test |
| `field.<name>`, a number | number | mean change, B minus A; a NaN, infinite or too large value leaves its pair out, and a field whose values overflow when compared is not measured | paired sign-flip permutation test |
| `field.<name>`, at most 10 distinct short values | label | distance between the shares of each value, 0 to 1; no interval | paired permutation test |
| `field.<name>`, other text | text | mean change in length; `--json` adds the median similarity | paired sign-flip permutation test |

The rule metrics read the `expect:` verdict that each answer carries, so an `llm_judge` rule is compared without calling the judge again. A rule whose definition differs between the runs is named under the table: its two pass rates check different things. The verdict is not measured as a field.

A field that holds lists or objects, or values of more than one type, is listed as not measured, and so are the fields of an answer that is a list of several objects.

How to read the table:

- `changed` is the share of pairs whose value differs. `A` and `B` are the rate, the mean, or the most common value in each run.
- The effect and its 95% interval come first. A significant but tiny change is shown as tiny. A label has no interval: its distance is never below 0, so an interval would leave out 0 even for a chance change. Read its p-value.
- One table tests many metrics, so the p-values are corrected (Benjamini-Hochberg). The `change` column names a change only when its corrected p-value is below 0.05: `better` or `worse` for a metric with a direction, `up` or `down` for one without. The tested metrics are ranked by the corrected p-value.
- Under 20 pairs, the table shows the effects with no interval and no test, and says that the sample is too small. A field with a value on both sides in fewer than 20 pairs is not tested either, and a `not tested` line under the table says so.
- The tests use 10,000 seeded resamples, so the same two runs always give the same numbers with the same agac version. Each metric has its own seed: a new metric leaves the raw p-value and the interval of the others as they were, but the corrected p-values depend on how many metrics there are.

A test says that a change is unlikely to be chance. It does not say that the change is better: your `expect:` rules and a person decide that. A sandbox run answers at random, so its statistics test the connections, not the prompt.

`--stats --json` prints the report as versioned JSON (`schema_version`), for a script. The **Compare runs** view of [`agac docs`](./utilities.md#docs) shows the same report. `--stats` takes the filters, which keep the pairs whose record matches on either side, and no `--stat`, `--all`, `--diff-context` or `--exit-code`.

### Directions, Margins and a CI Gate

A metric has a direction: `higher_is_better`, `lower_is_better` or `none`. `answer.empty` and `answer.parse_error` are lower-is-better, and `rule.all` and each `rule.<id>` are higher-is-better. The other metrics have no direction until [the compare: block](#the-compare-block) gives them one: they are reported as `up` or `down` and never fail a gate.

"Not significant" does not mean "no worse". `--margin <size>` asks the question that a model swap needs: did each rate with a direction move the bad way by less than the margin? The margin is in points of the rate: `0.03` is 3 points. Each such rate gets one verdict:

| Verdict | Rule |
|---------|------|
| `non-inferior` | The whole 95% interval is on the good side of the margin. |
| `inferior` | The whole 95% interval is past the margin, the bad way. |
| `inconclusive` | The interval crosses the margin. A line under the table gives about how many pairs would decide it, at the spread seen. |

`--fail-on` turns the table into a CI gate:

```bash
agac traces -w my_workflow -A classify_issue --diff baseline.json.gz current --stats --margin 0.03 --fail-on inferior
```

- `--fail-on inferior` exits 1 when a rate is `inferior`. It needs `--margin`. An `inconclusive` rate does not fail it.
- `--fail-on worse` exits 1 when a metric with a direction is significantly worse after the correction. It needs no margin.
- The failing metrics are named on stderr. The table, or the JSON with `--json`, is printed first.
- With fewer than 20 pairs, `--fail-on` exits 2: it cannot judge, and a gate that judged nothing must not pass. `--fail-on inferior` also exits 2 when no metric got a verdict, for example when the only margin is on a label or on a metric with no direction.

### The compare: Block

An action's `compare:` block sets how `--stats` compares two runs of it, so a CI gate needs no flags. A `compare:` block in `defaults:` applies to every action. An action's block merges over it key by key, and its `metrics` merge by name.

```yaml
defaults:
  compare:
    margin: 0.03                  # every rate with a direction: 3 points
    fail_on: inferior

actions:
  - name: triage
    schema: triage
    compare:
      exclude: [debug_notes]      # a field, or a metric such as answer.length
      metrics:
        - name: score             # a field of the schema: score, or field.score
          direction: higher_is_better
          margin: 0.5             # in the field's own unit
        - name: rule.clear
          direction: none         # a warn rule: report it, never fail on it
        - name: summary
          kind: text              # in place of the kind that its schema or values give
      alpha: 0.01
      min_pairs: 30
      correction: holm            # or benjamini-hochberg (the default)
```

| Key | Meaning |
|-----|---------|
| `exclude` | Fields or metric names to leave out. The table lists each one as not measured. |
| `metrics` | For each named metric (a field, `answer.*`, `rule.*`, or `metric.<name>` for [a metric of your own](#metrics-of-your-own)), a `direction` (`higher_is_better`, `lower_is_better` or `none`), a `margin`, and for a field a `kind` (`boolean`, `label`, `number` or `text`). `score` and `field.score` name the same metric, and their settings merge. A label takes no direction: its shares have no better or worse way to move. |
| `margin` | The margin of each rate with a direction, in points. A number's margin is in its own unit, so it is set on the metric. |
| `fail_on` | `inferior` or `worse`: make `--stats` a gate. The `--fail-on` flag wins. |
| `alpha` | The corrected p-value below which a change counts (default 0.05). |
| `min_pairs` | The fewest pairs a metric needs for a test (default 20). `--fail-on` exits 2 below it. |
| `correction` | `benjamini-hochberg` (the default, false discovery rate) or `holm` (family-wise error, stricter). |

The `--margin` and `--fail-on` flags win over the block. A field's kind comes from its schema when the schema declares one: `boolean` is boolean, `integer` and `number` are number, and a field with `enum` is a label. A plain `string` is a label or text from its values, as before. A `kind` in `compare:` wins over both, and a field whose values do not fit its kind is listed as not measured.

Preflight refuses a name that is a metric of no action that carries it, and lists the metrics the action has. It also refuses a direction on a field that is a label by its schema (`enum`) or its `kind`; a label found from its values reports its direction as ignored. A field is known from the action's schema, and a rule from its `expect:` block. A `compare:` edit is not an edit of the action: it runs nothing again. When the workflow config cannot be loaded, `--stats` says so on stderr and uses the defaults.

### Metrics of Your Own

A decorated function in the workflow's tools adds a metric. agac pairs the records and runs the statistics; the function only scores one record:

```python
from agent_actions import compare_metric


@compare_metric(kind="number", description="Citations in the reply", direction="higher_is_better")
def citations(record):
    return record["answer"]["reply"].count("[")
```

Name it in the action's `compare:` block as `metric.<name>`. It runs only for the actions that name it, so a function written for one action's fields never sees another's:

```yaml
    compare:
      metrics:
        - name: metric.citations
          margin: 0.5             # optional, as for any metric
```

- The function gets `{"answer": ..., "context": ...}`: the parsed answer, with no `expect` verdict, and the context block the trace stored (the observed fields that the prompt did not print, with `context_block: auto`). It returns one value of its `kind`: `boolean`, `label`, `number` or `text`.
- It must be pure: it calls no model, so it costs nothing and gives the same value every time. A score that needs a model is an `llm_judge` rule, and its kept verdict is compared as `rule.<id>`.
- `description` is required: the table and the report show it. `direction` defaults to `none`; a `compare:` entry can change it. A `label` metric takes no direction. `name=` (the function's name by default) is one word of letters, digits, `_` and `-`, without the `metric.` prefix.
- Each call gets its own copy of the record, so a function that changes its record changes no other metric's.
- A pair where the function raises, or returns no value, is left out. The report counts the errors and names the first one. A metric that raised on every pair is listed as not measured, with that error.
- agac imports a tools file that uses `@compare_metric`, as it does for `@udf_tool` and `@expectation_check`. An action knows only the metrics of the files under its own `tool_path`. Preflight refuses a `metric.<name>` that no file there defines.
- Two functions that claim one name stop discovery, as two tools of one name do. A file that fails to import takes back the metrics it registered.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | The command read the store. This includes no match: the command then prints `No prompt traces ...` on stderr, `[]` with `--json`, or `0` with `--count`. |
| 1 | The command could not read the traces. For example, the workflow has no store, or the store cannot be read. |
| 2 | A usage error: an option is missing or blank, two options contradict each other, `--run` names no run, or `-A` names no action with traces in the store |

With `--diff --exit-code`, exit code 1 means that a pair changed, and a diff that could not run exits 2. With `--stats --fail-on`, exit code 1 means that a metric failed the gate, and too few pairs to judge exits 2.

To stop a script when it finds bad answers, use `--count`. A nonzero exit code then means that the check itself failed: 1 for a store that cannot be read, 2 for a usage error such as a misspelled action:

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
| `-A <action> names no action with traces in <path>. Actions with traces: ...` | The store holds no trace of this action. The name is misspelled, or the action is a tool action that runs over a whole file (`granularity: file`), or it did not run, or `--fresh` cleared its traces. The message lists the actions that have traces. Exit code 2. |
| `No prompt traces for action '<action>' in <path>` | The action has traces, but none is current: `--run current` (the default) found no answer that stands and no open record. Give `--run all` to see the older traces. Exit code 0. |
| `No prompt traces for action '<action>' with <filters> in <path>` | No trace matches the filters. The message names each filter that you gave. Exit code 0. |
| `--run <run> matches no run with traces. Runs with traces, newest first: ...` | No run with traces has this id or ends with these characters. The message lists the runs (at most 10). |
| `--run <run> names more than one run: ...` | More than one run ends with these characters. The message lists them. Give more of the run id. |
| `--run <label> names <n> runs; reading all of them: ...` | A note on stderr, not an error: more than one run has this label, and the command reads them all. |
| `--runs lists runs; ...` | `--runs` takes `-A` and `--json` only. |
| `--diff compares one action with itself: give -A` | `--diff` without `-A`. |
| `--diff needs two different runs; ...` | The two sides name the same run. |
| `'previous' is the run before the newest run of '<action>', ...` | The store holds fewer than two runs of the action; a collect pass counts with the run it finished. Name the runs, or give a saved run file. |
| `<side> holds no traces of '<action>': the run did not answer it. ...` | The run did not answer the action, so it has nothing to compare. Answer it again with `agac run --rerun <action>`. Exit code 1. |
| `<path> is a saved run of schema_version <n>; ...` | The file was saved by another version of agac. |
| `--save-run saves one run: ...` | `--save-run` with `--run all`. A saved file is one side of a diff, which keeps one answer for each record. |
| `--save-run writes a file; ...` | `--save-run` with `--json`, `--list`, `--count` or `--runs`. |
| `<option> needs a value` | An option such as `-A`, `--record` or `--vendor` was given a blank value. |
| `--min-length <n> is above --max-length <m>` | The two bounds leave no length. The same is true for the prompt bounds. |
| `--grep-in needs --grep` | `--grep-in` was given without `--grep`. |
| `--empty and --unanswered cannot be used together` | Give one of the two. |
| `Give one of --list, --json and --count` | Give one of the three. |

For the contents of a trace and when it is cleared, see [Prompt Traces](../data-io/prompt-traces.md).
