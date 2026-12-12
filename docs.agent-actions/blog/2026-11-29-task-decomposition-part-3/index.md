---
title: "Task Decomposition, Six Patterns for Setting Step Boundaries Using agent-actions (Part 3)"
slug: task-decomposition/six-patterns
date: 2026-11-29T09:02:00Z
authors: [muizz]
tags:
  - task-decomposition
  - patterns
description: "Six patterns for setting step boundaries in an LLM workflow, each with its agac config from the support workflow."
series: task-decomposition
series_part: 3
draft: true
---

[agac (Agent-Actions)](https://github.com/Muizzkolapo/agent-actions) is an open-source framework for running LLM workflows over data. You declare the steps once in YAML, and agac runs them on every record, the same way each time, with checks, retries and lineage built in. A record is one item of input, such as one support ticket, one contract or one documentation page. Each step is an action, which is either a model call with its own prompt, schema and model, or a Python function that makes no model call at all. The order of the actions is fixed before the run, and agac checks the whole workflow before it makes a single paid call. Its design comes from data engineering. agac treats each model call as one transformation in a data pipeline, with a schema, tests, lineage and reruns that skip the work that has already finished.

{/* truncate */}

Part 1 explained why to decompose a job into narrow steps, and Part 2 showed how agac takes one record through one step. This post is the practical part, with six patterns I use to set step boundaries, each with its config.

Every example comes from the support workflow. It takes one support ticket and decides its category, severity, product area and team, then writes a summary and a reply, one narrow step at a time.

## Pattern 1. One job per step

The support workflow does not ask the reply step to decide what the ticket is. `classify_issue` names the type of issue, `assess_severity` rates how severe it is, and `draft_response` writes the reply from those answers. A reply step that must also classify and rate the ticket does all three less reliably, and when the reply is wrong you cannot see which part failed.

Here is the workflow file, `agent_workflow/support_resolution/agent_config/support_resolution.yml`, as it ships with agac, up to its seventh step. Each model step has a one-field schema file in schema/support\_resolution/ and a gate. After format\_output, the file that ships adds golden\_check, which compares each result with a golden record, and review\_triage, where a person approves each triage.

```yaml
name: support_resolution
description: "Triage a ticket, one field per step; the rules pick the team, a person approves"
version: "2.0.0"

defaults:
  json_mode: true                    # every step returns JSON
  granularity: Record
  run_mode: online
  model_vendor: ollama_local                                                    # use_model
  model_name: gemma4:e2b                                                        # use_model
  vendor_params: {think: false, options: {num_ctx: 8192, num_predict: 1024}}    # use_model
  # api_key: OPENAI_API_KEY                                                     # use_model
  retry:
    enabled: true
    max_attempts: 2
  expect:                            # one gate for every step
    repair: auto                     # a broken rule goes back with the reason
    structural: auto                 # so does JSON that does not match the schema
    max_iterations: 3
    on_exhausted: return_last
  data_source:
    type: local
    folder: ./staging
    file_type: [json]
  context_scope:
    seed:
      routing_rules: $file:routing_rules.json

actions:
  # 1. One label: the category
  - name: classify_issue
    intent: "Classify the ticket"
    schema: classify_issue
    prompt: $support_resolution.Classify_Issue
    expect:
      expectations:
        - id: known_category
          type: accepted_values
          field: issue_type
          params: { values: [bug, feature_request, question, account_issue, performance] }
          hint: "issue_type is exactly one of the five categories."
    context_scope:
      observe: [source.title, source.body, source.labels]

  # 2. One label: the severity
  - name: assess_severity
    dependencies: [classify_issue]
    intent: "Rate the severity"
    schema: assess_severity
    prompt: $support_resolution.Assess_Severity
    expect:
      expectations:
        - id: known_severity
          type: accepted_values
          field: severity
          params: { values: [critical, high, medium, low] }
    context_scope:
      observe: [source.title, source.body, classify_issue.issue_type]
      drop: [source.labels]          # do not anchor on the reporter's own labels

  # 3. One label: the product area
  - name: identify_area
    dependencies: [classify_issue]
    intent: "Identify the product area"
    schema: identify_area
    prompt: $support_resolution.Identify_Area
    expect:
      expectations:
        - id: known_area
          type: accepted_values
          field: product_area
          params: { values: [authentication, api, billing, reports, integrations, ui, infrastructure, documentation] }
    context_scope:
      observe: [source.title, source.body, classify_issue.issue_type]

  # 4. One label: the team, from the routing rules in seed data
  - name: assign_team
    dependencies: [assess_severity, identify_area]
    intent: "Route to the right team"
    schema: assign_team
    prompt: $support_resolution.Assign_Team
    expect:
      expectations:
        - id: known_team
          type: accepted_values
          field: assigned_team
          params: { values: [backend, frontend, billing, platform, docs, support] }
    context_scope:
      observe: [classify_issue.issue_type, assess_severity.severity,
                identify_area.product_area]   # the prompt prints seed.routing_rules

  # 5. One line for the triage dashboard
  - name: summarize_issue
    dependencies: [assess_severity, identify_area]
    intent: "One line for the triage dashboard"
    schema: summarize_issue
    prompt: $support_resolution.Summarize_Issue
    expect:
      expectations:
        - id: one_line
          type: word_count_between
          field: summary
          params: { min: 5, max: 25 }
    context_scope:
      observe: [source.title, source.body, classify_issue.issue_type,
                assess_severity.severity, identify_area.product_area]

  # 6. A reply, only when the severity calls for one
  - name: draft_response
    dependencies: [summarize_issue, assign_team]
    intent: "Draft a reply to the customer"
    schema: draft_response
    prompt: $support_resolution.Draft_Response
    guard:
      condition: 'assess_severity.severity != "low"'
      on_false: skip
    expect:
      expectations:
        - id: reply_length
          type: word_count_between
          field: suggested_response
          params: { min: 30, max: 180 }
        - id: no_placeholder
          type: matches_regex
          field: suggested_response
          params: { pattern: '\[.+\]', negate: true }
          hint: "No [placeholders] left in the reply."
    context_scope:
      observe: [source.title, classify_issue.issue_type, assess_severity.severity,
                summarize_issue.summary, assign_team.assigned_team]
      drop: [source.body]            # the reply works from the summary

  # 7. Assemble the result in code, no model call. The tool applies the routing rules
  #    to the model's answers and sets the status: ready, or needs_person with reasons.
  - name: format_output
    dependencies: [draft_response]
    kind: tool
    impl: package_triage_result
    schema: format_output
    intent: "Assemble all fields into the final triage record"
    context_scope:
      observe:
        - source.id
        - source.title
        - classify_issue.*
        - assess_severity.*
        - identify_area.*
        - assign_team.*
        - summarize_issue.*
        - draft_response.*
        - seed.routing_rules

  # 8. golden_check and 9. review_triage (HITL) follow in the file that ships
```

The `defaults:` block applies to every action. `json_mode: true` sends each step's schema with the request and checks the JSON that comes back. The `expect:` block in `defaults` is one gate for every model step. `repair: auto` sends an answer that breaks a rule back to the model with the reason, `structural: auto` does the same for JSON that does not match the schema, and `return_last` keeps the last answer with its failed checks attached. Each action then adds only its own rules. `granularity: Record` runs each action once per record, `run_mode: online` calls the model now (`batch` uses the provider's cheaper, slower batch API), and `data_source` says where the input files are. Each action names its `dependencies` (the actions that must finish first), its schema file, its `prompt` and its `context_scope`.

