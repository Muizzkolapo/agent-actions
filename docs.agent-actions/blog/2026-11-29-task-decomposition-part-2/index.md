---
title: "Inside agac, from one record to the model and back"
slug: task-decomposition/inside-agac
date: 2026-11-29T09:01:00Z
authors: [muizz]
tags:
  - task-decomposition
  - internals
description: "How one record reaches the model in agac, what the model receives, and the data-engineering techniques agac applies to every answer."
series: task-decomposition
series_part: 2
draft: true
---

agac (Agent Actions) is an open-source framework for running LLM work over many records. A record is one item of input, such as one support ticket, one contract or one documentation page, and agac runs the same steps for each one. You declare the work as a workflow in YAML. Each step is an action: a model call with its own prompt, schema and model, or a Python function that makes no model call at all. The order of the actions is fixed before the run, and agac checks the whole workflow before it makes a single paid call. Its design comes from data engineering: agac treats each model call as one transformation in a data pipeline, with a schema, tests, lineage and reruns that never bill the same work twice.

{/* truncate */}

Part 1 showed why to decompose a job into narrow steps: each step asks for one thing, so a lower-cost or local model can do it, and the cost of the job moves from the API bill to engineering. This post shows the engineering that agac does for you. It follows one record through one step, shows the exact prompt and request the model receives, and explains how agac treats every model answer like data in a pipeline.

The example is the support workflow from agac's examples. It takes one support ticket, such as "CSV export fails. Export returns 500 for all users.", through seven steps:

| Step              | Asks the model for                                  | Sees                                                     |
|-------------------|-----------------------------------------------------|----------------------------------------------------------|
| `classify_issue`  | One field: `issue_type`                             | Title, body, labels                                      |
| `assess_severity` | One field: `severity`                               | Title, body, the category                                |
| `identify_area`   | One field: `product_area`                           | Title, body, the category                                |
| `assign_team`     | One field: `assigned_team`                          | The three answers above and the routing rules            |
| `summarize_issue` | One field: `summary`, one line                      | Title, body, the three answers                           |
| `draft_response`  | One field: the reply, only when severity is not low | The severity, the summary and the team; not the raw body |
| `format_output`   | Nothing. It is a Python function                    | Every answer above                                       |

The full workflow file is in Part 3.

## The building blocks {/* #the-building-blocks */}

A workflow is a graph of actions. Each action names the actions it depends on, and agac runs every action whose dependencies are done, in parallel where it can. Five features decide where you can set step boundaries. The examples are from the support workflow.

| Feature                              | Config             | What it does                                                                                                                                                                                  | Example                                                         |
|--------------------------------------|--------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------|
| The record carries every answer      | `action.field`     | Each action adds its answer to the record under its own name. A later action names it as `action.field` and reads it directly, with no integration code. The original input is under `source` | `assign_team` reads `assess_severity.severity`                  |
| Each step sees only what it declares | `context_scope`    | Lists the fields that reach the prompt (`observe`) and the fields that must not (`drop`). The prompt is smaller, and one step can be kept from seeing what another knows                      | `assess_severity` drops the reporter's labels (`source.labels`) |
| A guard decides before the call      | `guard`            | A condition checked before the model call. When it is false, the record skips the step or is removed                                                                                          | `draft_response` is skipped when the severity is low            |
| Code is a peer of the model          | `kind: tool`       | A Python function is a step in the same graph. A decision that follows a rule goes here, not into a prompt                                                                                    | `format_output` assembles the final record                      |
| Every answer has a contract          | `schema`, `expect` | A schema fixes the shape of an answer and rules check its content. A failed rule sends the answer back to the model with the reason                                                           | `assigned_team` must be one of the six teams                    |

The diagram follows one record through one action: `assign_team` from the support workflow, which chooses the team. The full workflow file is in Part 3. The diagram shows every file that takes part and the point where each one joins.

