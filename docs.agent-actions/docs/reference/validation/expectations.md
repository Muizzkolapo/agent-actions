---
title: AI Expectations
sidebar_position: 3
---

# AI Expectations

Schema validation finds structural problems, for example missing fields and wrong types. It cannot find semantic problems. A summary can be a string with a perfectly correct type and still give an incorrect statement of the source. A generated question can match its schema and still have no answer in the material that it was supposed to be grounded in.

`expect:` adds a validation layer on top of the schema and the guards. The layer has two kinds of checks:

- **Deterministic checks:** length, forbidden phrases, allowed values and regex.
- **LLM-judged checks (`llm_judge`):** These checks ask a model if a value satisfies an arbitrary natural-language rule. Optionally, the check grounds the value against the output of other actions.

You decide how much authority these results have:

- **Under `repair: none`**, the results are only a report. The verdict goes with the record and blocks nothing. If you want the verdict to gate a record, use it with a [guard](../execution/guards.md). The run still shows how many records failed. The line of the action changes to `⚠` and ends with `— N failed their checks`. [`agac dispositions`](../cli/dispositions.md) counts these records under **Failed checks**.
- **Under a repair policy**, the same rules start [regeneration](#repairing-instead-of-observing). They can also make a record a tombstone or halt the run immediately.

## Quick example

```yaml
- name: summarize_article
  dependencies: [extract_article]
  schema: summary_schema
  prompt: $prompts.Summarize
  context_scope: { observe: [extract_article.body] }
  expect:
    repair: none
    judge_budget: 200
    expectations:
      - id: summary_present
        type: not_null
        field: summary

      - id: summary_length
        type: word_count_between
        field: summary
        params:
          min: 20
          max: 200
        severity: warn

      - id: no_hedging_language
        type: no_forbidden_phrases
        field: summary
        params:
          phrases: ["it seems", "possibly", "may or may not"]
        severity: warn

      - id: summary_grounded
        type: llm_judge
        field: summary
        severity: info
        params:
          votes: 3
          context:
            - extract_article.body
          rule: >
            The summary only states facts present in the grounding text and
            does not introduce claims the source does not support.
```

Each `expect:` entry runs after schema validation succeeds. It runs against the same record that schema validation accepted. The `expect:` block does not change the request to the LLM. It only judges the response.

:::note[Start with `repair: none`]
The example above uses observe mode. Observe mode runs the checks, attaches the verdict and continues. It costs nothing more than the checks, and it changes no behavior. Thus observe mode is the correct way to learn what your rules find before the rules can regenerate output. To enforce the rules, see [Repairing instead of observing](#repairing-instead-of-observing).
:::

:::note[Every form of `expect:`, run through the real preflight]
`tests/integration/fixtures/expectation_authors` contains seventeen small projects. Each project shows one way to write this block:

- Thirteen projects are accepted. They include inline rules, a named `suite:`, rules on a schema field and `llm_judge` with `votes:`. They also include a judged `context:` under batch, a `row_condition` and a custom check.
- Four projects are refused. They cover an unreachable nested selector, a flat-shape argument, `severity: fail` and `repair` at file granularity.

`tests/integration/test_expectation_authors.py` sends each project through `WorkflowInspector`. This is the same preflight that `agac inspect` runs. The test pins the exact refusal phrase for each refused form. These tests are the fastest way to see if Agent Actions accepts a shape, and what the framework says when it refuses the shape.
:::

## The `expect:` block

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `expectations` | list | — | Inline list of expectation entries. You cannot write it beside `suite` in one block. A list on an action replaces a `suite` of `defaults:`. See [Setting it once for a workflow](#setting-it-once-for-a-workflow). If you omit both keys, Agent Actions reads the schema file of the action |
| `suite` | string | — | The name of a file in the schema path that holds rules. You use it in place of an inline list. The rules are on its fields, in its own `expectations:` block, or in the two places (see [Rules in the schema file](#rules-in-the-schema-file)) |
| `repair` | string or mapping | `auto` | How the model generates the output again after a **rule** failure: `none` (observe), `retry` (send the original prompt again), `auto` (send it again with composed feedback), or `{prompt: $wf.X}` (an authored template that holds the same failure list) |
| `structural` | string or mapping | `retry` | How the model generates the output again after a **schema** failure. The values are the same four values, but not `none`. See [Re-roll or steer](#re-roll-or-steer) |
| `max_iterations` | integer 1–10 | `3` | The total number of generations for each record, including the first. If you set it explicitly with `repair: none`, it is a configuration error, not a setting that does nothing |
| `on_exhausted` | string | `return_last` | The result when no iterations remain: `return_last`, `fail`, or `raise`. The same rule applies: do not set it under `repair: none` |
| `judge_budget` | integer ≥ 1 | no limit | The maximum number of values that the `llm_judge` rules of this action may send to the judge in the full run. One value counts once, whatever `votes` is |
| `judge_mode` | string | the run mode of the action | How Agent Actions sends the `llm_judge` calls of the action: `batch` (as batches of their own, see [Judging in batch](#judging-in-batch)) or `online`. Set `online` to keep the judge calls of a batch action online. `batch` on an online action is a preflight defect |

Each entry in `expectations:` (or in a suite file) has this shape:

| Key | Required | Purpose |
|-----|----------|---------|
| `id` | no | A stable identifier. If you omit it, Agent Actions derives it from the type and the content of the rule |
| `type` | yes | A registered deterministic type, or `llm_judge` |
| `field` | yes* | The [field selector](#field-selectors) that this rule reads. When the rule is [declared on a field](#rules-in-the-schema-file), omit it. Agent Actions refuses it there, because the field already names what the rule tests. `expression` never takes a `field` |
| `params` | no | The arguments for this `type`, for example `min`/`max`, `phrases`, `rule`, `votes`, and the universal [`row_condition`](#row-conditions) |
| `severity` | no | `error` (default), `warn`, or `info`. See [Severity](#severity) |
| `hint` | no | The text that tells the model how to fix the output when `repair: auto` generates the output again |

These six keys are the full vocabulary. Agent Actions refuses, by name, any other key at the top level of a rule. Thus a mistyped `sevrity:` is an error at load. It is not an argument that the type does not recognize. Arguments that are specific to a type always go under `params:`.

Rules come from three sources. Thus the block of an action does not always show which rules the action gets. [`agac expect list`](../cli/expect.md) resolves the rules in the same way as the runner. It prints the rules that would run:

```bash
agac expect list -w my_workflow -A summarize
```

## Deterministic expectation types

| Type | Params | Checks |
|------|--------|--------|
| `not_null` | — | The value is not `None` and is not an empty string, list or dict |
| `no_null_fields` | `exclude` (list) | **Record-scoped**. No field in the full record is `None`. It takes no `field:`. `exclude` waives the fields that can correctly be null. Null is not the same as empty. An empty string is a value that the model chose. To reject an empty value on a named field, use `not_null` |
| `item_count` | `equals`, `min`, `max` (numbers) | The length of a list field |
| `word_count_between` | `min`, `max` (numbers) | The word count, with words split at whitespace |
| `word_count_ratio` | `max_ratio` (number) *(required)* | The ratio of the longest word count to the shortest word count in a list of items is not more than `max_ratio`. It finds one option in a list that is much longer than the other options |
| `accepted_values` | `values` (list) *(required)* | The value is one of the values in an explicit allow-list |
| `matches_regex` | `pattern` (string) *(required)*, `negate` (boolean) | The value matches a regex. With `negate: true`, the value must not match the regex |
| `match_like_pattern` | `like_pattern` (string) *(required)*, `negate` (boolean) | The full length of the value matches a SQL `LIKE` pattern. `%` is any sequence of characters. `_` is exactly one character. All other characters are literal |
| `no_forbidden_phrases` | `phrases` (list) *(required)*, `case_sensitive` (boolean) | The value does not contain any of the substrings in a list |
| `contains_terms_from` | `terms` (list) *(required)*, `min_matches` (number) | The value contains at least `min_matches` (default 1) terms from a list |
| `expression` | `condition` (string) *(required)* | A condition in guard syntax. Agent Actions evaluates it against the full record. See [Expressions](#expressions) |

The text rules (`word_count_between`, `word_count_ratio`, `matches_regex`, `match_like_pattern`, `no_forbidden_phrases` and `contains_terms_from`) read a null value as an empty text. Thus `word_count_between` with `min: 1`, or `matches_regex` with `pattern: '\S'`, fails on a null. In `accepted_values`, a boolean is never a number: `values: [0, 1]` does not accept `true`.

`no_forbidden_phrases` and `contains_terms_from` find a phrase in each of its Unicode forms. A phrase with a straight
quote or a plain hyphen also finds the curly quote and the hyphen that a model can write in their place, and a phrase
with a space finds a no-break space. A phrase that itself holds such a special sign, for example `…`, finds only that sign.

Each parameter takes the value type that the table shows. Agent Actions refuses a value of another type when it loads the rule.
This occurs at preflight and at run time, with the same message. Agent Actions also refuses a list parameter that is given as a string.
The reason is that `params` hold literal values. Thus `terms: source.essay` would be the text
`source.essay`, not the field. A number is never a boolean, and a list is never a number.
The same rules apply to the parameters of [`llm_judge`](#llm_judge) and to the universal
[`row_condition`](#row-conditions). `row_condition` is a string under each type, your own types included.

```
quote_in_source: type 'contains_terms_from' takes parameter 'terms' as a list, got str 'source.essay'; params hold literal values, so a field name here is not read
```

```yaml
- id: category_is_valid
  type: accepted_values
  field: category
  params:
    values: [billing, technical, account, other]

- id: no_placeholder_text
  type: matches_regex
  field: body
  params:
    pattern: '\bTODO\b|\bplaceholder\b'
    negate: true

- id: no_stray_markup
  type: match_like_pattern
  field: summary
  params:
    like_pattern: "%<%>%"
    negate: true
```

## Field selectors

A rule [declared on a field](#rules-in-the-schema-file) has no `field:` key. Its position names what it tests. In all other places, the `field:` that a rule reads has one of three shapes:

| Selector | Resolves to |
|----------|-------------|
| `summary` | The full value at that field. A check of the full value, for example `item_count` or `word_count_ratio`, needs this input |
| `options[*]` | One input for each element of the `options` array. The rule runs one time for each element |
| `[option_a, option_b]` | One input that holds the list `[value_of_option_a, value_of_option_b]`. Use it for checks that compare sibling fields |

A wildcard selector also works on arrays of objects. Agent Actions sends each element with no change. A value that is not a string is serialized to JSON before it goes into an `llm_judge` prompt:

```yaml
- id: each_step_is_actionable
  type: llm_judge
  field: steps[*]
  params:
    votes: 3
    rule: "The step is a concrete, executable instruction, not a vague restatement of the goal."
```

Nested paths inside a wildcard element (`options[*].text`) are not supported. Select the full element. Then the rule (or the check) can read the field that it needs.

## Expressions

`type: expression` evaluates a condition against the **full record**. It uses the same syntax as [guard](../execution/guards.md) conditions. The grammar is the same, but the field resolution is different. Thus you **cannot** use one condition string in the two places with no change. An `expect:` entry reads the output of its own action by bare name, as the example shows. A guard reads the namespaced stored record. Thus the same bare name usually resolves to a different value in a guard, or to nothing. For this reason, you cannot use one in place of the other. An `expression` takes no `field:`, because the condition names the fields that it reads:

```yaml
- id: score_consistent_with_verdict
  type: expression
  params:
    condition: 'score >= 80 or verdict != "approved"'

- id: summary_present_when_flagged
  type: expression
  params:
    condition: 'needs_summary == false or summary IS NOT NULL'
  severity: warn
```

Use `expression` when a rule reads multiple fields, or when it needs comparison logic that no single-field type can express. It is the declarative option between the built-in types and Python code.

Important behavior:

- **The detail of a false condition has the actual values** of each field that the condition read: `condition 'score >= 80' is false (score=64)`. Thus a reader (or a future repair loop) sees why the condition failed, not only that it failed.
- **A missing field is a failed outcome, not a crash**. The outcome has the message of the evaluator, which lists the fields that the record has.
- **A string literal with no quotes** (`verdict == approved` instead of `verdict == "approved"`) is a common typo. Agent Actions parses `approved` as a field reference. On records that do not have that field, the rule fails with a message that tells you to put quotes around the literal. Also, preflight flags the unknown field reference before any run.
- **Conditions with the `udf:` prefix are not supported** here. Guards support them. The Python extension point for expectations is [`@expectation_check`](#extending-with-your-own-checks). Preflight rejects a `udf:` condition with a message that gives exactly that reference.
- **Function calls (`LENGTH(...)` and other functions) are not available** in condition syntax.

Preflight validates each condition before any LLM call. It checks these items:

- The syntax.
- The blocklist of dangerous patterns.
- The field references against the schema of the action. Preflight checks a dotted path at its top segment.

Preflight also rejects a constant condition that refers to no record fields, because that condition always gives the same result.

## `llm_judge`

`llm_judge` asks an LLM if a value satisfies a natural-language `rule`. It is the only expectation type that makes its own model call. All the other types are pure functions of the resolved value.

```yaml
- id: answer_is_grounded
  type: llm_judge
  field: answer
  severity: warn
  params:
    rule: >
      The answer is fully supported by the grounding context and does not
      state anything the context contradicts or omits.
    votes: 3
    model: gpt-6-luna
    context:
      - retrieve_passage.passage_text
```

| Param | Default | Purpose |
|-------|---------|---------|
| `rule` (string) | *(required)* | The natural-language criterion that the judge evaluates |
| `votes` (number) | `1` | The number of independent judge runs. The majority result is the verdict. A tie **fails closed**: an even split never counts as a pass |
| `model` (string) | the `model_name` of the action | The model that judges the value, in place of the default |
| `context` (list) | none | A list of `action.field` references. Agent Actions resolves them with the *same* `context_scope` mechanism as prompts. It sends them to the judge as grounding text. A reference does not take the optional mark `?` (see [Optional Fields](../context/context-scope.md#limits)) |

The judge asks with the vendor and the key of its action. A tool action has no model, so preflight refuses an `llm_judge` rule on it. Put the rule on an LLM action.

A `context:` reference names an upstream action and a field of its declared output. It cannot name `source`. Preflight refuses a reference such as `source.ticket_text` with `context reference 'source.ticket_text' names unknown action 'source'`. To give the judge a staged field, let an upstream action, for example a tool, write the field to its output. Then reference that action. An upstream action that already holds the field also works.

### Testing a judge offline

On `model_vendor: agac-provider`, the judge receives a verdict object. Thus you can test a judged rule with no network and no key. The mock selects `passed: true` or `passed: false` with its seeded generator. It writes a generated sentence as the `reason`. The same rule and value give the same verdict on each run. Different values get the two verdicts, so the pass path and the fail path both run. The verdict does not judge the value. It tests the connections, not the rule. Under `run_mode: batch`, the mock batch provider answers each judge request of a [judge batch](#judging-in-batch) in the same way, with the same seed. Thus one value gets the same verdict in the two run modes.

In a [sandbox run](../../guides/sandbox.md), the scenario decides the verdict: the judge passes with the probability `judge.pass_rate`, 1.0 by default. Thus a sandbox run with no scenario file gets `passed: true` for each judged value. See [The scenario file](../../guides/sandbox.md#scenario).

### `context:` auto-injection

At load time, Agent Actions automatically adds each reference in `context:` to the `context_scope.observe` of the action. You do not need to also list the reference there. If you do list it, Agent Actions removes the duplicate. This applies to the inline `expectations:` list of an action, to the rules of its own schema and to the rules of a named `suite:`. As a reference in `observe:` does, the reference makes the action run after the action that it names. A suite that does not load adds no references. Preflight and the run tell you why the suite does not load. For this reason, `retrieve_passage.passage_text` is available to the judge in the example above. This is true although `answer_is_grounded` is on a different action than `retrieve_passage`. A named suite inside an `as:` include is a special case. The include renames the short names of the branch, but not in the rules of a suite. Thus a reference in the suite must use the final name (for example `c__write.text`). The load refuses a short name in a suite (see [Branches](../configuration/branches.md#as)).

### Caching and budget

- **Cache:** The key of a judge call is the rule, the resolved value and the grounding text of its `context:`. Two records can hold the same value with the same grounding text. Then Agent Actions gets the second verdict from the cache, and does not make another real LLM call. If two records hold the same value with different grounding text, the judge judges each record with its own text. This is the same online and in batch.
- **Budget:** `judge_budget` on the `expect:` block sets the maximum number of judged values for all the records that the action processes in one run. One value with its grounding text counts one unit, whatever `votes` is: the `votes` calls for that value share the unit. Cache hits do not count. When the budget is exhausted, Agent Actions marks each subsequent judge outcome `skipped`. The message says that the budget is exhausted. A skipped outcome did not pass. Thus a skipped outcome with `error` severity is in **both** the `failed` list and the `skipped` list of the verdict. Agent Actions could not check the rule, and a rule that it could not check is not satisfied.
- **Failure isolation:** If the LLM call of the judge has an error (network, authentication, rate limit), only that outcome fails. The outcome has the error in its `detail`. The error does not stop the processing of the record. A quota or billing stop at a judge call stops the run (see [quota stop](../cli/run.md#quota-stop)).

### Judging in batch

On a `run_mode: batch` action, Agent Actions also sends the judge calls as a batch. When a batch of the action returns, Agent Actions does not call the judge for each record. Agent Actions sends all the judge calls of the batch as one batch of their own, named `<file>_judge_<n>`. Then the run asks to be run again, as for a repair round. When that batch returns, Agent Actions reads the verdicts and continues: it attaches each verdict, or sends a repair round for the records that failed. The next judge batch judges the records that a repair round returns. This applies with `repair: none` too. See [Judge rounds](../execution/batch-recovery.md#judge-rounds).

- **Same verdicts.** Each vote is one request. Agent Actions reads each reply as it reads an online reply, and takes the majority in the same way: a tie fails closed. A request that fails at the provider fails the judge call, as an online call that has an error does. A vote that the model refuses also fails the judge call. A judge batch that the provider fails or cancels fails each judge call that it held. Agent Actions keeps the failed verdict for the file in this run. It does not send the same value of that file to the judge again. Online, Agent Actions does not keep a failed verdict.
- **Same grounding context.** A rule with `context:` references sends the judge the same grounding text as an online run. When Agent Actions prepares a record for the batch, it keeps the values that the judged rules of the action reference. It reads these values again for each judge batch, also after a repair round and in a later run. A reference that the action does not observe fails the rule, as it does online.
- **Cache.** Agent Actions judges a value with the same grounding text one time in each file. Online, it does this one time in each run.
- **Budget.** A judge batch counts one unit of `judge_budget` for each value. The `votes` setting does not change the count. The budget applies to all the judge batches of the run.
- **Resume.** A run that stops while the provider processes a judge batch reads that batch on the next run. Agent Actions never sends a judge batch again. A run can stop after Agent Actions sends a judge batch and before it saves the state of the file. Then the next run cannot read that batch. Agent Actions then processes the file again from its main batch. The provider bills the batch that the next run cannot read, and the run pays for those judge calls again.
- **One model for each batch.** Agent Actions judges a rule with its own `model` in a separate judge batch.
- **Size of a batch.** A judge batch holds at most the number of requests that the provider accepts in one batch: 100,000 for Anthropic, 50,000 for OpenAI and Groq. For a provider that states no limit, the limit is 50,000. The environment variable `AGENT_ACTIONS_BATCH_MAX_REQUESTS` replaces the limit of each provider. A judge batch also holds at most the bytes that the provider accepts in one batch: 256 MB for Anthropic, 200 MB for OpenAI and 100 MB for Groq. For a provider that states no limit, the limit is 100 MB. Agent Actions counts the bytes of each request as a line of JSON. The values that do not fit in either limit go in the next judge batch. A value goes out alone when its requests alone pass a limit. Then the provider can refuse that batch.

Set `judge_mode: online` on the `expect:` block to call the judge online, one record at a time, after each batch returns.

## Severity

| Severity | Effect on `overall_pass` | Use for |
|----------|---------------------------|---------|
| `error` (default) | A failed outcome with `error` severity makes `overall_pass: false` | Hard requirements that you intend to check with a downstream guard |
| `warn` | Never blocks `overall_pass` | Important quality signals that do not block |
| `info` | Never blocks `overall_pass` | Diagnostics that you want to record but not enforce. It is the natural default for `llm_judge`, because the opinion of one model is evidence, not ground truth |

## Repairing instead of observing

Under a repair policy, the action does not only report the quality. It enforces the quality. If the suite of a record fails, the model generates the record again and Agent Actions validates it again. The total number of generations is `max_iterations` or fewer.

**What "regenerated" does is different in each run mode. No run mode starts the action again.** Regeneration does not enter the DAG again. Dependencies, guards and `context_scope` all ran one time, upstream. Agent Actions does not evaluate them again.

- **Online**, a failed record loops **in place**, inside the one call that produced it. The same call for that record runs again, with any `retry:` around it. For `retry`, the call uses `original_prompt`. For `auto`, it uses the composed-feedback prompt. The other records that the action processes do not change. A slow record does not delay the other records, and a fast record does not skip the check.
- **Batch** has no call to loop around. A round *is* a full batch submission, so there is nothing to enter again synchronously. In place of a loop, each round submits a **new, smaller batch**. The batch contains only the records that still fail. Agent Actions composes the feedback for each record exactly as it does online. The records that already passed go forward and are never submitted again. Here, `max_iterations` sets the maximum number of these rounds, not the number of tries that one record gets. For the effect on a record that fails in round one, see [Current limitations](#current-limitations).

```yaml
- name: write_question
  expect:
    repair: auto
    max_iterations: 3
    on_exhausted: fail
    expectations:
      - id: headline_count
        type: item_count
        field: headlines
        params:
          equals: 4
        hint: write exactly four headlines, each with a different angle on the article
```

A repair generates the output of this one action again, against its own rules. When the verdict comes from later actions (a tool, a validator LLM, an examiner), or when several actions must run again and the next attempt must read what they found, use a [loop](../configuration/loops.md#loop-or-repair) instead.

Each iteration runs the **full** suite again, not only the rules that failed the last time. If a repair fixes one rule but breaks another rule, the repair does not pass. The only difference between the policies is what the regeneration prompt says:

- **`retry`** sends the original prompt again with no change. Use it when failures look like sampling noise.
- **`auto`** sends the original prompt again with composed feedback. The feedback has three parts: the previous output, each failed expectation with its detail and `hint`, and a list. The list gives the rules that already passed and must continue to pass. Use it when the model needs to know what was wrong.
- **`{prompt: $wf.Section}`** sends an authored template that holds the same failure list. Use it when you want different words from the built-in words. See [An authored repair prompt](#an-authored-repair-prompt).

### Re-roll or steer

The modes answer one question. When the output fails, you can send the same prompt again (re-roll). Or you can say something about the failure (steer).

A generation can fail in two ways, and each way has its own setting. `repair:` controls a **rule** failure. `structural:` controls a **schema** failure. A schema failure is output that was not a JSON object, or that did not conform to the schema of the action.

The two settings have different defaults because the two failures give different information:

- A rule failure names a specific defect in output that is usable in other respects. Thus the failure list is exactly what the regeneration needs. `repair` has the default `auto`.
- A schema failure means that there was no usable output to keep. Thus there is nothing to say other than the original instruction. `structural` has the default `retry`.

| You want | The block |
|---|---|
| Re-roll all failures, never steer | `expect: {repair: retry}` |
| Steer rule failures, re-roll malformed output (the default) | `expect: {repair: auto}` |
| Steer all failures | `expect: {repair: auto, structural: auto}` |
| Steer in your own words | `expect: {repair: {prompt: $wf.Fix}}` |
| Validate, never regenerate | `expect: {repair: none}` |

Use `structural: auto` when a model formats the output incorrectly in a *systematic* way, not occasionally. For such a model, blind re-rolls can use all the iterations. One line that names the expected fields would fix the output on the second attempt. The two keys use the same `max_iterations`. The count does not reset when the type of failure changes.

`structural:` has no `none` value. If you set it under `repair: none`, it is a configuration error. Nothing generates the output again, so there is nothing for `structural:` to describe.

### An authored repair prompt

`repair: {prompt: $wf.Section}` resolves through the same prompt-reference path that the `prompt:` of an action uses. The resolved text is the full regeneration prompt. Agent Actions fills it with the payload that `auto` composes:

| Placeholder | Holds |
|---|---|
| `{original_prompt}` | The action's rendered prompt |
| `{response_json}` | The output that failed |
| `{failed_lines}` | One bullet for each failed rule: the id, the detail and the `hint` of the author |
| `{passing_lines}` | The rules that already pass and must stay passing |

If a template names a placeholder that does not exist, preflight refuses the template. This occurs at preflight, not at the failure. Thus a typo is a configuration error. It is not a regeneration that loses its feedback with no message and looks like a re-roll.

The payload is the difference between this option and `retry`. An authored prompt that cannot see which rules failed can only repeat the instruction.

`max_iterations` counts the *total* number of generations. Thus `3` means the first attempt and a maximum of two repairs. When no iterations remain, `on_exhausted` sets the result:

| `on_exhausted` | What ships |
|---|---|
| `return_last` (default) | The last attempt, with its failed verdict attached. Thus a downstream guard can filter on the verdict. The record is stored `success` with reason `expectations_failed`. It is not cascade-blocked, `agac retry` does not run it again, and the action still ends `completed`. The run line shows the failures (`⚠ summarize  4 records in 0.1s — 3 failed their checks`). `agac dispositions` also shows them (**Failed checks**). If the last attempt is not a record (each iteration failed structurally), there is nothing to annotate. Then the attempt becomes a tombstone |
| `fail` | An `expectations_exhausted` tombstone that has the ids of the failed rules and the iteration count. The record is stored `exhausted`, online and under batch. The action ends `completed_with_failures` (`failed` when no record succeeds). `agac retry` runs the record again |
| `raise` | Nothing. The run halts with an error that names the action and the rules that still fail. Agent Actions records the halt, online and under batch. The next `agac run` refuses the action and does not call the model. [`agac retry`](../cli/retry.md#a-retry-resumes-a-halted-action-in-full) resumes the action. Under batch, the records where the run stopped are stored `exhausted`, not as answers |

:::note[See exhaustion happen]
`tests/integration/fixtures/runtime_probes/repair_exhaustion` is a rule that the mock provider can never satisfy, with `on_exhausted: return_last`. `tests/integration/test_runtime_probes.py` runs it through the real CLI. The test asserts that the record continues to exist with its last failed verdict attached. This is the concrete shape of the `return_last` row above. The `partial_file_rejection` workflow of the same fixture project shows the other side. If the first stage refuses a staging file, the run stops before it processes any file. Thus a run that exits 0 did stage each file.
:::

## Setting it once for a workflow

An `expect:` block can be in `defaults:`. There, each action inherits it:

```yaml
defaults:
  expect: {repair: auto, max_iterations: 3}

actions:
  - name: classify_genre
    expect:
      expectations:
        - {type: matches_regex, field: code, params: {pattern: '^[A-Z]{3}\d{6}$'}}
```

The two blocks merge **key by key**, and the block of the action wins. Thus you can set the policy where you decide it. The repair policy is usually a choice for the full workflow, but rules belong to one action. An action can add rules and not set `repair`. That action keeps the policy of the workflow. It does not use the default.

`suite:` and `expectations:` are two ways to name the rules, and an action uses one of them. Thus an action that writes one of the two replaces the other one in `defaults:`. An `expectations:` list on an action replaces a `suite:` in `defaults:`, and a `suite:` on an action replaces an `expectations:` list in `defaults:`. The rules of the two levels are never added together. To run the rules of the workflow and one more rule on an action, write all of them on the action, or name a suite that holds all of them.

An inherited block adapts to the action that receives it. Tool actions and file-granularity actions cannot repair. A deterministic tool gives the same output when it runs again, and one file call produces each record. Thus Agent Actions does not apply an inherited repair policy to these actions:

- If the block has rules, the action continues to validate but does not repair.
- If the block has no rules, Agent Actions drops the block.

A HITL action and a [terminal](../tools/index.md) tool get no inherited block: they store no output that a rule can judge. A tool action inherits the block without its `llm_judge` rules: a judge asks with the model of its action, and a tool has none.

A policy that you write **on** the action is your decision. If the action cannot obey it, preflight reports it.

## A block with no rules

Under a repair policy, an `expect:` block does not need rules:

```yaml
defaults:
  expect: {repair: auto}
```

This block is the structural contract alone. The output of each action must conform to its schema. If the output does not conform, the model generates it again. This block is the smallest way to enable schema enforcement for all of a workflow.

Under `repair: none`, Agent Actions refuses this block. With no rules and no repair, nothing would be checked and nothing would be generated again. Agent Actions also refuses an empty inline `expectations: []`. The reason is that it looks like a list that you intended to fill, not a list that you left empty on purpose.

## Where results land

Agent Actions attaches the results to the record under an `expect` key, next to the schema fields of the action:

```json
{
  "summary": "...",
  "expect": {
    "overall_pass": true,
    "failed": [],
    "skipped": [],
    "outcomes": [
      {"id": "summary_present", "type": "not_null", "severity": "error", "passed": true, "detail": "", "definition_hash": "3f9a1c2d7b40", "skipped": false},
      {"id": "summary_length", "type": "word_count_between", "severity": "warn", "passed": false, "detail": "212 words, expected at most 200", "definition_hash": "a81e5b60c3d2", "skipped": false},
      {"id": "summary_grounded", "type": "llm_judge", "severity": "info", "passed": true, "detail": "3/3 judge votes passed", "definition_hash": "c07d44e9b1a6", "skipped": false}
    ]
  }
}
```

The `skipped` list holds the rules with `error` severity that Agent Actions could **not** check. A judge whose budget is exhausted is an example. A rule that its `row_condition` waived passed, and it is not in the list. Skips with `warn` or `info` severity are also not in the list, because they cannot change `overall_pass`. Each skip is still in `outcomes[]` with `skipped: true` and its reason in the detail. Thus you can tell "did not apply" from "could not tell".

`summary_length` failed and is still recorded in `outcomes`. But it is not in `failed` and it does not change `overall_pass`. The two count only outcomes with `error` severity, and that rule is `severity: warn`. This is the purpose of `warn`. The finding is on the record, but it does not gate anything.

To read the verdicts of a full run, use [`agac expect report`](../cli/expect.md#expect-report). The report shows which rule fails most often, and on which action:

```bash
agac expect report -w my_workflow
```

To make CI fail when the quality decreases, give it a threshold. [`--fail-under`](../cli/expect.md#gating-ci-with-a-threshold) exits with a non-zero code when an action is below the threshold. It also exits non-zero when the expectations of an action were never checked.

To use the verdict inside the workflow, read it from a downstream [guard](../execution/guards.md):

```yaml
- name: publish_summary
  dependencies: [summarize_article]
  guard:
    condition: 'summarize_article.expect.overall_pass == true'
    on_false: filter
```

A downstream prompt can read the verdict too, for example to tell a fix action what failed. Put the full key under `observe`:

```yaml
- name: fix_summary
  dependencies: [summarize_article]
  guard:
    condition: 'summarize_article.expect.overall_pass == false'
    on_false: skip
  context_scope:
    observe: [summarize_article.summary, summarize_article.expect]
```

```jinja
{% for outcome in summarize_article.expect.outcomes if not outcome.passed %}
- {{ outcome.id }}: {{ outcome.detail }}
{% endfor %}
```

A `granularity: file` tool that observes `summarize_article.*` also gets the verdict. If the tool returns it unchanged, Agent Actions does not store it with the output of the tool. To keep it there, name `summarize_article.expect` under `observe`.

Observe `summarize_article.expect`, not a nested path such as `summarize_article.expect.outcomes`. A prompt cannot read a field that `observe` names by a nested path. The guide [Fix only the records that fail](../../guides/design-patterns.md#fix-only-failed-records) shows the full pattern.

## Rules in the schema file

An inline `expectations:` list applies to one action only. You can declare the rules in the schema file, on the fields that they test. This lets you use the same rules again. It also keeps the shape of a field and its quality rules together:

```yaml
# schema/my_workflow/grounded_summary.yml
name: grounded_summary
fields:
  - id: summary
    type: string
    description: "Concise summary of the source."
    expectations:
      - id: summary_present
        type: not_null

      - id: summary_length
        type: word_count_between
        params:
          min: 20
          max: 200
        severity: warn

  - id: exam_density
    type: string
    expectations:
      - id: density_is_a_known_level
        type: accepted_values
        params:
          values: [high, medium, low]
```

A rule under a field takes no `field:`. Its position is the selector. If you declare a `field:` there, it is an error, not only a repetition. This also prevents a full class of mistakes: a rule cannot name a field that the schema does not declare.

Rules that are about no single field go in the top-level `expectations:` block of the file. There, they have `field:` as usual:

```yaml
expectations:
  - id: front_and_back_are_balanced
    type: word_count_ratio
    field: [term, definition]
    params:
      max_ratio: 4

  - id: score_matches_verdict
    type: expression
    params:
      condition: 'score >= 80 or verdict != "approved"'
```

A file may have one of the two forms, or both forms. A file with only rules and no `fields:` is still a valid suite. This is the portable form that an external stack uses.

### Binding a suite to an action

```yaml
- name: summarize_article
  schema: grounded_summary
  expect:
    repair: none
```

`suite:` names a different file. Agent Actions resolves it through the schema path exactly as it resolves `schema:`. It finds the file by name in the project-level and workflow-level schema directories that `schema_path` in `agent_actions.yml` names:

```yaml
  expect:
    repair: none
    suite: shared_summary_rules
```

Rules in a schema file do nothing alone. They run only where an action declares `expect:`. An `expect:` block with no `suite:` and no `expectations:` reads the rules of the file that the `schema:` of the action names. Thus, to use the rules in the same file, you only add `expect: {repair: none}`. The compiled schema that Agent Actions sends to a provider never contains these rules.

A suite file has no `repair`, `judge_budget`, or `context_scope` of its own. These keys stay on the `expect:` block of the action. The file only supplies the rules.

## Row conditions

Each type accepts a `row_condition` argument. It is a condition in guard syntax that decides if the rule applies to a record.

```yaml
- id: reason_is_substantive
  type: word_count_between
  field: density_reason
  params:
    min: 6
    max: 120
    row_condition: "exam_density != 'low'"
```

If the condition is false for a record, the record gets a passed outcome marked `skipped`. The outcome names the condition. Thus you can see an exemption in the verdict, and you can tell it from a rule that never ran. The gate runs before the check. It also applies to record-scoped rules. Agent Actions never gives the argument to the check.

A condition that *cannot be evaluated* is different from a false condition, and it **fails the rule**. For example, the condition names a field that the record does not have, or compares against a literal with no quotes. Agent Actions does not waive a rule on a condition that never ran. Such a waiver would silence the rule exactly when the model omitted the field. That is the case that the rule must find.

Preflight checks the condition as it checks all other conditions. The condition must parse, and each field that it names must be a field that the action produces. Preflight can only check that the schema *declares* the field. It cannot check that a given record has the field. For this reason, the runtime treats a condition that it cannot evaluate as a failure, not as an exemption.

A record may correctly not have a field. To gate on such a field, use `IS NULL` / `IS NOT NULL`. These operators read an absent field as absent, and the evaluation does not fail:

```yaml
    row_condition: "ticket_type IS NOT NULL and ticket_type == 'refund'"
```

A record that does not have `ticket_type` waives the rule. A record that has `ticket_type` is checked. If you write only `ticket_type == 'refund'`, the rule fails on records that do not have the field. That is the safe default, but it is not what you meant.

## Preflight validation

`agac inspect` validates an `expect:` block before the workflow makes any LLM call:

- `votes` must be a positive integer.
- Each parameter must have the value type that its type declares. See [Deterministic expectation types](#deterministic-expectation-types) and [`llm_judge`](#llm_judge).
- `context` must be a list of `action.field` strings. Each referenced action must exist upstream. Each field must be in the declared output of that action.
- Unknown parameters for a given `type` (for example, `phrases` on `not_null`) are rejected. This includes [your own registered types](#extending-with-your-own-checks). Their declared parameters are enforced exactly as the parameters of built-in types are.
- Each entry must have a `field:`. Empty strings and empty lists are also rejected. There are two exceptions. `expression` must not have a `field:`. A rule declared on a field already has one.
- `expression` conditions and `row_condition` arguments are parsed and checked in full (syntax, blocklist, field references, constant conditions). See [Expressions](#expressions).
- A refusal names what is valid, not what was replaced. For arguments written flat, the message says to move them under `params:`. For a `severity:` that is not a level, the message names the levels. A key that only *resembles* a rule key (`sevrity:`) is reported as that key. It is not sent to `params:`.
- Some rules are declared on a nested member of a field, not on the field itself. A selector can never reach these rules. Preflight refuses them and does not ignore them. Preflight also refuses a record-scoped `expression` rule declared under a field.
- Preflight builds each suite in the same way as the runner. Thus preflight also checks the rules declared on the fields of a schema.

```bash
agac inspect -w my_workflow
```

If the command shows the action list, these checks passed.

## Extending with your own checks

If the built-in types and `expression` conditions are not sufficient, register a check for your project with the `expectation_check` decorator. This is the same pattern as `udf_tool` for tool actions. The check is a pure function. It receives one resolved value and the parameters of the entry. It returns `(passed, detail)`:

```python
# tools/my_workflow/quality_checks.py
from agent_actions import expectation_check

@expectation_check("valid_isbn", params=("allow_isbn10",))
def valid_isbn(value, params):
    digits = str(value).replace("-", "")
    if _isbn_checksum_ok(digits, allow_isbn10=params.get("allow_isbn10", False)):
        return True, ""
    return False, f"'{value}' has an invalid ISBN check digit"
```

```yaml
- id: isbn_is_real
  type: valid_isbn
  field: isbn
  params:
    allow_isbn10: true
```

How it works:

- **The location of the file:** Any location under the tool path of your project (`tools/` by default). This is the same directory as the tools of tool actions. Discovery imports any file there that declares the decorator. Discovery always skips files with the `_` prefix and the `test_` prefix. Thus a check in `_helpers.py` never registers, and no message tells you.
- **When it registers:** At configuration load, before preflight. Thus `agac inspect` validates the parameters of your type (`params=`, `required=`) exactly as it validates a built-in type. An unknown parameter or a missing required parameter on your type is a preflight defect.
- **Failure detail:** Write the `detail` string to name the observed value (`"'X' has an invalid check digit"`). Do not repeat the rule. A reader sees this string in the verdict of the record.
- **A check that raises an exception** does not stop the record with a crash. The outcome fails with `check raised {ExceptionType}: {message}`. Agent Actions logs the traceback at warning level.
- **Name collisions fail with an error:** A check can use the name of a built-in type (or `llm_judge`/`expression`). Then Agent Actions raises an error at load. The error names the file. If two different files or functions register the same name, Agent Actions raises a duplicate-function error. It is safe to import the same file again.

Use the tiers in this order of preference:

1. A built-in type (zero code).
2. An `expression` condition (declarative, across fields).
3. `llm_judge` (semantic, natural language).
4. A custom check. This is Python code that you then own and test.

## Testing rules with the mock provider

On `model_vendor: agac-provider`, the mock reads the rules of the action as well as its schema. `agac run --sandbox` sends each LLM action to the mock with no edit to the workflow (see [Sandbox Runs](../../guides/sandbox.md)). It reads the same rules as the run: the inline `expectations:` list, the rules of the schema file and a named `suite:`. Thus a workflow that you switch to the mock usually passes its rules, and a repair loop usually ends on the first generation. Some rules can still fail: an `expression` rule, a custom check, a pattern outside the subset below, and constraints that contradict. The mock does this online and in a batch in the same way.

For each top-level field that a rule names, the mock makes a value that meets the schema and the rules of that field:

| Rule or keyword | What the mock makes |
|-----------------|---------------------|
| `enum` and `accepted_values` | A value that all of them allow |
| `pattern` and `matches_regex` | A string that the regular expression matches. On a field of type `integer` or `number`, `matches_regex` gets a number of that type. The check reads the number as text |
| `matches_regex` with `negate: true` | A value that the expression does not match. A field-name value that matches is replaced by plain words |
| `word_count_between` | A sentence with a word count in the range |
| `item_count` | A list with a length in the range, inside `minItems` and `maxItems` |
| `not_null`, `no_null_fields` | A value that is not null and not empty |
| A rule on `field[*]` | Each element meets the rule |
| `expression`, a custom check and each other type | A generated value. The real check tests it |

Then the real runner checks the full record. If a rule fails, the mock makes the record again, up to 20 times. An `llm_judge` rule is not part of this check. The judge call gets a verdict as [Testing a judge offline](#testing-a-judge-offline) tells.

The regular expression support is a subset: literals and escaped characters, `.`, `\d`, `\w`, `\s` and their negations, `[...]` with ranges and negation, `?`, `*`, `+`, `{m}`, `{m,}`, `{m,n}`, `{,n}`, groups, `|`, `^` and `$`. An unbounded repeat (`*`, `+`, `{m,}`) adds a maximum of three repeats. A repeat count can be a maximum of 1000. A pattern outside the subset gets a generated value that the check tests. Examples are a lookahead, a backreference, an inline flag, a larger repeat count and a pattern that Python refuses.

**Upstream values.** If a reference in `context_scope.observe` names a field, and an output field has the same name, the mock copies the input value. A wildcard reference (`action.*`) does not copy a value. A reference to the `feedback` input of a loop does not copy a value either, for example `prior.question`. That input holds the previous iteration, and a copy would keep each iteration on one value. The value must meet the schema and the rules of the output field. Thus an id stays the same through the actions of the workflow. The mock reads the context that the request sends. Under `context_block: auto`, a field that the prompt prints as `{{ action.field }}` is not in that context. To copy such a field, set `context_block: all` on the action.

**Constraints that no value meets.** If the mock cannot meet a rule after 20 tries, it logs a warning once for each action and field in the run. The warning names the action, the field, the constraints on the field and the rules that still fail. For example, `maxLength: 5` and `word_count_between: {min: 10}` on one field make this warning. The mock adds no field that the schema does not declare, so a rule on such a field (for example `nested.x`) also makes this warning. The mock still returns its best record, and the run continues. The best record is one that the schema accepts, if the mock found one.

## When not to use an expectation

An expectation judges the output of one record against a written rule. Use this test: can a careful reader decide the rule from this one record and the rule text? If yes, use an expectation. If no, use a tool or a chain of actions:

- **A comparison of two groups.** No field of one record holds the difference between a control group and a test group. Use the actions that run each group and a tool that compares them.
- **A rule across records.** Duplicates, uniqueness in a file and coverage of a set are properties of a set of records. A rule sees one record only. Use a tool at `granularity: file`. To measure distinct values, the share of one value or the spread of lengths, use a [check tool](../tools/index.md#check-tools) that agac ships. You write no tool code. See [File-Level Tools](../../guides/custom-tools.md#file-level-tools).
- **A judge that must not see part of the record.** The judge sees each field that the selector and `context:` give it. If the judge must not see a reference value, or ids that show the reference value, build the hidden view in a tool. Then check it in an action after the tool. The bundled `agac-workflow-design` skill describes this pattern in `references/blind-verification.md` (see [`agac skills`](../cli/skills.md)).
- **A check that a tool already does well.** Keep a deterministic tool that gives the correct verdict. To move its logic into a rule, write an [`@expectation_check`](#extending-with-your-own-checks).
- **A payload that several actions compile.** A rule reads a field selector from the output of its own action. A `context:` reference reads one field of one upstream action. Neither of them builds a payload from several actions. Also, a repair generates only the action that holds the `expect:` block. It cannot correct a defect in the output of a different action. Use a tool that compiles the payload, and a check action after it.
- **Cascading repairs.** A correction to one field can make other fields stale, so that other actions must run again. A repair generates one action again. It does not enter the DAG again. Use a [loop](../configuration/loops.md#loop-or-repair). A loop runs a branch of several actions again, and the next attempt reads what the checks found.

## Before a judge rule blocks

1. **Calibrate the rule in `warn` mode.** Collect 5 to 20 outputs that people accept. Add 3 to 10 outputs that are bad for the reason that the rule targets. Run the rule with `severity: warn` and `repair: none` on these records. `repair: none` makes no repair round, so the calibration costs only the judge votes. Do not set `max_iterations` or `on_exhausted` with `repair: none`. Agent Actions refuses them. Read the results with [`agac expect report`](../cli/expect.md#expect-report). The `detail` of each outcome gives the vote count, for example `3/5 judge votes passed`. Change the rule to `error` only when the known-good outputs pass by a clear majority. If a known-good output fails, the rule is wrong. Change the rule text, not the outputs. The bundled `agac-expectations` skill has the full procedure in its `references/calibration.md` file.
2. **Add `not_null` beside an `llm_judge` on the same field.** Every rule runs, whatever its place in the list. Thus `not_null` does not keep a value away from the judge. It gives the record a clear failure reason, for example `value is an empty str`, and the repair round gets that reason as feedback. Without it, the only failure is the FAIL of the judge, which does not say that the field is empty. With a list selector, put a `not_null` rule on each field in the list. `not_null` accepts a string of only spaces. To refuse it, add `matches_regex` with `pattern: '\S'`.
3. **Size `judge_budget` in judged values.** The budget counts one unit for each value that the judge checks, whatever `votes` is. Set it to about records × judge rules × `max_iterations`, plus a margin. Each judge rule can make `votes` × `max_iterations` model calls for one record, but a value that does not change between rounds reuses its verdict. Do not set the budget too low. When the budget is used up, a skipped rule with `error` severity fails the record (see [Caching and budget](#caching-and-budget)). To lower the cost, give the judge a less expensive model with the `model` parameter.

## Current limitations

- **Repair runs in the two modes, but each mode counts iterations differently.** Online, each record loops independently. One record can take three generations while another record passes the first time. Batch loops the full set. Each round submits again the records that still fail. Thus `max_iterations` sets the maximum number of *batches*, not the number of tries that one record gets. A record that fails in round one and passes in round two had two generations in the two modes. The difference is that a batch round waits for its slowest record.
- **Repair works at record granularity only.** One file-granularity call produces the full file. Thus one failed record would make the model generate all the records again. Preflight refuses `repair` on a `granularity: file` action. Observe mode works there. Agent Actions validates and annotates each row that a file tool returns independently. This is the same as for an action whose LLM returns a JSON array.
- **Tool actions cannot repair.** A deterministic tool gives the same output when it runs again. Thus preflight refuses `repair` on a `kind: tool` action. Observe mode works at each granularity.
- **A HITL action takes no rules.** It stores what a person decides, and no rule judges that. The load refuses an `expect:` block on a `kind: hitl` action. An `expect:` block in `defaults:` does not reach it. Put the rules on the action before the review.
- **A file tool that merges versions takes no rules.** A tool action with `granularity: file` and `version_consumption` writes its fields on the record without the action's name. Thus there is no place for a verdict. The load refuses an `expect:` block on it. An `expect:` block in `defaults:` does not reach it. Put the rules on the next action.
- **`context:` references have one level only.** Use only `action.field`. Nested paths into a wildcard element are not valid (`action.items[*].text` is not valid inside a `context:` reference).
- **The budget applies to one run and is not persisted.** `judge_budget` resets each time the workflow runs. It does not track the cost across separate `agac run` invocations.