Each `prompt:` names a section of `prompt_store/support_resolution.md`. The first one asks for one field.

```
{prompt Classify_Issue}
You are a support ticket classifier.

**Ticket Title**: {{ source.title }}

**Ticket Body**: {{ source.body }}

**Labels**: {{ source.labels }}

Classify this ticket into exactly ONE of these categories:
- bug
- feature_request
- question
- account_issue
- performance

Return the category in issue_type, for example {"issue_type": "bug"}.
{end_prompt}
```

Every model step returns one JSON field, and each schema is that small, so the example runs on Gemma 4 E2B, a local model, through Ollama, which receives the schema as its `format`. To move it to a hosted lower-cost model, `bash use_model.sh openai` changes only the model lines in `defaults`. `assess_severity` and `identify_area` both depend only on `classify_issue`, so agac runs them at the same time. `draft_response` is skipped for low-severity tickets, so no call is spent on a reply that is not required, and `format_output` is a Python tool that assembles the final record with no model call, as the next pattern describes.

## Pattern 2. The model reports, code decides

Models are good at reading, but they are much less reliable when asked to apply a rule table the same way every time, because they predict what a correct answer usually looks like instead of doing the lookup.

So the model step reports what it found, and the next step is a tool that applies the rule. The support workflow's `assign_team` step is one example, because the routing rules are rules. The issue type and the product area map to a team, and a critical ticket goes to backend. In production, `identify_area` reports the product area, `assign_team` becomes a Python tool (`kind: tool`) that applies the seed routing rules, and only a ticket that no rule matches goes to a model step. The example that ships takes the first half of this step. `assign_team` is still a model step, but `format_output` applies the same rules to the model's type, severity and area, and when the model's team differs from the rules, it marks the ticket `needs_person` with the reason.