<figure className="dia">
  <img src="/img/blog/task-decomposition/one-record-through-one-action-in-agac.svg" alt="One record through one action in agac" />
  <figcaption>One record through one action in agac</figcaption>
</figure>

Read the diagram from top to bottom. The line at the top lists three checks that run before anything else: the guard, "was this record already answered in an earlier run?" and "did an earlier step fail this record?". Each one can end the record's trip with no model call, which is why a narrow step that does not apply to a record costs nothing. Then each box is one stage, and the text on its right shows the files and values for this record:

1.  **Read the record.** The ticket came from the input files in `agent_io/staging/`. By now the record also carries the answers of the three steps before this one, each under the name of the step that wrote it.
2.  **context_scope.** The workflow file lists the four values this step may see. The ticket title, body and labels are not on the list, so they never reach the model. One of the four values is seed data: fixed reference data that every record can use, kept as files in `seed_data/`. The routing rules in `routing_rules.json` were loaded once at the start of the run and are read here as `seed.routing_rules`.
3.  **Render.** The prompt templates are in `prompt_store/`. agac fills each `{{ }}` placeholder in this step's template with its value. The result, shown under the template, is the only prompt the model sees.
4.  **Model.** One call to the model, which returns `{"assigned_team": "backend"}`. In a tool step, a Python function takes the place of this call, and everything else in the diagram stays the same.
5.  **Check.** The answer must match the schema file, including its `accepted_values` rule. If it fails, agac asks the model again and includes the reason (the dashed loop). If it is still failing when the tries run out, you choose in advance what happens: keep the last answer, marked as failed, or set the record aside so that later steps skip it.
6.  **Write.** agac adds the answer to the record as `assign_team.assigned_team`. Nothing that an earlier step wrote is changed.
7.  **Store.** agac saves the record to a SQLite database in `agent_io/store/`, with its disposition: a short status that says what happened to the record at this step, such as success, skipped or failed. A copy of this step's output also goes to `agent_io/target/assign_team/`.

The dashed line at the bottom shows where the answer goes next: the next step, `draft_response`, reads `assign_team.assigned_team` from the same record.

The schema file, `assign_team.yml`, fixes the shape of the answer and carries its rule.

## The compiled prompt, and what reaches the model {/* #the-compiled-prompt-and-what-reaches-the-model */}

Rendering produces the compiled prompt: the template with every `{{ }}` replaced by a value from the record or the seed data. For the record above, `assign_team` compiles to this:

```text
You are routing a support ticket to the right team.

**Issue Type**: bug
**Severity**: high
**Product Area**: api

**Routing Rules**: {"teams": {"backend": {"areas": ["api", "authentication", "infrastructure"], "handles": ["bug", "performance"]}, "frontend": {"areas": ["ui"], "handles": ["bug", "feature_request"]}, "billing": {"areas": ["billing", "account_issue"], "handles": ["account_issue", "bug", "question"]}, "platform": {"areas": ["integrations", "reports"], "handles": ["feature_request", "bug"]}, "docs": {"areas": ["documentation"], "handles": ["question"]}, "support": {"areas": [], "handles": ["question"], "note": "Default team when no other match"}}, "escalation": {"critical": "Route to backend regardless of area", "high": "Route to area-specific team"}}

Based on the routing rules, which team should handle this? Return the team name in assigned_team.
```

This is everything the model knows about the ticket. The title, the body and the reporter's labels are not in it, because the action does not list them under `observe`.

agac then turns the compiled prompt into a request for the provider, the company whose API runs the model, such as OpenAI, Anthropic or Google. Three inputs go into it: the compiled prompt, the observed fields, and the schema compiled into the provider's own format.

<figure className="dia">
  <img src="/img/blog/task-decomposition/from-compiled-prompt-to-request.svg" alt="From compiled prompt to request" />
  <figcaption>From compiled prompt to request</figcaption>
</figure>

