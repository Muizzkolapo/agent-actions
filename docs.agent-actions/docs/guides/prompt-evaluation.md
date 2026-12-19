---
title: Prompt Evaluation
description: Measure a prompt on a fixed set of inputs across several models, and read which model and which quality dimension fail
sidebar_position: 8
---

# Prompt Evaluation

You write a prompt. You test it on three inputs. The answers look good, so you ship it. One week later, a user finds a case where the prompt fails, and you do not know if a new model, a prompt change or the input caused it.

This guide builds a repeatable evaluation in one workflow. The workflow sends the same prompt to three models, checks each answer against the same rules and gives one report for each model. You need no new tool and no code other than one short tool function. All the parts are features of Agent Actions:

| Part | Feature |
|------|---------|
| The same prompt on several models | One [versioned action](../reference/execution/versions.md#parallel-model-comparison) |
| The quality contract | [`expect:` rules](../reference/validation/expectations.md) in observe mode |
| The scores | [`agac expect report`](../reference/cli/expect.md#expect-report) |
| A free first run | A [sandbox run](./sandbox.md) |

The complete example project is in the repository at `tests/integration/fixtures/prompt_evaluation`. A test runs it as this guide shows, so each file below loads and runs.

## 1. The eval set

Put the inputs in `agent_io/staging/`. Each input is one record. Give each record the input of the prompt and, when you have one, the expected answer.

Use 20 to 50 records. Fewer records do not show a pattern. Choose the records on purpose: the usual cases, the hard cases and the cases that failed before. Keep the set fixed, so that two runs measure the prompt, not the inputs.

The example has three records, to keep it short. `agent_workflow/answer_eval/agent_io/staging/cases.json`:

```json
[
  {"case_id": "c01", "question": "How long is the warranty on the base model?", "text": "The base model carries a two-year warranty. The pro model carries a three-year warranty.", "expected_answer": "Two years."},
  {"case_id": "c02", "question": "Which port charges the device?", "text": "The device charges through its USB-C port. The HDMI port carries video only.", "expected_answer": "The USB-C port."},
  {"case_id": "c03", "question": "Can the battery be replaced at home?", "text": "Only an authorised service centre may replace the battery. Opening the case voids the warranty.", "expected_answer": "No. Only an authorised service centre may replace it."}
]
```

## 2. Read each case

An `llm_judge` rule reads its grounding text from an upstream action. It cannot name `source` (see [`llm_judge`](../reference/validation/expectations.md#llm_judge)). Thus the first action is a small tool that copies the fields of each case to its output. Then the prompt and the judge read the same values.

`tools/answer_eval/load_case.py`:

```python
from agent_actions import udf_tool


@udf_tool()
def load_case(data: dict, **kwargs) -> dict:
    source = data["source"]
    return {
        "question": source["question"],
        "text": source["text"],
        "expected_answer": source["expected_answer"],
    }
```

`schema/answer_eval/case.yml`:

```yaml
name: case
fields:
  - id: question
    type: string
  - id: text
    type: string
  - id: expected_answer
    type: string
```

## 3. Generate across models

One versioned action sends the prompt to each model. The value of `i` selects the vendor, the model and the key of each version. Keep each value on one quoted line.

The prompt does not show the expected answer. The model must not see what the judge compares it with. `prompt_store/eval.md`:

```text
{prompt Write_Answer}
Answer the question from the source text only. If the text does not answer it, say so.

## QUESTION
{{ load_case.question }}

## SOURCE TEXT
{{ load_case.text }}
{end_prompt}
```

`schema/answer_eval/answer.yml`:

```yaml
name: answer
fields:
  - id: answer
    type: string
```

## 4. The contract as `expect:` rules

Write one rule for each quality dimension. Use a deterministic rule where it can decide: presence, length and forbidden phrases. Use `llm_judge` for the dimensions that need judgment: accuracy against the expected answer, grounding in the source text and clarity. Give the judge the text it needs with `context:`.

Start with `repair: none`. In observe mode, the rules measure each answer and change nothing. A failed rule does not regenerate the answer and does not stop the record. Thus the report shows what the prompt does, not what a repair loop fixed.

The full workflow, `agent_workflow/answer_eval/agent_config/answer_eval.yml`:

```yaml
name: answer_eval
description: "Compare three models on one prompt"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: record
  run_mode: online
  data_source: { type: local, folder: ./staging, file_type: [json] }
actions:
  - name: load_case
    kind: tool
    impl: load_case
    intent: Read one evaluation case
    schema: case
    context_scope:
      observe: [source.question, source.text, source.expected_answer]

  - name: write_answer
    dependencies: [load_case]
    intent: Answer the question from the source text
    versions:
      range: [1, 3]
    model_vendor: "{% if i == 1 %}openai{% elif i == 2 %}anthropic{% else %}gemini{% endif %}"
    model_name: "{% if i == 1 %}gpt-6-luna{% elif i == 2 %}claude-haiku-5-5{% else %}gemini-3.8-flash{% endif %}"
    api_key: "{% if i == 1 %}OPENAI_API_KEY{% elif i == 2 %}ANTHROPIC_API_KEY{% else %}GEMINI_API_KEY{% endif %}"
    prompt: $eval.Write_Answer
    schema: answer
    context_scope:
      observe: [load_case.question, load_case.text]
    expect:
      repair: none
      expectations:
        - id: answered
          type: not_null
          field: answer
        - id: short
          type: word_count_between
          field: answer
          params: { min: 1, max: 60 }
          severity: warn
        - id: no_hedging
          type: no_forbidden_phrases
          field: answer
          params:
            phrases: ["as an AI", "I think", "it seems"]
          severity: warn
        - id: accurate
          type: llm_judge
          field: answer
          params:
            votes: 3
            context: [load_case.text, load_case.expected_answer]
            rule: >
              The answer says the same thing as the expected answer. Extra
              detail is correct only when the source text supports it.
        - id: grounded
          type: llm_judge
          field: answer
          params:
            context: [load_case.text]
            rule: The answer states nothing that the source text does not support.
        - id: clear
          type: llm_judge
          field: answer
          severity: warn
          params:
            rule: The answer is one or two plain sentences that a customer understands at first reading.

  - name: pick_best
    dependencies: [write_answer]
    kind: tool
    impl: pick_best
    intent: Keep the answer that passed the most rules
    version_consumption:
      source: write_answer
      pattern: merge
    schema: best
    context_scope:
      observe: [write_answer.*]
```

Some points about the rules:

- **`votes: 3` on `accurate`.** The majority of three judge calls is the verdict, and a tie fails. Use more votes on the rule that decides the most.
- **Severity.** `error` rules count in the pass rate of each record. `warn` rules are in the report but do not fail a record. Make the dimensions that you will choose a model on `error`.
- **Required fields.** The `agent_actions.yml` of the example sets `required_by_default: true`, so each schema field is required:

```yaml
tool_path: ["tools"]
schema_path: schema
required_by_default: true
```

### Keep the grader fixed

A judge call uses the vendor of its action. With no `model:` on the rule, it also uses the model of its action. Thus in the workflow above, each model judges its own answers. A model can rate its own answers higher than another judge does. Use the judged numbers to compare the dimensions of one model, and read the answers before you trust a small difference between models.

To compare the models with one grader, put the three models behind one OpenAI-compatible gateway, for example OpenRouter (see [Endpoints](../reference/configuration/endpoints.md)). Then all versions have one vendor, and `model:` on each judged rule names one grader for all of them. The model ids below show the form. Use the ids that your gateway lists:

```yaml
# agent_actions.yml
endpoints:
  openrouter:
    url: https://openrouter.ai/api/v1
    auth: { env: OPENROUTER_API_KEY }
```

```yaml
- name: write_answer
  dependencies: [load_case]
  intent: Answer the question from the source text
  versions:
    range: [1, 3]
  model_vendor: openrouter
  model_name: "{% if i == 1 %}openai/gpt-6-luna{% elif i == 2 %}anthropic/claude-haiku-5-5{% else %}google/gemini-3.8-flash{% endif %}"
  prompt: $eval.Write_Answer
  schema: answer
  context_scope:
    observe: [load_case.question, load_case.text]
  expect:
    repair: none
    expectations:
      - id: accurate
        type: llm_judge
        field: answer
        params:
          votes: 3
          model: anthropic/claude-sonnet-5-5
          context: [load_case.text, load_case.expected_answer]
          rule: >
            The answer says the same thing as the expected answer. Extra
            detail is correct only when the source text supports it.
```

## 5. Try it for free first

Run the workflow in the sandbox before you pay for a real run. The offline mock answers each model call and each judge call, and no key is needed:

```bash
agac run -w answer_eval --sandbox
```

By default, each judge in a sandbox run passes. The example has a scenario file at the project root that makes about 30% of the judge calls fail. Thus the sandbox report shows failures, and the next steps have something to read. `sandbox.answer_eval.yml`:

```yaml
seed: 7
defaults:
  judge: {pass_rate: 0.7}
```

A sandbox verdict does not judge the answer. It tests the connections: each version runs, each rule is checked, the report reads the verdicts and the winner step runs. When the sandbox run is correct, run the workflow for real:

```bash
agac run -w answer_eval
```

## 6. Read the results

`agac expect report` gives one table for each version, and thus for each model:

```bash
agac expect report -w answer_eval
```

Add `--sandbox` to read the sandbox run. The sandbox run of the example gives this report (one table is shown):

```text
write_answer_2  1/3 records passed · 33%  ⚠ 1 non-blocking rule failed: clear (warn) 1/3
┏━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━━┓
┃ Rule       ┃ Type                 ┃ Severity ┃ Passed ┃ Failed ┃ Skipped ┃ Pass rate ┃
┡━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━━┩
│ accurate   │ llm_judge            │  error   │      2 │      1 │       0 │       67% │
│ clear      │ llm_judge            │   warn   │      2 │      1 │       0 │       67% │
│ grounded   │ llm_judge            │  error   │      2 │      1 │       0 │       67% │
│ answered   │ not_null             │  error   │      3 │      0 │       0 │      100% │
│ no_hedging │ no_forbidden_phrases │   warn   │      3 │      0 │       0 │      100% │
│ short      │ word_count_between   │   warn   │      3 │      0 │       0 │      100% │
└────────────┴──────────────────────┴──────────┴────────┴────────┴─────────┴───────────┘
```

`write_answer_1` is `gpt-6-luna`, `write_answer_2` is `claude-haiku-5-5` and `write_answer_3` is `gemini-3.8-flash`. `--json` gives the same counts for a script.

Put the pass rates of the rules side by side. This table is a made-up example of a real run on 40 records:

| Rule | `write_answer_1` | `write_answer_2` | `write_answer_3` |
|------|-----:|-----:|-----:|
| `accurate` | 88% | 90% | 85% |
| `grounded` | 95% | 97% | 80% |
| `clear` | 60% | 58% | 62% |

Read it by row:

- **A rule that fails on every model is a prompt problem.** Here, `clear` is low for the three models. A different model does not fix it. Change the prompt.
- **A rule that fails on one model is a model-choice problem.** Here, `grounded` is low only for `write_answer_3`. That model adds facts that the text does not hold. Choose another model, or keep that model only where grounding matters less.

Then change one thing, run again and compare:

```text
   ┌──────────────────────────────────────────────────────────┐
   │                                                          │
   ▼                                                          │
 change the prompt ──► agac run ──► agac expect report ──► read by row
 (or the model)                                          (prompt or model?)
```

To see why a record failed, read its verdict. Each rule outcome holds a `detail`, for example the reason of the judge:

```bash
agac records -w answer_eval -A write_answer_2 --field content.write_answer_2.expect.outcomes
```

To stop CI when the quality goes down, give the report a threshold. [`--fail-under`](../reference/cli/expect.md#gating-ci-with-a-threshold) exits with a non-zero code when the pass rate of an action is below the threshold.

## 7. Optional: pick a winner for each record

The report compares the models over the full set. To keep the best answer for each record, add a tool that reads the merged versions. A version merge gives the tool one record that holds the output of each version under its own name, `write_answer_1` to `write_answer_3`. Each output holds the answer and its verdict under `expect`. The `pick_best` action is the last action of the workflow above.

`tools/answer_eval/pick_best.py`:

```python
from agent_actions import udf_tool

MODELS = {
    "write_answer_1": "gpt-6-luna",
    "write_answer_2": "claude-haiku-5-5",
    "write_answer_3": "gemini-3.8-flash",
}


@udf_tool()
def pick_best(data: dict, **kwargs) -> dict:
    def rules_passed(version: str) -> int:
        outcomes = data[version]["expect"]["outcomes"]
        return sum(outcome["passed"] for outcome in outcomes if not outcome["skipped"])

    best = max(MODELS, key=rules_passed)
    return {"best_model": MODELS[best], "best_answer": data[best]["answer"]}
```

`schema/answer_eval/best.yml`:

```yaml
name: best
fields:
  - id: best_model
    type: string
  - id: best_answer
    type: string
```

Some points about the tool:

- **Skipped rules do not count.** A judge rule is skipped when `judge_budget` is used up. A skipped rule says nothing about the answer, so it is not a miss.
- **Ties.** On a tie, `max` keeps the first version.
- **Weights.** Count only the `error` rules, or give each rule a weight, if some rules matter more.
- **A record that one model failed gets no winner.** When a version fails a record (for example, the provider refuses it after its retries), agac skips that record in the merge. Thus each record that the tool gets holds all three versions, each with its verdict.

To read the winners:

```bash
agac records -w answer_eval -A pick_best --field content.pick_best.best_model
```

## 8. Compare prompt changes over time

Keep the eval set and the rules fixed. After each change of the prompt or the model, run the workflow and get the JSON report:

```bash
agac run -w answer_eval
agac expect report -w answer_eval --json
```

Save the JSON of each run in a file with the date in its name. Compare each report with the last one. A rule whose pass rate went down tells you what the change broke.

To see what the change did to each record, compare the traces of the two runs. Give the first run a label, change the prompt, and run the version again:

```bash
agac run -w answer_eval --label baseline
agac run -w answer_eval --rerun write_answer_2
agac traces -w answer_eval -A write_answer_2 --diff previous current
```

Each version is its own action, so `-A write_answer_2` compares one model across the two runs. The diff shows, for each case, the change in the prompt and in the answer. To keep the baseline past the store's retention, save it with `--save-run` (see [Compare Two Runs](../reference/cli/traces.md#compare-two-runs)).

When the rules agree with your own reading of the answers, you can let them enforce: change `repair: none` to a repair policy (see [Repairing instead of observing](../reference/validation/expectations.md#repairing-instead-of-observing)). Keep a copy of the workflow in observe mode for the evaluation, so that the report keeps measuring the prompt and not the repair loop.

When a rule fails on many cases, let a tuner model rewrite the prompt from those failures. [`agac tune`](./prompt-tuning.md) proposes a new prompt and keeps it only if held-back cases prefer it.

## See also

- [Versions](../reference/execution/versions.md): versioned actions and the version merge
- [AI Expectations](../reference/validation/expectations.md): every rule type, `llm_judge`, severity and repair
- [`agac expect`](../reference/cli/expect.md): the report and its threshold
- [Sandbox Runs](./sandbox.md): the mock provider and the scenario file
- [Prompt Tuning](./prompt-tuning.md): rewrite the prompt of one action from its failures