<figure className="dia">
  <img src="/img/blog/task-decomposition/pattern-2-the-model-reports-code-decides.png" alt="Fig. 1, the model reports, code decides: identify_area, a model step, reports the product area; assign_team, a tool step, applies the seed routing rules; only a ticket that no rule matches goes to a model step" />
</figure>

A rule in a tool can be unit-tested, diffed and read by an auditor. When it fails, it can return a sentence that says exactly what is wrong, and that sentence is what the next model step gets as its instruction.

## Pattern 3. A gate on every step

A lower-cost model makes more small mistakes, and a local model makes more still. It answers with a category that is not on your list, leaves the summary empty, writes four hundred words for a one-line fix, or leaves a placeholder such as "\[Customer name\]" in the reply. None of these needs a frontier model to fix. Each one can be caught by a rule that costs nothing to run, and the model can be told exactly what it got wrong.

These are the mistakes caught by `expect:`. An `expect:` block sits on an action and runs after the schema check, against the same answer, and it judges what comes back without changing what is sent to the model. Here is a fuller block for the reply step than the one that ships, with a stricter on\_exhausted and one more rule.

```yaml
- name: draft_response
  dependencies: [summarize_issue, assign_team]
  intent: "Draft a reply to the customer"
  schema: draft_response
  prompt: $support_resolution.Draft_Response
  context_scope:
    observe:
      - source.title
      - classify_issue.issue_type
      - assess_severity.severity
      - summarize_issue.summary
      - assign_team.assigned_team
  expect:
    repair: auto            # a failed rule sends the answer back with the reason
    max_iterations: 3       # the first try and at most two repairs
    on_exhausted: fail      # still failing after 3: store the record as exhausted
    expectations:
      - id: reply_length
        type: word_count_between
        field: suggested_response
        params: { min: 30, max: 180 }
        hint: write a short reply, 30 to 180 words

      - id: no_placeholder
        type: matches_regex
        field: suggested_response
        params: { pattern: '\[.+\]', negate: true }
        hint: no [placeholders] left in the reply

      - id: no_promised_time
        type: matches_regex
        field: suggested_response
        params: { pattern: 'within \d+ days', negate: true }
        severity: warn      # recorded, never blocks
```

Every rule in this block is deterministic, so the same answer always gets the same result, which makes a gate something you can reason about and test rather than another model's opinion.

It is worth being exact about what a gate promises, because a gate catches an answer with the wrong form, not an answer with the wrong judgement. An `accepted_values` rule checks that the team is one of your six teams. It does not guarantee that it is the right team. To check a judgement you need a step built for that, such as a second call that cannot see the first answer (Pattern 4), a judged rule with votes, or a person. The built-in rules cover most of what a lower-cost model gets wrong.

| Rule | Catches |
| --- | --- |
| `not_null`, `no_null_fields` | An empty or missing field |
| `item_count` | The wrong number of items in a list |
| `word_count_between`, `word_count_ratio` | A truncated answer, or one item much longer than the rest |
| `accepted_values` | A category or label that is not on your list |
| `matches_regex`, `match_like_pattern` | A format that is wrong, or text that must not appear |
| `no_forbidden_phrases`, `contains_terms_from` | Hedging words, banned claims, a required term that is missing |
| `expression` | A rule across fields, written like a guard condition, such as `score >= 80 or verdict != "approved"` |