The three boxes on the left are the inputs, and the box in the middle is the request that agac builds from them, one request for each record. The request has three parts:

- `model` names the model to run.
- `messages` holds the text. The compiled prompt goes in the `system` message, which carries the instructions. The observed fields go in the `user` message, which carries the input data.
- `response_format` sends the compiled schema, which makes the model reply in JSON of that shape.

The answer on the right then goes to the Check stage of the first diagram, and from there to the record.

With `model_vendor: openai` and the schema file from the diagram above, the request for this record is:

```text
client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[
        {"role": "system", "content": "<the compiled prompt above>"},
        {"role": "user", "content": "{'classify_issue': {'issue_type': 'bug'}, "
                                    "'assess_severity': {'severity': 'high'}, "
                                    "'identify_area': {'product_area': 'api'}}"},
    ],
    response_format={
        "type": "json_schema",
        "json_schema": {
            "name": "assign_team",
            "schema": {
                "type": "object",
                "properties": {"assigned_team": {"type": "string"}},
                "required": [],
                "additionalProperties": False,
            },
        },
    },
)
```

The model returns `{"assigned_team": "backend"}`. agac parses it, checks it against the schema and the `expect:` rules, and writes it to the record.

The same action works with any provider, because agac does this last step for you. Each provider takes the schema in its own way:

| Provider       | How the schema is sent                                                     |
|----------------|----------------------------------------------------------------------------|
| OpenAI, Groq   | `response_format: json_schema`                                             |
| Anthropic      | As a tool definition                                                       |
| Gemini         | `response_mime_type: application/json`, with the schema in the prompt text |
| Ollama (local) | The `format` parameter                                                     |
| Ollama Cloud   | In the prompt text                                                         |

You write the schema once in YAML. agac sends it in each provider's own form and checks every reply against it the same way, so the next step reads the same named fields whichever model answered. That is why a step can move between providers, or to a local model, by changing two lines.

You never have to guess what the model saw. agac stores every compiled prompt, the observed fields and the raw answer in the `prompt_trace` table, one row for each record and each retry:

```bash
agac traces -w support_resolution -a assign_team
```

## Model output as a data transformation {/* #model-output-as-a-data-transformation */}

Most LLM tools treat a model call as a conversation: text goes in, text comes out, and your code deals with whatever comes back. agac treats it as a step in a data pipeline. Each action takes records in, transforms them, and writes records out, and the model is one way to do the transformation; a Python function is another. Because of that, the techniques that data engineers use to keep pipelines correct apply to model output too.

The most important one is the boundary. A data engineer does not trust a file from an outside system: it is checked against a schema and tested before anything downstream reads it, and invalid rows are set aside instead of being passed on. agac applies the same rule to every model answer. The answer must match the action's schema and pass its `expect:` rules before agac writes it to the record. An answer that never passes is stored with a failed status, and the actions after it do not process that record, so an invalid answer cannot propagate through the rest of the pipeline.

Here is how each data-engineering technique appears in agac. You do not need to know these terms already; the second column says what each one means.

