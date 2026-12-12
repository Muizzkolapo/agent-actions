---
title: "Task Decomposition, How One Record Moves Through a Step in agent-actions (Part 2)"
slug: task-decomposition/inside-agac
date: 2026-11-29T09:01:00Z
authors: [muizz]
tags:
  - task-decomposition
  - internals
description: "How one record moves through a step in agac. The files that take part, the compiled prompt and request the model receives, and the data-engineering techniques agac applies to every answer."
series: task-decomposition
series_part: 2
draft: true
---

In Part 1 we saw that a big job goes better when we cut it into small steps. Each step asks the model for one thing, and one thing is easy enough that a cheaper model, or even one running on your own laptop, can do it. So the money that used to go to the API bill now goes into building a good pipeline instead. But what does that pipeline actually look like? That is what this part is about. We are going to take one record, push it through one step, and watch closely. We will read the exact prompt the model gets, word for word, and the exact request that goes out to it. And then we will see the trick that makes the whole thing work, which is that agac treats every answer from the model the way a data pipeline treats a row of data.

{/* truncate */}

[agac (Agent-Actions)](https://github.com/Muizzkolapo/agent-actions) is an open-source framework for running LLM workflows over large volumes of structured data. It provides an interface for you to declare the steps once in YAML, and the agac engine runs them on every record, in your defined manner each time, with checks, retries and lineage built in.

A record is the unit that agac works on. It is one item of the input data, such as one support ticket, one contract or one documentation page. Each record keeps its own id through the entire workflow, so you can trace and explain everything that happened to that record at each step.

The idea of how agac processes a record comes from data engineering rather than software engineering. Given a support ticket, we don't build a software application that uses AI to handle it. Instead, we build a data pipeline around the ticket and the daily work it needs, the way a data team builds one around each row of a table. That lets us use practices that data engineering has tested for years, such as a contract for each step, tests on each output, lineage, and reruns of only what failed. A model can still answer differently from one run to the next, but the pipeline around it restores the balance. Each record passes through checks that the person who runs and reviews the workflow can make stricter or relax, and a record that fails is caught on its own instead of being lost in the run. For instance, if we built this with software engineering practices, we would write an application, add the API integrations, and call the model from the code each time a ticket needs a decision. With agac, we build a workflow instead. The pipeline processes the tickets as records and writes the results to a database, where a human in the loop reviews them, or another ai agent picks them up and acts on them. In this sense, agac is the engine behind smart LLM applications. It does the repeatable work of running, checking and storing the results, so the people and the agents around it only have to use them.

Each step is an action where action is either a model call with its own prompt, schema and model selection, or a Python function that calls no model at all. Due to a simple fact that the order of the actions is fixed before the run, agac can easily check the whole workflow before it makes a single paid call. It also treats each model call as one transformation in a data pipeline, the same idea that dbt brought to SQL.

The example is the same support workflow we used in Part 1, which ships with agac's examples. It runs in JSON mode, in which each model step has a one-field schema file and the last line of each prompt asks for that field. It takes one support ticket through the nine steps shown in the table below. The ticket we follow is T-356, "Intermittent API Authentication Failures", one of the 12 tickets that ship with the example, which come from a public help-desk dataset. The last two steps are golden\_check, a tool step that compares each result with a golden record (the severity comes from the dataset, a person set the type and the area, and the routing rules give the team), and review\_triage, the last step, where a person sees each triage next to its golden record and approves or rejects it.

| Step | Asks the model for | Sees |
| --- | --- | --- |
| `classify_issue` | One field, `issue_type` | Title, body, labels |
| `assess_severity` | One field, `severity` | Title, body, the category |
| `identify_area` | One field, `product_area` | Title, body, the category |
| `assign_team` | One field, `assigned_team` | The three answers above and the routing rules |
| `summarize_issue` | One field, `summary`, one line | Title, body, the three answers |
| `draft_response` | One field, the reply, only when severity is not low | The title, the category, the severity, the summary and the team, but not the raw body |
| `format_output` | Nothing. A Python function applies the routing rules and sets the status to ready, or to needs\_person with the reasons | Every answer above, and the routing rules |
| `golden_check` | Nothing. A Python function compares the result with the golden record and lists the differences | The result, and the golden records |
| `review_triage` | Nothing. A person approves or rejects each triage | The result, next to its golden values |

## The building blocks

A workflow in agac is a graph of actions. As we saw in Part 1, each action names the actions it depends on, and agac runs every action whose dependencies are done, in parallel wherever it can. There are five features that decide where we can set step boundaries, and the table below lists each of them with an example from the support workflow.

| Feature | Config | What it does | Example |
| --- | --- | --- | --- |
| The record carries every answer | `action.field` | Each action writes its answer into the record under the action's own name, and the original input stays under `source`. Any later action reads an earlier answer as `action.field`, so steps pass data to each other with no glue code | `assign_team` reads `assess_severity.severity` `{`<br />`   "classify_issue": {"issue_type": "bug"}, `<br />`   "assess_severity": {"severity": "high"}, `<br />`   "identify_area": {"product_area": "reports"} `<br />`}` |
| Each step sees only what it declares | `context_scope` | Controls what the model sees. `observe` lists the fields that go into the prompt, and `drop` takes fields back out, even ones a wildcard such as `source.*` picked up. The prompt stays short, and a step can be kept from seeing an answer that would sway it | `assess_severity` drops the reporter's labels (`source.labels`) `{`<br />`   "source": { `<br />`     "title": "CSV export fails", `<br />`     "body": "Export returns 500 for all users" `<br />`   }, `<br />`   "classify_issue": {"issue_type": "bug"} `<br />`}` |
| A guard decides before the call | `guard` | A condition on the record, checked before the model is called. When it is false, the record skips this step or is filtered out of the run, so no call is paid for a record the step does not apply to | `draft_response` is skipped when the severity is low `{`<br />`   "action": "draft_response", `<br />`   "severity": "low", `<br />`   "disposition": "unprocessed",  "reason": "guard_skip" `<br />`}` |
| Code is a peer of the model | `kind: tool` | Runs a Python function in place of a model call. It sits in the same graph and reads and writes the record the same way, with no API cost. Any decision that follows a fixed rule, such as routing, goes here rather than into a prompt | `format_output` applies the routing rules and sets the status `{`<br />`   "ticket_id": "T-1042", `<br />`   "issue_type": "bug", `<br />`   "severity": "high", `<br />`   "product_area": "reports", `<br />`   "assigned_team": "platform", `<br />`   "status": "ready" `<br />`}` |
| Every answer has a contract | `schema`, `expect` | Checks every answer before it is written to the record. The schema fixes its shape (the fields and their types), and the `expect` rules check its content, such as the allowed values. An answer that fails goes back to the model with the reason, for another try | `assigned_team` must be one of the six teams `{"assigned_team": "platform"}` |

To see how these features work together, the diagram below follows one record through one action, `assess_severity` from the support workflow, which reads the ticket and rates how severe it is. This is a judgement that no rule table can make, so it is exactly the kind of step that belongs with a model. The diagram shows every file that takes part in the step and the point where each one joins.

<figure className="dia">
  <img src="/img/blog/task-decomposition/one-record-through-one-step.png" alt="Fig. 1, one record through one step, assess_severity, for ticket T-356: read the record, context_scope drops the labels, render, model, check against the schema file and the action's rule, write, store" />
</figure>

The diagram reads from top to bottom. The line at the top lists three checks that agac runs before anything else, which are the guard, whether this record was already answered in an earlier run, and whether an earlier step failed this record. Any one of them can end the record's trip with no model call, which is why a narrow step that does not apply to a record costs nothing. After that, each box is one stage, and the text on its right shows the files and values for this record, as described below.

1. **Read the record.** The ticket came in from the input files in `agent_io/staging/`. By the time it reaches this step, the record also carries the answer of the step before it, `classify_issue`, stored under the name of the step that wrote it.
2. **context\_scope.** The workflow file lists the three values that this step may see, which are the ticket title, the body and the category. The reporter's labels are not on that list, and the action also names them under `drop`, which removes a field from whatever observe selects, so they stay out even under a wider observe such as source.\*. They never reach the model, because a model that sees the reporter's tag, here "software", tends to lean on it, and we want the rating to come from the ticket itself. A step can also read seed data, which is fixed reference data that every record can use, kept as files in `seed_data/`. The next step, `assign_team`, reads the routing rules in `routing_rules.json` that way, loaded once at the start of the run, as `seed.routing_rules`.
3. **Render.** The prompt templates are in `prompt_store/`. agac fills each `{{ }}` placeholder in this step's template with its value. The result, shown under the template, is the only prompt the model sees.
4. **Model.** One call to the model, which returns `{"severity": "high"}`. In a tool step, a Python function takes the place of this call, and everything else in the diagram stays the same.
5. **Check.** The answer must match the schema file, `assess_severity.yml`, which fixes its shape, and pass the `accepted_values` rule in the action's `expect:` block. If it fails, agac asks the model again and includes the reason, which is the red loop in the diagram. If the answer is still failing when the tries run out, what happens next is something we choose in advance. By default agac keeps the last answer with its failed checks attached, or we can have it set the record aside so that later steps skip it.
6. **Write.** agac adds the answer to the record as `assess_severity.severity`. Nothing that an earlier step wrote is changed.
7. **Store.** agac saves the record to a SQLite database in `agent_io/store/`, together with its disposition, which is a short status that says what happened to the record at this step, such as success, unprocessed or failed. To read what the step stored, we can run `agac preview -w support_resolution -A assess_severity`.

The line at the bottom of the diagram shows where the answer goes next. The steps that follow, `assign_team` and `summarize_issue`, read `assess_severity.severity` from the same record, and the guard on `draft_response` checks it to decide whether a reply is needed at all.

## The compiled prompt, and what reaches the model

Rendering produces what agac calls the compiled prompt, which is the template with every `{{ }}` replaced by a value from the record or the seed data, in the same way that dbt compiles the Jinja in a model into the SQL that actually runs. For the record above, `assess_severity` compiles to the prompt shown below.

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

This is everything the model knows about the ticket. The reporter's labels are not in it, because the action does not observe them, and its drop list would remove them even if it did, through `drop`.

agac then turns the compiled prompt into a request for the provider, that is, the company whose API runs the model, such as OpenAI, Anthropic or Google. Three inputs go into that request, which are the compiled prompt, the observed fields, and the schema compiled into the provider's own format, as shown in the figure below.

<figure className="dia">
  <img src="/img/blog/task-decomposition/from-compiled-prompt-to-request.png" alt="Fig. 2, how the prompt is sent to the model: the compiled prompt, the observed fields and the compiled schema become one request to the provider" />
</figure>

The three boxes on the left are the inputs, and the box in the middle is the request that agac builds from them, one request for each record. The request has three parts.

- `model` names the model to run.
- `messages` holds the text. With OpenAI, the compiled prompt goes in the `system` message, which carries the instructions. The observed fields go in the `user` message, which carries the input data. A field that the prompt already prints is not sent a second time, so for this step, whose prompt prints all three, the user message is an empty `{}`. Anthropic and Gemini receive the prompt and the fields together in one user message.
- `response_format` sends the compiled schema, which asks the model to reply in JSON of that shape. agac does not turn on the provider's strict mode, so the provider does not enforce the schema. The guarantee is agac's own check of the answer after the call, and the field is listed under `required` in the schema file so that an empty answer fails that check.

The answer on the right then goes to the Check stage of the first diagram, and from there to the record.

With `model_vendor: openai` and the schema file from the first diagram, the request that agac sends for this record is shown below.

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

The same action works with any provider, because agac does this last step for us. Each provider takes the schema in its own way, as the table below shows.

| Provider | How the schema is sent |
| --- | --- |
| OpenAI, Groq | `response_format: json_schema` |
| Anthropic | As a tool definition |
| Gemini | `response_mime_type: application/json`, with the schema in the prompt text |
| Ollama (local) | The `format` parameter |
| Ollama Cloud | In the prompt text |

We write the schema once in YAML, and agac sends it in each provider's own form and checks every reply against it in the same way, so the next step reads the same named fields whichever model answered. That is why a step can move between providers, or to a local model, by changing only the model lines, as we did in Part 1 when most of the workflow moved to a local model through Ollama.

agac also stores every compiled prompt, the fields sent beside it and the raw answer in the `prompt_trace` table. It writes one row for each record and each attempt. By default it keeps the traces of the last ten days on which a run wrote any. So we can always check exactly what the model saw by running the command below.

```bash
agac traces -w support_resolution -A assess_severity
```

## Model output as a data transformation

Most LLM tools treat a model call as a conversation, where text goes in, text comes out, and our code deals with whatever comes back. agac treats it as a step in a data pipeline instead. Each action takes records in, transforms them and writes records out, and the model is only one way of doing the transformation, with a Python function being another. Because of that, the techniques that data engineers have long used to keep pipelines correct apply to model output too, and this is the idea that I built agac around.

The most important of these techniques is the boundary between the model and the rest of the pipeline. As data engineers, we do not trust a file that arrives from an outside system. It is checked against a schema and tested before anything downstream reads it, and the invalid rows are set aside instead of being passed on. agac applies the same rule to every model answer whose step has an `expect:` block, so the answer must match the action's schema and pass its `expect:` rules before agac writes it to the record. An answer that never passes is, by default, kept with its failed checks attached, so that a later guard can filter it, and with `on_exhausted: fail` it is stored with an exhausted status, and the actions after it do not process that record.

The table below shows how each data-engineering technique appears in agac. There is no need to know these terms already, because the second column says what each one means.

| Data-engineering technique | What it means | In agac |
| --- | --- | --- |
| Staging area | Raw input lands in one place before any processing | Input files go in `agent_io/staging/` |
| Transformation step | One step that turns its input into a new output | An action, which is a model call or a Python function with the same contract |
| Dependency graph | Each step names the steps it reads from, so the order follows from the data | `dependencies`, and fields read as `action.field` |
| Column selection | A step reads only the columns it needs | `context_scope` with `observe` and `drop` |
| Filter | Rows that do not apply are removed before the work | A `guard` with `on_false: filter` |
| Reference tables | Small, fixed lookup data that every row can use | Seed data in `seed_data/` |
| Schema contract and data tests | Every output must have the declared shape and pass declared checks | `schema` and `expect:` rules |
| Per-row and whole-file steps | Most steps work row by row, but some need all rows at once to group, count or remove duplicates | `granularity: Record` and `granularity: File` |
| Quarantine | Invalid rows are set aside with the reason, not deleted and not passed on | A failed or exhausted status, listed by `agac dispositions --quarantined` |
| Lineage | You can trace every output back to the input that produced it | Each record carries `source_guid` and `target_id`. A record after the first action also carries `parent_target_id` |
| Incremental runs | A rerun processes only what is new or changed, and keeps what is done | Records already answered keep their answers, and a crashed run resumes where it stopped |
| Targeted rebuild | Rebuild one step and everything after it, and nothing else | ` agac run  ``-w` `support_resolution --rerun assign_team` |
| Full refresh | Throw away all results and start again | ` agac run  ``-w` `support_resolution --fresh` |
| Batch processing | Send many rows at once at a lower price, when you can wait | `run_mode: batch` uses the provider's batch API where the provider has one. For Ollama, agac runs the batch itself |
| Audit log | Every change to a row is recorded | The record's state history, and the `prompt_trace` table |

Each record carries this information with it as it moves through the workflow. After `classify_issue` and `assess_severity` have run, the stored record for our example ticket looks like the one below, shortened to the fields that matter here.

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

The input stays under `source`, and each action adds its answer under its own name, so nothing that an earlier step wrote is overwritten. The `source_guid` is computed from the input itself, so the same ticket gets the same id in every run, and that is what lets agac know which records are already done.

Of all these techniques, three matter most for cost, and I describe each of them below.

**Incremental runs.** Completed work is not billed again, because if a run stops at record 3,000 of 5,000, the next run starts at record 3,001. Editing a prompt does not rerun anything by itself. The records already answered keep their answers, new records use the new prompt, and agac tells us which actions hold answers from more than one version. When we want every record answered again under the new prompt, we say so with `--rerun`, for that action and the actions after it only.

**Quarantine.** A record that fails at one step is set aside with its reason while the other records continue, so one failure does not hold up the rest of the run. Afterwards, `agac dispositions` shows how many records each action processed, skipped and failed, and `agac retry` sends only the failed ones again.

**Lineage and the audit log.** For any answer, we can find the input record it came from, the compiled prompt that produced it, the raw reply and every retry. `agac preview` shows what each action wrote, and `agac traces` shows what each model saw. When an answer is wrong, we can look it up instead of trying to reproduce it.

## Changing the model

Because each step asks for one narrow thing, the model becomes a setting we can change rather than a decision that shapes the whole workflow. The support workflow chooses its model in one place, the `defaults:` block of the workflow file, and marks each line that names the model with a `# use_model` comment, as shown below.

```
defaults:
  json_mode: true                    # every step returns JSON
  model_vendor: ollama_local                                                    # use_model
  model_name: gemma4:e2b                                                        # use_model
  vendor_params: {think: false, options: {num_ctx: 8192, num_predict: 1024}}    # use_model
  # api_key: OPENAI_API_KEY                                                     # use_model
```

`bash use_model.sh openai` moves the marked lines to `gpt-6-luna` on OpenAI, and `bash use_model.sh local` moves them back to Gemma 4 E2B on Ollama. Any action can also set its own `model_vendor` and `model_name`, so a step that needs more can get a more capable model while the rest stay on a lower-cost one. When the quality of a step is poor, I change the shape of the work before I change the model.

## Run it yourself with the support desk starter

The new agac starter project puts these parts to work on tickets from a public dataset, on your own computer, with no API key. It is not the workflow we followed above. That one, `support_resolution`, labels a ticket and routes it to a team. The starter, `support_desk`, answers the ticket from a help article. Both are built on the same rule. The model reads and writes, and Python functions decide. The model writes the facts of a ticket and copies the answer from a help article. Tool steps check each fact against its source, and a tool sets the status to `ready_to_send`, or `needs_person` with the reasons. The last step is a person, who approves or rejects each reply.

```bash
agac init my_desk --template sandbox
cd my_desk
agac sandbox check -w support_desk     # offline: a mock answers each model call
bash use_model.sh local                # pulls Gemma 4 E2B on Ollama, once
agac run -w support_desk --wait
```

It has 14 tickets. 12 come from a public dataset (Apache-2.0), and 2 spam tickets are invented. Each ticket has a golden record with its category, its team and the help article that answers it. The category comes from the dataset, a rule gives the team, and a person chose the article. A tool step, `golden_check`, compares each result with its golden record. No prompt sees the golden records, so they cannot leak into an answer. The person at the end sees the status, the reasons, the reply and the golden check side by side.

| Run | Model | Result |
| --- | --- | --- |
| `agac sandbox check` | Mock, offline | All 58 expectations hold |
| `agac run` | Gemma 4 E2B (`gemma4:e2b`) on Ollama | 10 of 12 match their golden record |

Both misses put a ticket in the wrong category but still sent it to the right team, since one cancellation ticket was filed as billing and one API ticket as technical. A local model will get some answers wrong, which is why the workflow never lets it decide on its own. The tool checks around it catch the failures that would reach a customer, such as a one-word reply, a time that no help article gives, or a quote that does not appear in the ticket. Because the starter is built this way, you can point it at your own tickets and see where your own steps need a narrower question.

[Part 3](/blog/task-decomposition/six-patterns) puts all of this to work, with the six patterns I use for setting step boundaries, each shown with its config from the support workflow.