When a rule fails under `repair: auto`, agac sends the model its previous answer, each failed rule with its detail and `hint`, and the rules that already pass and must keep passing. Each repair runs the whole set of rules again, so a fix that breaks another rule does not pass. When no tries remain, `on_exhausted` decides what happens. `return_last` keeps the last answer with its failed result attached so that a later guard can filter it, `fail` stores the record as exhausted so that it never reaches the output, and `raise` stops the run.

This is where a lower-cost model and decomposition work together. Each step asks for one narrow thing, so each step has a short list of rules that fully describe a good answer. A large prompt that does five jobs has no such list. A narrow step with a tight gate gets most answers right on the first try, and the rest on the first repair, because the model is told exactly which rule it broke.

Three more features make the gates practical.

1. **Rules can live in the schema file**. In the support workflow, the reply's schema carries its own length rule, so an action that uses that schema gets it when its `expect:` block lists no rules or suite of its own.

```yaml
# schema/support_resolution/draft_response.yml
name: draft_response
fields:
  - id: suggested_response
    type: string
    required: true
expectations:
- id: reply_has_text
  type: word_count_between
  field: suggested_response
  params: { min: 30, max: 180 }
  hint: Write the whole reply, 30 to 180 words.
```

2. **A rule specific to your project is a Python function.** Register it with `@expectation_check`, return `(passed, detail)`, and use it like a built-in rule. `agac inspect`, the command that checks a workflow before it runs, checks its parameters as it does for the built-in rules.
3. **Start by only recording.** With `repair: none`, the rules run and attach their result to the record, and nothing is sent back to the model. You see what your rules would catch before you let them change any output.

Some rules cannot be written as code, such as "the reply makes no promise that the ticket does not support". For those, `llm_judge` asks a model to check a rule written in plain language, and `votes` runs several judges and takes the majority, with a tie counted as a fail. The example below keeps one such rule, with three votes, in its own file, a named suite, so that any step that writes to the customer can share it. The support workflow does not ship this suite.

```yaml
# an alternative expect: block for draft_response
- name: draft_response
  expect:
    suite: reply_promises    # schema/support_resolution/reply_promises.yml
    repair: auto
    max_iterations: 2
```

```yaml
# schema/support_resolution/reply_promises.yml
name: reply_promises
expectations:
- id: no_unsupported_promise
  type: llm_judge
  field: suggested_response
  params:
    votes: 3
    context: [summarize_issue.summary]   # the judge sees only what is listed here
    rule: >
      A reply makes an unsupported promise when it commits to a refund, a date or a fix
      that the summary does not support. PASS when it makes none. FAIL when it makes one,
      and quote the words.
  hint: Remove the promise. Say what happens next instead.
```

A judged rule makes its own model calls, so the `judge_budget` setting caps how many judge calls one action may make in a run, and identical values are judged once and cached, even when their context differs. Use the deterministic rules first, and keep `llm_judge` for the rules that only a reader can check.

Put together, each model step passes through layers that get more expensive as they go. They are the schema, then the deterministic rules, then a judged rule where one is needed, then a tool step for any rule that needs data outside the answer, such as "the assigned team is on call today", which needs the on-call roster. Most invalid answers stop at the first two layers, which cost nothing.

<figure className="dia">
  <img src="/img/blog/task-decomposition/pattern-3-a-gate-on-every-step.png" alt="Fig. 2, the gate on draft_response: the schema, the rules in code and the judged rule run before the answer is written; a failed layer sends it back with the reason, and on_exhausted decides when the tries run out" />
</figure>

## Pattern 4. A step that must not see

Some steps are only useful if they know less than their neighbours. A model asked to confirm a severity rating will usually agree with it. A model that rates the ticket without seeing the first rating is a real check.

agac builds this from three steps, which are the first rating, a second rating that cannot see the first, and a tool that compares them.

