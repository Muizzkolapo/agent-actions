---
title: "Why and how to decompose a job, so that lower-cost and local models can do it"
slug: task-decomposition/why-decompose
date: 2026-11-29T09:00:00Z
authors: [muizz]
tags:
  - task-decomposition
  - local-models
  - design
description: "Why and how to decompose LLM work into narrow steps, so that each step runs on the lowest-cost model that does it well, and where to set step boundaries."
series: task-decomposition
series_part: 1
draft: true
---

**agac** (Agent Actions) is an open-source framework that runs LLM work the way a data pipeline runs transformations: the same steps, over many records, with every result checked and stored. A record is one item of input, such as one support ticket, one contract or one documentation page.

{/* truncate */}

You describe the work once, in a YAML workflow file. Each step is an *action*: a model call with its own prompt, model and answer shape, or a Python function that makes no model call. An action names the actions it reads from, so the workflow is a graph, and agac plans the order before the run. Two actions from the support example in this post:

```yaml
- name: classify_issue
  intent: "Classify the issue"
  prompt: $support_resolution.Classify_Issue  # the instructions
  schema: { issue_type: string }              # the answer's shape
  context_scope:
    observe: [source.title, source.body]      # all it may see

- name: assess_severity
  intent: "Rate the severity"
  dependencies: [classify_issue]              # runs after it
  prompt: $support_resolution.Assess_Severity
  schema: { severity: string }
  context_scope:
    observe: [source.title, source.body,
              classify_issue.issue_type]
    drop: [source.labels]                     # never sent
```

The model call is the small part. agac does the work around it, for every action and every record:

- **Before the run**, it checks every key, every prompt reference and every dependency, so a typo stops the run before a single paid call.
- **Before each call**, it builds the prompt from only the fields the action observes, and skips the records that a guard rules out.
- **After each call**, it checks the answer against its schema and the action's rules, and sends an answer that breaks a rule back to the model with the reason.
- **After each record**, it stores the answer on the record with a status, and keeps every prompt the model saw. A rerun skips the work already done, and `agac retry` sends only the failed records again.