| Data-engineering technique     | What it means                                                                               | In agac                                                                             |
|--------------------------------|---------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------|
| Staging area                   | Raw input lands in one place before any processing                                          | Input files go in `agent_io/staging/`                                               |
| Transformation step            | One step that turns its input into a new output                                             | An action: a model call or a Python function, with the same contract                |
| Dependency graph               | Each step names the steps it reads from, so the order follows from the data                 | `dependencies`, and fields read as `action.field`                                   |
| Column selection               | A step reads only the columns it needs                                                      | `context_scope`: `observe` and `drop`                                               |
| Filter                         | Rows that do not apply are removed before the work                                          | A `guard` with `on_false: filter`                                                   |
| Reference tables               | Small, fixed lookup data that every row can use                                             | Seed data in `seed_data/`                                                           |
| Schema contract and data tests | Every output must have the declared shape and pass declared checks                          | `schema` and `expect:` rules                                                        |
| Per-row and whole-file steps   | Most steps work row by row; some need all rows at once to group, count or remove duplicates | `granularity: Record` and `granularity: File`                                       |
| Quarantine                     | Invalid rows are set aside with the reason, not deleted and not passed on                   | A failed or exhausted status, listed by `agac dispositions --quarantined`           |
| Lineage                        | You can trace every output back to the input that produced it                               | Each record carries `source_guid`, `target_id` and `parent_target_id`               |
| Incremental runs               | A rerun processes only what is new or changed, and keeps what is done                       | Records already answered keep their answers; a crashed run resumes where it stopped |
| Targeted rebuild               | Rebuild one step and everything after it, and nothing else                                  | `agac run --rerun assign_team`                                                      |
| Full refresh                   | Throw away all results and start again                                                      | `agac run --fresh`                                                                  |
| Batch processing               | Send many rows at once at a lower price, when you can wait                                  | `run_mode: batch` uses the provider's batch API                                     |
| Audit log                      | Every change to a row is recorded                                                           | The record's state history, and the `prompt_trace` table                            |

Each record carries this information with it. After `classify_issue` and `assess_severity` have run, the stored record looks like this (shortened):

```yaml
{
  "source_guid": "a3f7c291-8d1c-5f83-be54-2b9ef2a548bb",
  "content": {
    "source": { "id": "T-1042", "title": "CSV export fails", "body": "Export returns 500 for all users" },
    "classify_issue": { "issue_type": "bug" },
    "assess_severity": { "severity": "high" }
  },
  "_state": "processed",
  "_state_history": [ ... ]
}
```

The input stays under `source`, and each action adds its answer under its own name, so nothing an earlier step wrote is overwritten. `source_guid` is computed from the input itself, so the same ticket gets the same id in every run. That is what lets agac know which records are already done.

Three of these techniques matter most for cost.

**Incremental runs mean completed work is never billed again.** If a run stops at record 3,000 of 5,000, the next run starts at record 3,001. Editing a prompt does not rerun anything by itself: the records already answered keep their answers, new records use the new prompt, and agac tells you which actions hold answers from more than one version. When you want every record answered again under the new prompt, you say so with `--rerun`, for that action and the actions after it only.

**Quarantine keeps one failure from costing the rest.** A record that fails at one step is set aside with its reason. The other records continue. Afterwards, `agac dispositions` shows how many records each action processed, skipped and failed, and `agac retry` sends only the failed ones again.

**Lineage and the audit log make every answer explainable.** For any answer, you can find the input record it came from, the compiled prompt that produced it, the raw reply and every retry. `agac preview` shows what each action wrote, and `agac traces` shows what each model saw. When an answer is wrong, you look it up instead of trying to reproduce it.

## The model is one line {/* #the-model-is-one-line */}

Because each step asks for one narrow thing, the model is a setting, not a commitment. The support workflow can choose its model in one place, at the top of the workflow file, with a Jinja variable that the defaults read (agac reads the workflow file through Jinja, a template language, before it runs):

```json
{% set profile = 'flash' %}
{% set profiles = {
  'local':  {'vendor': 'ollama_local', 'model': 'llama3'},
  'flash':  {'vendor': 'gemini',       'model': 'gemini-flash-lite-latest'},
  'openai': {'vendor': 'openai',       'model': 'gpt-4o-mini'} } %}

defaults:
  model_vendor: {{ profiles[profile].vendor }}
  model_name: {{ profiles[profile].model }}
```

Change the profile from `flash` to `local`, and every step runs on a local model through Ollama. Any action can also set its own `model_vendor` and `model_name`, so a step that needs more can get a more capable model while the rest stay on a lower-cost one. The rule we follow is simple: do not change the model to fix a quality problem; change the shape of the work.

Part 3 puts all of this to work: six patterns for setting step boundaries, each with its config from the support workflow.
