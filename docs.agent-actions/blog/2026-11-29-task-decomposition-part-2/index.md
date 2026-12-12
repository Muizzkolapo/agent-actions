---
title: "Task Decomposition: How One Record Moves Through a Step in agent-actions (Part 2)"
slug: task-decomposition/inside-agac
date: 2026-11-29T09:01:00Z
authors: [muizz]
tags:
  - task-decomposition
  - internals
description: "How one record moves through a step in agac: the files that take part, the compiled prompt and request the model receives, and the data-engineering techniques agac applies to every answer."
series: task-decomposition
series_part: 2
draft: true
---

[agac (Agent-Actions)](https://github.com/Muizzkolapo/agent-actions) is an open-source framework for running LLM work over many records. A record is one item of input, such as one support ticket, one contract or one documentation page, and agac runs the same steps for each one. You declare the work as a workflow in YAML. Each step is an action: a model call with its own prompt, schema and model, or a Python function that makes no model call at all. The order of the actions is fixed before the run, and agac checks the whole workflow before it makes a single paid call. Its design comes from data engineering: agac treats each model call as one transformation in a data pipeline, with a schema, tests, lineage and reruns that never bill the same work twice.

{/* truncate */}

Part 1 showed why to decompose a job into narrow steps: each step asks for one thing, so a lower-cost or local model can do it, and the cost of the job moves from the API bill to engineering. This post shows the engineering that agac does for you. It follows one record through one step, shows the exact prompt and request the model receives, and explains how agac treats every model answer like data in a pipeline.

The example is the support workflow from agac's examples. It runs in JSON mode, in which each model step has a one-field schema file and the last line of each prompt asks for that field, and Part 3 gives its workflow file. It takes one support ticket through the nine steps below. The ticket we follow is T-356, "Intermittent API Authentication Failures", one of the 12 tickets that ship with the example, which come from a public help-desk dataset. The last two steps are `golden_check`, a tool step that compares each result with a golden record (the severity comes from the dataset, a person set the type and the area, and the routing rules give the team), and `review_triage`, the last step, where a person sees each triage next to its golden record and approves or rejects it.

| Step | Asks the model for | Sees |
| --- | --- | --- |
| `classify_issue` | One field: `issue_type` | Title, body, labels |
| `assess_severity` | One field: `severity` | Title, body, the category |
| `identify_area` | One field: `product_area` | Title, body, the category |
| `assign_team` | One field: `assigned_team` | The three answers above and the routing rules |
| `summarize_issue` | One field: `summary`, one line | Title, body, the three answers |
| `draft_response` | One field: the reply, only when severity is not low | The title, the category, the severity, the summary and the team; not the raw body |
| `format_output` | Nothing. A Python function applies the routing rules and sets the status: ready, or needs\_person with the reasons | Every answer above, and the routing rules |
| `golden_check` | Nothing. A Python function compares the result with the golden record and lists the differences | The result, and the golden records |
| `review_triage` | Nothing. A person approves or rejects each triage | The result, next to its golden values |

The full workflow file is in Part 3.

## The building blocks

A workflow is a graph of actions. Each action names the actions it depends on, and agac runs every action whose dependencies are done, in parallel where it can. Five features decide where you can set step boundaries. The examples are from the support workflow.

| Feature | Config | What it does | Example |
| --- | --- | --- | --- |
| The record carries every answer | `action.field` | Each action adds its answer to the record under its own name. A later action names it as `action.field` and reads it directly, with no integration code. The original input is under `source` | `assign_team` reads `assess_severity.severity` |
| Each step sees only what it declares | `context_scope` | Lists the fields that reach the prompt (`observe`) and the fields that must not (`drop`). The prompt is smaller, and one step can be kept from seeing what another knows | `assess_severity` drops the reporter's labels (`source.labels`) |
| A guard decides before the call | `guard` | A condition checked before the model call. When it is false, the record skips the step or is removed | `draft_response` is skipped when the severity is low |
| Code is a peer of the model | `kind: tool` | A Python function is a step in the same graph. A decision that follows a rule goes here, not into a prompt | `format_output` applies the routing rules and sets the status |
| Every answer has a contract | `schema`, `expect` | A schema fixes the shape of an answer and rules check its content. A failed rule sends the answer back to the model with the reason | `assigned_team` must be one of the six teams |

The diagram follows one record through one action: `assess_severity` from the support workflow, which reads the ticket and rates how severe it is. This is a judgement that no rule table can make, so it is the kind of step that belongs with a model. The full workflow file is in Part 3. The diagram shows every file that takes part and the point where each one joins.

<figure className="dia">
  <img src="/img/blog/task-decomposition/one-record-through-one-step.png" alt="Fig. 1, one record through one step, assess_severity: read the record, context_scope drops the labels, render, model, check against the schema file and the action's rule, write, store" />
</figure>

Read the diagram from top to bottom. The line at the top lists three checks that run before anything else: the guard, "was this record already answered in an earlier run?" and "did an earlier step fail this record?". Each one can end the record's trip with no model call, which is why a narrow step that does not apply to a record costs nothing. Then each box is one stage, and the text on its right shows the files and values for this record:

1. **Read the record.** The ticket came from the input files in `agent_io/staging/`. By now the record also carries the answer of the step before this one, `classify_issue`, under the name of the step that wrote it.
2. **context\_scope.** The workflow file lists the three values this step may see: the ticket title, the body and the category. It also lists the reporter's labels under `drop`, so they never reach the model; a model that sees the reporter's tag, here "software", tends to lean on it, and the rating should come from the ticket itself. A step can also read seed data, fixed reference data that every record can use, kept as files in `seed_data/`; the next step, `assign_team`, reads the routing rules in `routing_rules.json` that way, loaded once at the start of the run, as `seed.routing_rules`.
3. **Render.** The prompt templates are in `prompt_store/`. agac fills each `{{ }}` placeholder in this step's template with its value. The result, shown under the template, is the only prompt the model sees.
4. **Model.** One call to the model, which returns `{"severity": "high"}`. In a tool step, a Python function takes the place of this call, and everything else in the diagram stays the same.
5. **Check.** The answer must match the schema file and pass the action's `accepted_values` rule. If it fails, agac asks the model again and includes the reason (the dashed loop). If it is still failing when the tries run out, you choose in advance what happens: keep the last answer, marked as failed, or set the record aside so that later steps skip it.
6. **Write.** agac adds the answer to the record as `assess_severity.severity`. Nothing that an earlier step wrote is changed.
7. **Store.** agac saves the record to a SQLite database in `agent_io/store/`, with its disposition: a short status that says what happened to the record at this step, such as success, skipped or failed. A copy of this step's output also goes to `agent_io/target/assess_severity/`.

The dashed line at the bottom shows where the answer goes next: the next steps, `assign_team` and `summarize_issue`, read `assess_severity.severity` from the same record, and the guard on `draft_response` checks it.

The schema file, `assess_severity.yml`, fixes the shape of the answer, and the action's expect: block carries its rule.

## The compiled prompt, and what reaches the model

Rendering produces the compiled prompt: the template with every `{{ }}` replaced by a value from the record or the seed data. For the record above, `assess_severity` compiles to this:

```
You are assessing the severity of a support ticket.

**Title**: Intermittent API Authentication Failures

**Description**: Hi there, I'm experiencing persistent issues with our enterprise cloud-based application where specific API endpoints intermittently fail to authenticate. This requires a detailed investigation and manual adjustment of the API authentication settings. Could you also inspect the token management protocols? Your assistance would be greatly appreciated! Thank you!! Alex Johnson | Cloud Solutions Specialist Acme Co. ● Remote ● He/Him/His

**Issue Type**: bug

Rate the severity as exactly ONE of:
- critical (production down, data loss, security breach)
- high (major feature broken, blocking multiple users)
- medium (feature degraded, workaround exists)
- low (cosmetic, minor inconvenience, nice-to-have)

Return the level in severity, for example {"severity": "high"}.
```

This is everything the model knows about the ticket. The reporter's labels are not in it, because the action lists them under `drop`.

agac then turns the compiled prompt into a request for the provider, the company whose API runs the model, such as OpenAI, Anthropic or Google. Three inputs go into it: the compiled prompt, the observed fields, and the schema compiled into the provider's own format.

<figure className="dia">
  <img src="/img/blog/task-decomposition/from-compiled-prompt-to-request.png" alt="Fig. 2, how the prompt is sent to the model: the compiled prompt, the observed fields and the compiled schema become one request to the provider" />
</figure>

The three boxes on the left are the inputs, and the box in the middle is the request that agac builds from them, one request for each record. The request has three parts:

- `model` names the model to run.
- `messages` holds the text. The compiled prompt goes in the `system` message, which carries the instructions. The observed fields go in the `user` message, which carries the input data. A field that the prompt already prints is not sent a second time, so for this step, whose prompt prints all three, the user message is an empty `{}`.
- `response_format` sends the compiled schema, which asks the model to reply in JSON of that shape. agac does not turn on the provider's strict mode, so the provider does not enforce the schema; the guarantee is agac's own check of the answer after the call, and the field is listed under `required` in the schema file so that an empty answer fails that check.

The answer on the right then goes to the Check stage of the first diagram, and from there to the record.

With `model_vendor: openai` and the schema file from the diagram above, the request for this record is:

```python
client.chat.completions.create(
    model="gpt-6-luna",
    messages=[
        {"role": "system", "content": "<the compiled prompt above>"},
        {"role": "user", "content": "{}"},   # all three fields are already in the prompt
    ],
    response_format={
        "type": "json_schema",
        "json_schema": {
            "name": "assess_severity",
            "schema": {
                "type": "object",
                "properties": {
                    "severity": {
                        "type": "string",
                        "enum": ["critical", "high", "medium", "low"],
                    },
                },
                "required": ["severity"],
                "additionalProperties": False,
            },
        },
    },
)
```

The model returns `{"severity": "high"}`. agac parses it, checks it against the schema and the `expect:` rules, and writes it to the record.

The same action works with any provider, because agac does this last step for you. Each provider takes the schema in its own way:

| Provider | How the schema is sent |
| --- | --- |
| OpenAI, Groq | `response_format: json_schema` |
| Anthropic | As a tool definition |
| Gemini | `response_mime_type: application/json`, with the schema in the prompt text |
| Ollama (local) | The `format` parameter |
| Ollama Cloud | In the prompt text |

You write the schema once in YAML. agac sends it in each provider's own form and checks every reply against it the same way, so the next step reads the same named fields whichever model answered. That is why a step can move between providers, or to a local model, by changing only the model lines.

agac stores every compiled prompt, the observed fields and the raw answer in the `prompt_trace` table, one row for each record and each retry, so you can always check exactly what the model saw by running the command below.

```bash
agac traces -w support_resolution -A assess_severity
```

## Model output as a data transformation

Most LLM tools treat a model call as a conversation: text goes in, text comes out, and your code deals with whatever comes back. agac treats it as a step in a data pipeline. Each action takes records in, transforms them, and writes records out, and the model is one way to do the transformation; a Python function is another. Because of that, the techniques that data engineers use to keep pipelines correct apply to model output too.

The most important of these techniques is the boundary between the model and the rest of the pipeline. A data engineer does not trust a file from an outside system: it is checked against a schema and tested before anything downstream reads it, and invalid rows are set aside instead of being passed on. agac applies the same rule to every model answer. The answer must match the action's schema and pass its `expect:` rules before agac writes it to the record. An answer that never passes is, by default, kept with its failed checks attached, so that a later guard can filter it; with `on_exhausted: fail`, it is stored with an exhausted status, and the actions after it do not process that record.

Here is how each data-engineering technique appears in agac. You do not need to know these terms already; the second column says what each one means.

| Data-engineering technique | What it means | In agac |
| --- | --- | --- |
| Staging area | Raw input lands in one place before any processing | Input files go in `agent_io/staging/` |
| Transformation step | One step that turns its input into a new output | An action: a model call or a Python function, with the same contract |
| Dependency graph | Each step names the steps it reads from, so the order follows from the data | `dependencies`, and fields read as `action.field` |
| Column selection | A step reads only the columns it needs | `context_scope`: `observe` and `drop` |
| Filter | Rows that do not apply are removed before the work | A `guard` with `on_false: filter` |
| Reference tables | Small, fixed lookup data that every row can use | Seed data in `seed_data/` |
| Schema contract and data tests | Every output must have the declared shape and pass declared checks | `schema` and `expect:` rules |
| Per-row and whole-file steps | Most steps work row by row; some need all rows at once to group, count or remove duplicates | `granularity: Record` and `granularity: File` |
| Quarantine | Invalid rows are set aside with the reason, not deleted and not passed on | A failed or exhausted status, listed by `agac dispositions --quarantined` |
| Lineage | You can trace every output back to the input that produced it | Each record carries `source_guid`, `target_id` and `parent_target_id` |
| Incremental runs | A rerun processes only what is new or changed, and keeps what is done | Records already answered keep their answers; a crashed run resumes where it stopped |
| Targeted rebuild | Rebuild one step and everything after it, and nothing else | `agac run -w support_resolution --rerun assign_team` |
| Full refresh | Throw away all results and start again | `agac run -w support_resolution --fresh` |
| Batch processing | Send many rows at once at a lower price, when you can wait | `run_mode: batch` uses the provider's batch API |
| Audit log | Every change to a row is recorded | The record's state history, and the `prompt_trace` table |

Each record carries this information with it. After `classify_issue` and `assess_severity` have run, the stored record looks like this (shortened):

```json
{
  "source_guid": "a9c26df8-2b3d-56ac-aeec-11b9090cfcb9",
  "content": {
    "source": { "id": "T-356", "title": "Intermittent API Authentication Failures",
                "body": "Hi there, I'm experiencing persistent issues ...", "labels": ["software"] },
    "classify_issue": { "issue_type": "bug" },
    "assess_severity": { "severity": "high" }
  },
  "_state": "processed",
  "_state_history": [ ... ]
}
```

The input stays under `source`, and each action adds its answer under its own name, so nothing an earlier step wrote is overwritten. `source_guid` is computed from the input itself, so the same ticket gets the same id in every run. That is what lets agac know which records are already done.

Three of these techniques matter most for cost.

**Incremental runs.** Completed work is not billed again, because if a run stops at record 3,000 of 5,000, the next run starts at record 3,001. Editing a prompt does not rerun anything by itself: the records already answered keep their answers, new records use the new prompt, and agac tells you which actions hold answers from more than one version. When you want every record answered again under the new prompt, you say so with `--rerun`, for that action and the actions after it only.

**Quarantine.** A record that fails at one step is set aside with its reason while the other records continue, so one failure does not hold up the rest of the run. Afterwards, `agac dispositions` shows how many records each action processed, skipped and failed, and `agac retry` sends only the failed ones again.

**Lineage and the audit log.** For any answer, you can find the input record it came from, the compiled prompt that produced it, the raw reply and every retry. `agac preview` shows what each action wrote, and `agac traces` shows what each model saw. When an answer is wrong, you look it up instead of trying to reproduce it.

## Changing the model

Because each step asks for one narrow thing, the model becomes a setting you can change rather than a decision that shapes the whole workflow. The support workflow chooses its model in one place, the `defaults:` block of the workflow file, and marks each line that names the model with a `# use_model` comment:

```yaml
defaults:
  json_mode: true                    # every step returns JSON
  model_vendor: ollama_local                                                    # use_model
  model_name: gemma4:e2b                                                        # use_model
  vendor_params: {think: false, options: {num_ctx: 8192, num_predict: 1024}}    # use_model
  # api_key: OPENAI_API_KEY                                                     # use_model
```

`bash use_model.sh openai` rewrites the marked lines to `gpt-6-luna` on OpenAI and turns on the `api_key` line, `bash use_model.sh local` sets them back to Gemma 4 E2B on Ollama and pulls the model the first time, and `bash use_model.sh status` shows which model the workflow uses. The script changes only the marked lines, so the rest of the workflow file stays as it is. Any action can also set its own `model_vendor` and `model_name`, so a step that needs more can get a more capable model while the rest stay on a lower-cost one. When the quality of a step is poor, I change the shape of the work before I change the model.

Part 3 puts all of this to work: six patterns for setting step boundaries, each with its config from the support workflow.