Each action can use its own model: OpenAI, Anthropic, Gemini, Groq, Cohere, or a model on your own machine through Ollama. What agac is not: an agent framework in which the model decides the next step ([LLM workflow or agentic workflow?](#workflow-or-agent) below places it exactly). In agac you decide the steps, and the model answers one narrow question at each of them.

This post shows the kind of work agac is built for, with one example.

Take one support ticket, an illustrative one: "CSV export fails. Export returns 500 for all users." Someone has to decide what kind of issue it is, how severe it is, which part of the product it touches and which team gets it, then write a summary and a reply. The usual way to give that job to a model is one prompt:

```text
You are a support assistant. Read the ticket below.

1. Classify it as bug, feature_request, question, account_issue or performance.
2. Rate its severity as critical, high, medium or low.
3. Identify the product area.
4. Choose the team, using these routing rules: { ...30 lines of rules... }
5. Write a one-line summary for the dashboard.
6. Draft a reply to the customer.

Return JSON with the keys issue_type, severity, product_area, assigned_team,
summary and suggested_response.

Ticket: {{ title }} {{ body }} {{ labels }}
```

That is six jobs in one answer. It needs a frontier model, capable enough to do all six at once and return one valid six-key JSON object. When the ticket goes to the wrong team, you cannot tell whether the classification, the severity or the routing was wrong. And the reply is drafted for every ticket, including the ones no agent will answer.

Here is the same job decomposed into steps, where each step asks for one thing and returns it as one JSON field:

| Step              | Asks the model for                                  | Sees                                                                              |
|-------------------|-----------------------------------------------------|-----------------------------------------------------------------------------------|
| `classify_issue`  | One field: `issue_type`                             | Title, body, labels                                                               |
| `assess_severity` | One field: `severity`                               | Title, body, the category                                                         |
| `identify_area`   | One field: `product_area`                           | Title, body, the category                                                         |
| `assign_team`     | One field: `assigned_team`                          | The three answers above and the routing rules                                     |
| `summarize_issue` | One field: `summary`, one line                      | Title, body, the three answers                                                    |
| `draft_response`  | One field: the reply, only when severity is not low | The title, the category, the severity, the summary and the team; not the raw body |
| `format_output`   | Nothing. It is a Python function                    | Every answer above                                                                |

Each of these is a narrow task that a lower-cost model, hosted or local, does well. A wrong team now points at one step with one short prompt. This is task decomposition. In agac, each row of that table is one action in the workflow file.

Because each step names the steps it reads, the decomposed job is also a graph, and agac runs the steps that do not depend on each other at the same time. `assess_severity` and `identify_area` both read only the category, so they run together; so do `assign_team` and `summarize_issue`. A run of the example prints the plan:

```text
Step 1/5 classify_issue
Step 2/5 2 actions: identify_area, assess_severity
Step 3/5 2 actions: assign_team, summarize_issue
Step 4/5 draft_response
Step 5/5 format_output
✓ 7 completed
```

Decomposition is also what makes lower-cost and local models usable. A model that runs on your own machine through Ollama often cannot follow a six-part prompt and return a valid JSON object with six keys. The same model can answer "which of these five categories is this ticket?" as a JSON object with one field, reliably, at no cost per call. Once every step asks for one or two fields, most of the steps no longer need a frontier model at all, and the few that do can still use one.

That moves the cost of the job. With one large prompt, you pay for model capability: a more capable model on every call, for every record, on every rerun. With decomposition, you invest in engineering instead: someone has to decompose the job into steps, decide what each step may see, write the checks, handle the answers that fail and keep track of what has already run. That engineering used to mean writing and maintaining substantial code around the model calls. agac does that work for you. Each step is a few lines of YAML, the whole workflow is checked before it runs, an answer that breaks one of the step's rules is sent back with the reason, completed records are not billed again unless you choose to rerun them, and every prompt the model saw is stored. What is left for you is the part that only you can do, which is deciding where to set step boundaries.

This post covers how to decompose a job into steps, how to decide where a step boundary belongs, how to move steps to a local model, and when not to work this way.

This is a series of four posts:

1.  **Why and how to decompose a job** (this post): the method, and why it lets lower-cost and local models do the work.
2.  **Inside agac:** how one record reaches the model, what the model receives, and the data-engineering techniques agac applies to every answer.
3.  **Six patterns:** the patterns we use, with their full config.
4.  **How we measured it:** the test method and the results.

The series uses one example throughout: the support workflow above, from agac's examples (`examples/support_resolution`). The shipped example runs the same seven steps in plain-text mode, naming each answer with `output_field`; this series runs them in JSON mode, with a one-field schema for each step. Both versions validate and run.

One claim needs a limit before we start. Decomposition does not make a weak model strong. It makes each request narrow enough that a lower-cost or local model can answer it, and it moves every decision that follows a rule out of the model and into code.

## How to decompose a job {/* #how-to-decompose-a-job */}

Decomposition is a design method before it is a feature. The steps below work for any job that runs over many records, and agac gives each one a line of config.

**1. Find the atomic unit.** Start with the smallest piece of output that can be judged right or wrong on its own. For support, it is one label for one ticket, one routing decision or one reply, not a whole triage in one answer. Each model call produces one unit. If a call produces five units, a mistake in one of them is hidden among the other four, and a retry bills all five again.

**2. List the decisions that make one unit.** Write down, in order, every decision between the raw ticket and a finished triage: what kind of issue it is, how severe it is, which team gets it, what to reply. Each decision is a candidate step. A prompt that makes all of them at once is the large prompt you are trying to replace.

**3. Give each decision to a model or to code.** A decision that needs reading or judgement goes to a model. A decision that follows a rule, such as a count, a date comparison or a lookup in a routing table, goes to code. Code is cheaper, it never drifts, and you can test it.

**4. Decide what each step may see.** A step should see only what its decision needs. That keeps the prompt small, and some checks only work if a step cannot see something, such as a second rater that rates the ticket without seeing the first rating.

**5. Write down what a good answer looks like.** For each model step, state the rules a good answer must pass: the right number of items, a value from an allowed list, a length, a format. A narrow step has a short list of rules that fully describe a good answer, and that list becomes a gate the answer must pass.

**6. Decide what happens when a unit fails.** Ask again with the reason, drop the unit, or stop the run. Decide it per step and in advance, so that a failure is handled the same way every time.

**7. Then choose the model.** Only now, for each model step, pick the lowest-cost model that does that one decision well. Because each step asks for one thing, that model usually costs far less than the one the large prompt needed, and for many steps it can be a local model that costs nothing per call.

Applied to the support workflow, the atomic unit is one triage decision for one ticket. The decisions become steps: classify the issue, rate its severity and find the product area, choose the team, summarize the ticket in one line, draft a reply only when the severity calls for one, and assemble the result in code. The workflow has seven actions, one of them a Python tool that makes no model call. No step in it needs a frontier model.

## Where to set step boundaries {/* #step-boundaries */}

A separate step is justified when it meets one of these conditions. Each condition maps to a feature of agac; Part 2 explains each feature, and Part 3 shows each one in a full workflow.

| Reason to make a separate step                                     | What it looks like in agac                       |
|--------------------------------------------------------------------|--------------------------------------------------|
| It does one job, so its prompt can be short and strict             | A separate action with its own prompt and schema |
| It needs instructions or a role that would confuse the other steps | A separate prompt for the same record            |
| It must see less than its neighbours                               | `context_scope` with only the fields it needs    |
| Code can make its decision                                         | `kind: tool`                                     |
| The model cannot do the combined job within its token limit        | Split the record, so each call does one part     |
| A good answer can be stated as rules                               | An `expect:` block of rules on that step         |

The reasons not to split matter as much. A different input type is usually different data, not a different step: one prompt that reads its rules from a file can serve all the types. A step where several models vote is only worth its cost if the vote can change the outcome. And some steps exist only to fix a problem that an earlier split created, such as two answers that contradict each other because two calls wrote them; when you remove the split, remove that step too.

## Moving steps to a local model {/* #moving-steps-to-a-local-model */}

Each action names its model with two settings, `model_vendor` and `model_name`, and an action can override the workflow default. That is how you move work off a paid API. With `model_vendor: ollama_local`, agac sends the step to a model running on your own machine through Ollama, with no API key and no cost per call. A common shape is a local model as the default and a hosted model only for the step that needs it:

```yaml
defaults:
  json_mode: true
  model_vendor: ollama_local
  model_name: llama3                  # local, no API cost

actions:
  - name: classify_issue              # one field from a fixed list: local is enough
    intent: "Classify the issue"
    schema: { issue_type: string }
    prompt: $support_resolution.Classify_Issue
    context_scope:
      observe: [source.title, source.body]

  - name: draft_response              # a reply a customer will read: use a hosted model
    intent: "Draft a response"
    dependencies: [classify_issue]
    schema: { suggested_response: string }
    prompt: $support_resolution.Draft_Response
    model_vendor: openai
    model_name: gpt-4o-mini
    api_key: OPENAI_API_KEY
    context_scope:
      observe: [source.title, classify_issue.issue_type]
```

Two properties make this work. Each step asks for one answer, so a local model can give it. And each step's schema is small, one field here: for `ollama_local`, agac passes the schema to Ollama through its `format` parameter, so the local model returns JSON that fits.

Every step answers in JSON, and that is what keeps a decomposed workflow manageable. The schema goes to the model with the prompt, and agac checks the reply against it before anything downstream reads it. The answer is stored on the record under the step's name, so the next step does not parse text: it observes one named field, such as `classify_issue.issue_type`. A guard can test that field, and a tool reads it as data, the same way every time. A reply that is not valid JSON, or misses a field, is generated again at its own step: by default with the same prompt, and with `structural: auto` in the step's `expect:` block, together with the schema error. Either way a broken answer is caught at its own step instead of breaking the step after it. Keep each schema small, one step with one or two fields, and add `expect:` rules, such as an `accepted_values` list, for the values themselves. Part 3 shows these checks.

A good way to move a workflow is one step at a time. Change one step to the local model and rerun just that step on a sample, with `agac run --rerun <step> --where <filter>`; a config edit alone reruns nothing. Then compare its answers with the hosted model's answers using `agac preview` (what each step wrote) and `agac traces` (what each model saw). Keep the step local if the answers hold; move it back with two lines if they do not. The other records keep their answers, so each comparison costs only the records it reruns.

## What decomposition costs {/* #what-decomposition-costs */}

Decomposition is not free, and the trade is worth stating plainly. Seven steps mean up to six model calls for each ticket instead of one, and each call carries its own prompt, so the instructions and some of the context are sent more than once. A ticket also takes longer end to end, because a step waits for the steps it reads.

Four things keep that cost down. A guard skips a call that does not apply: `draft_response` makes no call for a low-severity ticket. A tool step, such as `format_output`, makes no call at all. Steps that do not depend on each other run at the same time. And a step can run with `run_mode: batch`, which sends its records through the provider's batch API instead of one call at a time. The trade pays off when the narrow steps can run on a much lower-cost model, or on a local one, than the single large prompt needed.

## LLM workflow or agentic workflow? {/* #workflow-or-agent */}

Two terms are used for systems like this, and the line between them is who decides the steps. Anthropic's [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) defines a *workflow* as a system "where LLMs and tools are orchestrated through predefined code paths", and an *agent* as one where the model directs its own process and tool use. *Agentic workflow*, a term popularised by Andrew Ng's [DeepLearning.AI course](https://www.deeplearning.ai/short-courses/agentic-ai/), names four patterns that make LLM work iterative instead of one-shot: reflection, tool use, planning and multi-agent collaboration ([IBM's overview](https://www.ibm.com/think/topics/agentic-workflows) uses the same terms).

By those definitions, agac is an **LLM workflow** framework: you fix the steps, and the model answers inside them. It covers the workflow patterns Anthropic lists, and the agentic patterns that fit inside a fixed graph:

| Pattern                                   | Named by      | In agac                                                                                           |
|-------------------------------------------|---------------|---------------------------------------------------------------------------------------------------|
| Prompt chaining, with gates between steps | Anthropic     | `dependencies`, with a guard or `expect:` rules as the gate                                       |
| Routing                                   | Anthropic     | A `route:` entry, or a guard on each branch                                                       |
| Parallelization: sectioning               | Anthropic     | Actions that do not depend on each other run in the same step                                     |
| Parallelization: voting                   | Anthropic     | `versions:` to fan out and `version_consumption:` to merge back; an `llm_judge` rule with `votes` |
| Evaluator-optimizer                       | Anthropic     | `expect:` rules with repair, or a `loop:` entry with `feedback:` and `until:`                     |
| Reflection                                | Ng            | The repair loop: a failed answer goes back to the model with the rule it broke                    |
| Tool use                                  | Ng            | `kind: tool` or `kind: mcp`, at a step you place; the model does not decide to call it            |
| Multi-agent collaboration                 | Ng            | A different prompt, role and model for each action, in a fixed graph                              |
| Orchestrator-workers, planning            | Anthropic, Ng | Not supported: the model never adds, removes or chooses a step                                    |

The last row is the design choice, not a gap waiting to be filled. Fixed steps are what make a run checkable before it starts, comparable from one run to the next, and cheap enough for small models. When the steps cannot be known in advance, the next section says what to use instead.

## When not to decompose this way {/* #when-not-to-decompose-this-way */}

agac fixes the steps before the run. If the next step can only be decided at run time, because the job is open-ended search or a conversation, use an agent framework, where the model chooses what to do next. If you know the steps, declare them, and pick the lowest-cost model that does each one.

The skill that goes into decomposing the work correctly does not show up on an API invoice. When the steps are narrow enough for a local model, the cost of a job is mostly the engineering, and agac takes most of that engineering off your hands. A team in Lagos can match a team in San Francisco on design without matching its API budget.

## Try it {/* #try-it */}

The support workflow ships with agac as an example. To run it yourself:

```bash
pip install agent-actions
agac init example support_resolution my_project && cd my_project
agac run -a support_resolution
agac preview -w support_resolution --action assign_team
```

The shipped example uses a Gemini model by default, so set `GEMINI_API_KEY` first. It runs in plain-text mode; for the JSON mode this series uses, set `json_mode: true` and replace each `output_field` with a one-field `schema`, as shown above. Since agac 4.0.0, `agac run --sandbox` runs the same workflow against a scripted model, with no API key.

Part 2 goes inside agac: how one record reaches the model, the exact prompt and request the model receives, and the data-engineering techniques that keep every answer checked and traceable, and skip the work already done.