```yaml
- name: recheck_severity
  dependencies: [classify_issue]        # not assess_severity
  intent: "Rate the severity, independently"
  schema: assess_severity
  prompt: $support_resolution.Assess_Severity
  model_vendor: openai                  # a second model family
  model_name: gpt-6-luna
  api_key: OPENAI_API_KEY
  context_scope:
    observe:
      - source.title
      - source.body
      - classify_issue.issue_type

- name: compare_severity
  dependencies: [assess_severity, recheck_severity]
  kind: tool
  impl: compare_ratings
  schema: compare_severity
  intent: "Agree, or send the ticket to a person"
  context_scope:
    observe:
      - assess_severity.severity
      - recheck_severity.severity
```

`recheck_severity` uses the same prompt and schema as `assess_severity`, but it does not depend on it, so the first rating is not on its record and cannot reach its prompt. It also runs on a second model family, so agreement means that two different models agree. `compare_severity` is a Python tool that observes both ratings. When they agree, the record goes on, and when they disagree, it marks the ticket for human review.

<figure className="dia">
  <img src="/img/blog/task-decomposition/pattern-4-a-second-rater.png" alt="Fig. 3, a second rater that cannot see the first: assess_severity and recheck_severity both read classify_issue, and compare_severity, a tool step, sends a disagreement to human review" />
</figure>

## Pattern 5. Design around the model's limits

Every model has limits, and decomposition lets you design around them instead of paying for a larger model to avoid them.

Take a support ticket with a long thread, on a local model with a short context window. One call that reads the whole thread loses its start, and the start is where the customer described the problem. So a tool step builds a shorter view, the first message and the last five. Then `summarize_issue` reads that view, and every later step reads the one-line summary instead of the thread.

That split exists because of the model, not because of the task. Write it down as a property of the model, so that the split can go if the model changes.

## Pattern 6. Retry a whole round

A fix step that rewrites a rejected reply once, with nothing checking the rewrite, lets new defects through. So repeat the whole round instead, up to three times. In a round, we draft the reply, check it with the deterministic rules, check it with the judged rule, and review the results. The reply step of the next round gets the reasons for the last rejection.

Each round after the first is its own action with a guard. It runs only when the review of the round before asks for a retry, and it observes every reason that review gave.

```yaml
- name: draft_response_r2
  dependencies: [review_reply]          # review_reply has read round 1
  intent: "Draft the reply again, without the problems of round 1"
  schema: draft_response
  prompt: $support_resolution.Draft_Response_r2
  expect:
    suite: reply_promises
    repair: auto
    max_iterations: 2
  guard:
    condition: review_reply.retry == true
    on_false: skip
  context_scope:
    observe:
      - source.title
      - classify_issue.issue_type
      - assess_severity.severity
      - summarize_issue.summary
      - assign_team.assigned_team
      - review_reply.*                  # every reason from round 1
```

Everything else is the same as round 1, with the same schema, and the same rule suite on the reply. agac also has a loop entry, with `max_iterations`, `feedback` and `until`, that does the same job without writing out each round.

A tool step, `pick_reply`, then takes the reply from the first round that passed. A ticket whose reply passes in round one skips rounds two and three, so it costs one round only.

<figure className="dia">
  <img src="/img/blog/task-decomposition/pattern-6-retry-a-whole-round.png" alt="Fig. 4, retry a whole round: up to three rounds of draft, checks and review, each later round guarded by review_reply.retry, and pick_reply takes the reply from the first round that passed" />
</figure>

## Coming next, the measurements

This series has made claims that need numbers behind them, namely that a narrow step lets a lower-cost or local model do the work, and that the cost of the job moves from the API bill to engineering. A follow-up post measures them. I run the single large prompt and the decomposed workflow over the same set of real tickets and compare their accuracy, their cost per thousand tickets and their latency, including the extra calls and repeated input that decomposition adds, so that you can see where the method pays off and where one prompt is still the better choice.

---

agac is open source and runs against OpenAI, Anthropic, Gemini, Groq, Cohere, and local models through Ollama.

- Repo at [github.com/Muizzkolapo/agent-actions](https://github.com/Muizzkolapo/agent-actions)
- Docs at [docs.runagac.com](https://docs.runagac.com)

```bash
pip install agent-actions
agac init example support_resolution my_project && cd my_project
agac sandbox check -w support_resolution   # offline: no model, no API key
bash use_model.sh local                    # Gemma 4 E2B on Ollama, no API key
agac run -w support_resolution --wait
```
