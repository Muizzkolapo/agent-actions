---
title: Design Patterns
description: Workflow patterns to build AI systems with Agent Actions
sidebar_position: 2
---

# Design Patterns

Agentic AI systems follow known design patterns. When you know these patterns, you can choose the correct architecture for your use case. You can then build that architecture correctly with Agent Actions.

## Pattern Categories

| Category | Patterns | When to Use |
|----------|----------|-------------|
| **Deterministic** | Sequential, Parallel, Map-Reduce | Predictable workflows with known actions |
| **Dynamic** | Coordinator, Conditional Routing | Adaptive workflows that change with the data |
| **Iterative** | Review & Critique, Refinement Loop | Quality-critical outputs that need validation |
| **Hybrid** | Tool + LLM | Deterministic logic together with AI reasoning |

---

## Sequential Workflow {/* #sequential-pipeline */}

This is the simplest pattern. The actions run in a linear order that you define. The output of each action becomes the input of the next action.

```mermaid
flowchart LR
    A[extract_requirements] --> B[rewrite_for_inclusivity] --> C[generate_interview_questions] --> D[format_posting]

    classDef default rx:8,ry:8
```

```yaml
name: job_posting_optimizer
description: "Optimize job postings for clarity, inclusivity, and hiring effectiveness"

defaults:
  model_vendor: openai
  model_name: gpt-6-luna
  json_mode: true

actions:
  - name: extract_requirements
    intent: "Extract requirements"
    prompt: |
      Analyze this job posting and extract structured requirements.

      Posting: {{ source.raw_posting }}

      Separate must-have qualifications from nice-to-haves.
      Identify the core responsibilities and team context.
    schema:
      role_title: string
      must_have_skills: array
      nice_to_have_skills: array
      responsibilities: array
      team_context: string
      years_experience_mentioned: number
    context_scope:
      observe:
        - source.raw_posting

  - name: rewrite_for_inclusivity
    intent: "Rewrite for inclusivity"
    dependencies: [extract_requirements]
    prompt: |
      Rewrite this job posting to be more inclusive and welcoming.

      Original posting: {{ source.raw_posting }}
      Must-have skills: {{ extract_requirements.must_have_skills | join(', ') }}
      Nice-to-haves: {{ extract_requirements.nice_to_have_skills | join(', ') }}

      Remove gendered language, unnecessary jargon, and inflated requirements.
      Replace "rockstar/ninja/guru" with clear role descriptions.
      If years of experience exceed what the role needs, flag it.
    schema:
      rewritten_posting: string
      changes_made: array
      inclusivity_score: number
    context_scope:
      observe:
        - source.raw_posting
        - extract_requirements.must_have_skills
        - extract_requirements.nice_to_have_skills

  - name: generate_interview_questions
    intent: "Generate interview questions"
    dependencies: [rewrite_for_inclusivity]
    prompt: |
      Generate structured interview questions for this role.

      Role: {{ extract_requirements.role_title }}
      Key skills: {{ extract_requirements.must_have_skills | join(', ') }}
      Responsibilities: {{ extract_requirements.responsibilities | join(', ') }}

      Create 5 behavioral and 3 technical questions.
      Each question should map to a specific requirement.
    schema:
      behavioral_questions: array
      technical_questions: array
      skill_mapping: object
    context_scope:
      observe:
        - rewrite_for_inclusivity.rewritten_posting
        - extract_requirements.role_title
        - extract_requirements.must_have_skills
        - extract_requirements.responsibilities

  - name: format_posting
    dependencies: [generate_interview_questions]
    kind: tool
    impl: format_job_package
    intent: "Package optimized posting with interview kit"
    schema:
      optimized_posting: string
      interview_kit: object
    context_scope:
      observe:
        - rewrite_for_inclusivity.*
        - generate_interview_questions.*
        - extract_requirements.*
```

**Advantages:**
- It is simple to build and debug.
- The execution order is predictable.
- It has no orchestration overhead.

**Limitations:**
- It has no parallelization. Each action waits for the previous action.
- It cannot skip unnecessary actions.

**Use cases:** Document processing, content optimization, data enrichment workflows

---

## Parallel Processing

Two or more actions run at the same time when they share a dependency but do not depend on each other. Agent Actions finds these actions automatically.

```mermaid
flowchart LR
    A[parse_resume] --> B[assess_skills]
    A --> C[assess_experience]
    A --> D[assess_culture_fit]
    B --> E[combine_scores]
    C --> E
    D --> E

    classDef default rx:8,ry:8
```

```yaml
name: applicant_screener
description: "Screen candidates with parallel independent assessment"

defaults:
  json_mode: true
  model_vendor: openai
  model_name: gpt-6-luna
  context_scope:
    seed:
      role_requirements: $file:role_requirements.json
      company_values: $file:company_values.json

actions:
  - name: parse_resume
    intent: "Extract structured information from resume"
    schema:
      candidate_name: string
      skills: array
      experience_years: number
      education: array
      previous_roles: array
      notable_achievements: array
    prompt: $prompts.parse_resume
    context_scope:
      observe:
        - source.resume_text
        - source.cover_letter

  # These three run in parallel — all depend on parse_resume
  - name: assess_skills
    dependencies: [parse_resume]
    intent: "Evaluate technical skill match against role requirements"
    schema:
      skill_match_score: number
      matched_skills: array
      missing_skills: array
      reasoning: string
    prompt: $prompts.assess_skills
    context_scope:
      observe:
        - parse_resume.skills
        - parse_resume.previous_roles
        - seed.role_requirements

  - name: assess_experience
    dependencies: [parse_resume]
    intent: "Evaluate depth and relevance of work experience"
    schema:
      experience_score: number
      relevant_experience_years: number
      leadership_signals: array
      reasoning: string
    prompt: $prompts.assess_experience
    context_scope:
      observe:
        - parse_resume.previous_roles
        - parse_resume.notable_achievements
        - parse_resume.experience_years
        - seed.role_requirements

  - name: assess_culture_fit
    dependencies: [parse_resume]
    intent: "Evaluate alignment with company values and team dynamics"
    schema:
      culture_score: number
      alignment_signals: array
      concerns: array
      reasoning: string
    prompt: $prompts.assess_culture_fit
    context_scope:
      observe:
        - parse_resume.notable_achievements
        - parse_resume.previous_roles
        - source.cover_letter
        - seed.company_values

  # Fan-in: merge results from all parallel branches
  - name: combine_scores
    dependencies: [assess_skills, assess_experience, assess_culture_fit]
    kind: tool
    impl: calculate_composite_score
    intent: "Compute weighted composite score from parallel assessments"
    schema:
      composite_score: number
    context_scope:
      observe:
        - assess_skills.*
        - assess_experience.*
        - assess_culture_fit.*
      passthrough:
        - parse_resume.candidate_name
        - parse_resume.skills
```

:::note[Fan-in Pattern]

When two or more different actions send data into one action, the system uses **fan-in**. Each dependency is an input. Before the action runs, the system merges the outputs of the dependencies for the same source record into one record.

The action runs one time for each merged record. Thus each execution sees the data of every branch for the same source record. The order of `dependencies` changes nothing.

A branch can return several records for each input. The system then pairs each of these records with the record of the other branches for that source. Two branches that each split the same source record cannot be paired. In that case, the action fails with a message that names the two branches.

:::

**Advantages:**
- Concurrent execution decreases latency.
- It collects different perspectives at the same time.

**Limitations:**
- It uses more resources.
- The synthesis logic can be complex when results conflict.

**Use cases:** Multi-aspect evaluation, document analysis, feature extraction

---

## Map-Reduce

This pattern splits a large input into parts, processes each part, and then joins the results again. A small model with a short context can then read a long document.

```mermaid
flowchart TD
    DOC[contract] --> C1[part 1]
    DOC --> C2[part 2]
    DOC --> C3[part 3]
    C1 --> P1[find_clauses]
    C2 --> P2[find_clauses]
    C3 --> P3[find_clauses]
    P1 --> AGG[assemble_contract]
    P2 --> AGG
    P3 --> AGG

    class P1,P2,P3 llm
    class AGG tool
    classDef default rx:8,ry:8
    classDef llm fill:#07565f,stroke:#07565f,color:#ffffff,rx:8,ry:8
    classDef tool fill:#ffbe0b,stroke:#ffbe0b,color:#0f1f1e,rx:8,ry:8
```

```yaml
name: contract_reviewer
description: "Find the clauses of each contract that need a review"

defaults:
  json_mode: true
  model_vendor: openai
  model_name: gpt-6-luna

actions:
  # The map: chunk_config splits source.text into parts. Each part is a record, with
  # source.chunk_index and source.chunk_count. No split tool is needed.
  - name: find_clauses
    intent: "Report each clause kind that this part of the contract states, with a quote"
    chunk_config:
      field: source.text
      chunk_size: 2800
      chunk_overlap: 300
      split_method: chars
    prompt: |
      This is part {{ source.chunk_index | int + 1 }} of {{ source.chunk_count }}.
      Report each clause about renewal, exclusivity or a cap on liability, and copy its words.

      {{ source.text }}
    schema:
      findings: array
    context_scope:
      observe: [source.contract_id, source.text, source.chunk_index, source.chunk_count]

  # The reduce: one call receives every part of the input file.
  - name: assemble_contract
    dependencies: [find_clauses]
    kind: tool
    impl: assemble_contract
    granularity: file
    intent: "Join the parts of each contract into one row"
    schema: contract_review
    context_scope:
      observe: [source.contract_id, find_clauses.findings]
```

The reduce action sets `granularity: file`. Thus one call receives every part of the input file, each with the observed fields as flat keys. A tool action without this setting runs one time for each record. The tool returns a `FileUDFResult` with one output for each contract. The `source_index` of the output lists all the parts of that contract, so the output keeps the identity of the contract. See [`examples/contract_reviewer`](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/contract_reviewer) for the full workflow: a tool checks each quote against its part, a second model call confirms each clause, and the policy in seed data decides which contracts need a lawyer.

**Advantages:**
- It can process inputs of any size.
- Each part fits the context of a small model.

**Limitations:**
- A part boundary can split a clause. An overlap between the parts reduces this.
- The reduce must merge a clause that two parts report.

**Use cases:** Contract review, legal document analysis, research paper summarization

For the record mode and the file mode, see [Granularity](../reference/execution/granularity).

---

## Conditional Routing

This pattern sends each record to one handler, based on its content. A router reads one field and sends the record into the branch of its value. Only that branch runs for the record, so the other handlers make no API call and cost nothing. A join gathers the branches again, so the actions after it read every record.

```mermaid
flowchart TB
    A[classify_order] --> B{by_status}
    B -->|in_stock| C[fulfill_order]
    B -->|out_of_stock| D[create_backorder]
    B -->|cancelled| E[process_refund]
    C --> J[order_outcome]
    D --> J
    E --> J

    classDef default rx:8,ry:8
```

```yaml
name: order_processor
description: "Route orders to appropriate handlers based on status"

defaults:
  json_mode: true
  model_vendor: openai
  model_name: gpt-6-luna

actions:
  - name: classify_order
    intent: "Classify order"
    prompt: |
      Analyze this order and determine its processing path.

      Order details: {{ source.order_details }}
      Customer message: {{ source.customer_message }}
      Inventory status: {{ source.inventory_status }}

      Determine if this order should be fulfilled, backordered, or refunded.
    schema:
      order_status: string
      reasoning: string
      priority: string
    context_scope:
      observe:
        - source.order_details
        - source.customer_message
        - source.inventory_status

  - route: by_status
    on: classify_order.order_status
    cases:
      in_stock: [fulfill_order]
      out_of_stock: [create_backorder]
      cancelled: [process_refund]
    default: filter                  # any other status stops here

  - name: fulfill_order
    intent: "Generate fulfillment instructions for in-stock orders"
    prompt: $prompts.fulfill_order
    schema:
      shipping_method: string
      estimated_delivery: string
      confirmation_message: string
    context_scope:
      observe:
        - classify_order.reasoning
        - source.order_details
        - source.shipping_address

  - name: create_backorder
    intent: "Create backorder with estimated restock timeline"
    prompt: $prompts.create_backorder
    schema:
      backorder_message: string
      estimated_restock: string
      alternatives_suggested: array
    context_scope:
      observe:
        - classify_order.reasoning
        - source.order_details

  - name: process_refund
    intent: "Process refund and generate confirmation"
    prompt: $prompts.process_refund
    schema:
      refund_amount: string
      refund_method: string
      confirmation_message: string
    context_scope:
      observe:
        - classify_order.reasoning

  - join: order_outcome              # later actions read order_outcome.<field>
    of: [fulfill_order, create_backorder, process_refund]
```

The load gives each handler its guard on the router's case and its dependency on the router, so the handlers need neither. The run output counts the orders of each status on the router's line, and no handler reports the others as filtered.

**Advantages:**
- It decreases cost: each record runs one handler only.
- The processing changes with the characteristics of the data, and the branches meet again at the join.

**Limitations:**
- The router reads one string field, and compares it exactly with each case. Constrain the field with an `enum` or an `accepted_values` rule.
- A router needs a `default:`, a branch or `filter`.

**Guards instead of a router.** Use guards with `on_false: filter` on parallel actions only when a record may enter more than one handler, and no action gathers the handlers again. A record that one guard filters is not in an action where the handlers meet, so such handlers cannot be joined. See [Routes and Joins](../reference/configuration/routes.md#guards-or-router) and [Guards](../reference/execution/guards).

**Use cases:** Order processing, content-type routing, priority-based handling

For the full documentation, see [Routes and Joins](../reference/configuration/routes.md).

---

## Review and Critique

A generator creates output. A critic evaluates the output against criteria. This pattern improves the quality of high-stakes outputs.

```mermaid
flowchart LR
    A[draft_copy] --> B[critique_against_guidelines]
    B --> C{approved?}
    C -->|yes| D[finalize]
    C -->|no| E[revise]

    classDef default rx:8,ry:8
```

```yaml
name: marketing_copy_editor
description: "Generate and review marketing copy against brand guidelines"

defaults:
  json_mode: true
  model_vendor: openai
  model_name: gpt-6-luna
  context_scope:
    seed:
      brand_guidelines: $file:brand_guidelines.json

actions:
  - name: draft_copy
    intent: "Draft copy"
    prompt: |
      Write marketing copy for this campaign:

      Product: {{ source.product_name }}
      Target audience: {{ source.target_audience }}
      Campaign goal: {{ source.campaign_goal }}
      Channel: {{ source.channel }}

      Write compelling copy appropriate for the channel.
    schema:
      headline: string
      body_copy: string
      call_to_action: string
      tone: string

  - name: critique_against_guidelines
    intent: "Critique against guidelines"
    dependencies: [draft_copy]
    prompt: |
      Review this marketing copy against our brand guidelines.

      Copy:
      Headline: {{ draft_copy.headline }}
      Body: {{ draft_copy.body_copy }}
      CTA: {{ draft_copy.call_to_action }}

      Brand guidelines:
      {{ seed.brand_guidelines | tojson }}

      Check for:
      - Voice and tone alignment
      - Prohibited words or phrases
      - Claims that need legal review
      - Accessibility of language
      - Channel-appropriate length

      Provide an approval decision with specific feedback.
    schema:
      approved: boolean
      feedback: string
      issues: array
      brand_alignment_score: number
    context_scope:
      observe:
        - draft_copy.*
        - seed.brand_guidelines
        - source.channel

  - name: finalize
    intent: "Finalize"
    dependencies: [critique_against_guidelines]
    guard:
      condition: 'critique_against_guidelines.approved == true'
      on_false: "filter"
    prompt: |
      Polish this approved marketing copy for publication.

      {{ draft_copy.headline }}
      {{ draft_copy.body_copy }}
      {{ draft_copy.call_to_action }}

      Apply minor polish only — the substance has been approved.
    schema:
      final_headline: string
      final_body: string
      final_cta: string
    context_scope:
      observe:
        - draft_copy.headline
        - draft_copy.body_copy
        - draft_copy.call_to_action
        - critique_against_guidelines.approved

  - name: revise
    intent: "Revise"
    dependencies: [critique_against_guidelines]
    guard:
      condition: 'critique_against_guidelines.approved == false'
      on_false: "filter"
    prompt: |
      Revise this marketing copy based on the critique.

      Original headline: {{ draft_copy.headline }}
      Original body: {{ draft_copy.body_copy }}
      Original CTA: {{ draft_copy.call_to_action }}

      Feedback: {{ critique_against_guidelines.feedback }}
      Issues: {{ critique_against_guidelines.issues | join(', ') }}

      Address every issue while maintaining the campaign goal.
    schema:
      revised_headline: string
      revised_body: string
      revised_cta: string
      changes_made: array
    context_scope:
      observe:
        - draft_copy.*
        - critique_against_guidelines.feedback
        - critique_against_guidelines.issues
```

**Advantages:**
- It finds errors before they get to customers.
- It gives an audit trail of the quality checks.

**Limitations:**
- It increases latency and cost.
- The critic may have blind spots similar to the blind spots of the generator.

**Use cases:** Marketing copy, legal drafts, compliance-sensitive content

---

## Iterative Refinement

This pattern improves the output again and again until it meets the quality thresholds. To generate the output again automatically when validation fails, use an `expect:` repair policy.

```yaml
actions:
  - name: generate_translation
    intent: "Generate translation"
    prompt: $prompts.translate
    schema:
      translated_text: string
      confidence: number
      difficult_phrases: array
    expect:
      repair: auto
      max_iterations: 3
```

When the verdict comes from a later action (a tool, a validator LLM or an examiner), use a loop. A loop runs a [branch](../reference/configuration/branches.md) again for each record whose check failed. Each iteration reads the verdict of the iteration before it.

```yaml
  - loop: round
    include: question_round      # branches/question_round.yml: write, then check
    max_iterations: 3
    inputs: { spec: spec }
    feedback: { prior: check }
    until: check.passed == true
    result: check
```

An action after the loop reads `round`. For each record, it holds the `check` of the last iteration that ran. See [Loops](../reference/configuration/loops.md) and the example `examples/question_rounds`.

### Fix only the records that fail {/* #fix-only-failed-records */}

A fix costs a model call. To pay for it only on the records that failed a check, use one of three forms:

| Form | Use it when |
|------|-------------|
| An `expect:` repair (above) | The rules belong to one action, and no other action must run again |
| One fix action with a guard | One more attempt is enough, and the fix needs its own prompt |
| A loop | A record can need more than one round, or more than one action must run again |

**One fix action with a guard.** The writer checks its own output with `repair: none`, so a record that fails keeps its output and a failed verdict. The fix reads that verdict in its guard and in its prompt. No tool is necessary.

```yaml
actions:
  - name: write_question
    schema: { question: string }
    context_scope: { observe: [source.*] }
    expect:
      repair: none
      expectations:
        - id: has_question_mark
          type: matches_regex
          field: question
          params: { pattern: '\?$' }
          hint: "End the question with a question mark."

  - name: fix_question
    dependencies: [write_question]
    schema: { question: string }
    guard: { condition: 'write_question.expect.overall_pass == false', on_false: "skip" }
    context_scope:
      observe: [write_question.question, write_question.expect]
```

The fix prompt reads the reasons from the verdict:

```jinja
Write this question again: {{ write_question.question }}
{% for outcome in write_question.expect.outcomes if not outcome.passed %}
- {{ outcome.id }}: {{ outcome.detail }}
{% endfor %}
```

- Only a record with a failed verdict runs `fix_question`. A record that passed skips it (`on_false: skip`) and continues to the next action.
- Observe the full key, `write_question.expect`. A prompt cannot read a field that `observe` names by a nested path, such as `write_question.expect.outcomes`.
- The next action reads `fix_question.question` when the fix ran, and `write_question.question` when it did not. On a record that skipped the fix, the namespace of `fix_question` is null, and a prompt that reads a field of it fails the record. Observe the field as [optional](../reference/context/context-scope.md#optional-fields), and then test it in the prompt:

```yaml
  - name: publish_question
    dependencies: [fix_question]
    schema: { question: string }
    context_scope:
      observe: [write_question.question, "fix_question.question?"]
```

```jinja
{% if fix_question.question %}{{ fix_question.question }}{% else %}{{ write_question.question }}{% endif %}
```

**A loop.** Iteration 1 runs the branch on every record. Each later iteration runs only the records for which `until` did not hold, as the loop above shows. The writer reads the check of the previous iteration through `feedback:`. When the rules of the writer decide, `until` reads its verdict (`until: write.expect.overall_pass == true`), and the branch needs no check action. See [A loop on an `expect` verdict](../reference/configuration/loops.md#loop-on-verdict).

For refinement in two or more stages, with strategies that run in parallel, use versioned actions:

```yaml
name: translation_pipeline
description: "Multi-strategy translation with quality validation"

defaults:
  json_mode: true
  model_vendor: openai
  model_name: gpt-6-luna
  context_scope:
    seed:
      glossary: $file:domain_glossary.json

actions:
  - name: extract_context
    intent: "Identify domain, tone, and key terms before translation"
    schema:
      source_language: string
      target_language: string
      domain: string
      tone: string
      key_terms: array
      cultural_references: array
    prompt: $prompts.extract_translation_context
    context_scope:
      observe:
        - source.text
        - source.target_language
        - seed.glossary

  # Parallel translation strategies
  - name: translate
    dependencies: [extract_context]
    intent: "Translate using different strategies for comparison"
    versions:
      param: strategy
      range: [1, 3]            # 1 literal, 2 idiomatic, 3 domain-adapted; a merge collects numbered versions
    schema:
      translated_text: string
      strategy_used: string
      difficult_passages: array
      confidence: number
    prompt: $prompts.translate_with_strategy
    context_scope:
      observe:
        - source.text
        - extract_context.*
        - seed.glossary

  - name: select_best_translation
    dependencies: [translate]
    kind: tool
    impl: compare_translations
    intent: "Score and select the best translation from parallel attempts"
    schema:
      best_translation: string
    version_consumption:
      source: translate
      pattern: merge
    context_scope:
      observe:
        - translate.*

  - name: back_translate
    dependencies: [select_best_translation]
    intent: "Translate back to source language for quality validation"
    schema:
      back_translated_text: string
      semantic_drift_detected: boolean
      drift_passages: array
    prompt: $prompts.back_translate
    context_scope:
      observe:
        - select_best_translation.best_translation
        - extract_context.source_language

  - name: validate_quality
    dependencies: [back_translate]
    intent: "Compare back-translation against original to detect meaning loss"
    schema:
      quality_score: number
      meaning_preserved: boolean
      issues: array
      final_translation: string
    prompt: $prompts.validate_translation_quality
    context_scope:
      observe:
        - source.text
        - select_best_translation.best_translation
        - back_translate.*
```

**Advantages:**
- It gets a quality that is difficult to get in one attempt.
- It recovers automatically from validation failures.

**Limitations:**
- Each cycle increases latency and cost.
- It needs clear exit conditions.

**Use cases:** Translation, content localization, quality-critical text generation

For automatic refinement, see [Expectations](../reference/validation/expectations.md).

---

## Coordinator Pattern

A central action analyzes each request and sends it to a specialized handler. For dynamic routing based on the classification results, use guards.

```mermaid
flowchart TB
    A[detect_document_type] --> B{type?}
    B --> C[extract_invoice]
    B --> D[analyze_contract]
    B --> E[respond_to_letter]

    classDef default rx:8,ry:8
```

```yaml
name: document_processor
description: "Route documents to specialized handlers by type"

defaults:
  json_mode: true
  model_vendor: openai
  model_name: gpt-6-luna
  context_scope:
    seed:
      vendor_catalog: $file:vendor_catalog.json
      contract_templates: $file:contract_templates.json

actions:
  - name: detect_document_type
    intent: "Classify incoming document type"
    prompt: |
      Analyze this document and determine its type.

      Document: {{ source.document_text }}

      Categories:
      - invoice: Bills, purchase orders, payment requests
      - contract: Agreements, terms, legal documents
      - letter: Correspondence, inquiries, complaints
    schema:
      document_type: string
      confidence: number
      key_entities: array
      summary: string

  - name: extract_invoice
    dependencies: [detect_document_type]
    guard:
      condition: 'detect_document_type.document_type == "invoice"'
      on_false: "filter"
    intent: "Extract structured data from invoices"
    prompt: $prompts.extract_invoice
    context_scope:
      observe:
        - detect_document_type.*
        - source.document_text
        - seed.vendor_catalog
    schema:
      vendor_name: string
      invoice_number: string
      line_items: array
      total_amount: number
      due_date: string
      payment_terms: string

  - name: analyze_contract
    dependencies: [detect_document_type]
    guard:
      condition: 'detect_document_type.document_type == "contract"'
      on_false: "filter"
    intent: "Analyze contract terms and flag key obligations"
    prompt: $prompts.analyze_contract
    context_scope:
      observe:
        - detect_document_type.*
        - source.document_text
        - seed.contract_templates
    schema:
      parties: array
      key_terms: array
      obligations: array
      risk_flags: array
      expiration_date: string

  - name: respond_to_letter
    dependencies: [detect_document_type]
    guard:
      condition: 'detect_document_type.document_type == "letter"'
      on_false: "filter"
    intent: "Draft appropriate response to correspondence"
    prompt: $prompts.respond_to_letter
    context_scope:
      observe:
        - detect_document_type.*
        - source.document_text
    schema:
      response_draft: string
      response_tone: string
      action_items: array
```

**Advantages:**
- The routing is flexible and based on the content.
- Each document type has a specialized handler.

**Limitations:**
- The coordinator adds latency.
- A routing error sends the data to the wrong handler, and the error continues downstream.

**Use cases:** Document processing, email triage, multi-format data ingestion

For advanced routing, see [Dispatch Tool](../reference/prompts/dispatch).

---

## Tool + LLM Hybrid

This pattern uses deterministic tools together with LLM reasoning. The LLM reads the text and reports facts. The tools check the facts, do the calculations and make the decisions. A tool is always the same for the same input, so a check in a tool does not drift.

```mermaid
flowchart LR
    A["extract_listing_facts<br/><small>LLM</small>"] --> B["check_facts<br/><small>Tool</small>"] --> C["write_listing<br/><small>LLM</small>"] --> D["check_listing<br/><small>Tool</small>"] --> E["format_listing<br/><small>Tool</small>"]

    class B,D,E tool
    class A,C llm
    classDef default rx:8,ry:8
    classDef tool fill:#ffbe0b,stroke:#ffbe0b,color:#0f1f1e,rx:8,ry:8
    classDef llm fill:#07565f,stroke:#07565f,color:#ffffff,rx:8,ry:8
```

```yaml
name: product_listing_enrichment
description: "Turn product text into a checked listing; a person approves each listing"

defaults:
  json_mode: true
  model_vendor: ollama_local
  model_name: gemma4:e2b
  context_scope:
    seed:
      listing_policy: $file:listing_policy.json

actions:
  # LLM: report the facts. The category is a number on the candidate list of the
  # product, so the model cannot misspell it.
  - name: extract_listing_facts
    prompt: $product_listing_enrichment.Extract_Listing_Facts
    schema: listing_facts
    context_scope:
      observe: [source.title, source.description, source.candidate_categories]

  # Tool: keep a fact only when the text states it; map the number to the category.
  - name: check_facts
    dependencies: [extract_listing_facts]
    kind: tool
    impl: check_facts
    schema: facts_check
    context_scope:
      observe:
        - source.title
        - source.description
        - source.candidate_categories
        - extract_listing_facts.brand
        - extract_listing_facts.category_number
        - extract_listing_facts.attributes

  # LLM: write the listing from the kept facts only. It does not see the product text,
  # so it cannot copy a claim of the seller. Expect rules hold the marketplace rules.
  - name: write_listing
    dependencies: [check_facts]
    prompt: $product_listing_enrichment.Write_Listing
    schema: listing
    context_scope:
      observe: [check_facts.brand, check_facts.category, check_facts.attributes]
    expect:
      repair: auto
      expectations:
        - {id: three_bullets, type: item_count, field: bullets, params: {equals: 3}}
        # Whole words only, so that a name such as "Bestway" is not a claim.
        - id: no_claims_in_title
          type: matches_regex
          field: title
          params: &claims
            pattern: '(?i)(?<!\w)(best|authentic|guarantee|free shipping)(?!\w)'
            negate: true
        - {id: no_claims_in_bullets, type: matches_regex, field: bullets, params: *claims}

  # Tool: each number of the listing must be in the product text.
  - name: check_listing
    dependencies: [write_listing]
    kind: tool
    impl: check_listing
    schema: listing_check
    context_scope:
      observe: [source.title, source.description, check_facts.brand, write_listing.title, write_listing.bullets]

  # Tool: the status comes from the checks. No model decides it.
  - name: format_listing
    dependencies: [check_listing]
    kind: tool
    impl: format_listing
    schema: listing_output
    context_scope:
      observe: [source.product_id, extract_listing_facts.*, check_facts.*, write_listing.*, check_listing.*]
```

The full example also has `golden_check` and a HITL step: see [product_listing_enrichment](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/product_listing_enrichment).

**Advantages:**
- Deterministic checks and decisions give the same result each time.
- The LLM does the work that it does best (language). Tools do the data work.

**Limitations:**
- A tool checks only what it can match. A true fact in the wrong field (a product name as the brand) passes a text check.
- Error handling covers two paradigms.

**Use cases:** E-commerce enrichment, API integration, data validation, report generation

To build tools, see [Custom Tools](./custom-tools).

---

## Choosing a Pattern

| If you need... | Use this pattern |
|----------------|------------------|
| A simple, predictable workflow | Sequential |
| Faster processing of independent actions | Parallel |
| Processing of large documents | Map-Reduce |
| Routing based on content | Conditional Routing |
| High-quality, validated outputs | Review and Critique |
| Automatic error recovery | Iterative Refinement |
| Flexible request handling | Coordinator |
| AI together with deterministic logic | Tool + LLM Hybrid |
| Answers from a large reference, or from what other records produced | Retrieval: `context_scope.retrieve` (see [Knowledge Bases and Retrieval](./knowledge.md)) |

Most real workflows use two or more patterns together. For example, a product review analyzer might use these patterns:

- Parallel, for a consensus of many scorers.
- Conditional Routing, to filter by quality.
- Tool + LLM Hybrid, for deterministic aggregation together with AI-generated responses.

---

## Production Example: Vote-Aggregate-Guard Workflow {/* #production-example-vote-aggregate-guard-pipeline */}

This pattern comes from a production system that answers questions from source documents. It shows a quality gate that uses three features together: versioned parallel execution, aggregation in a tool, and guard filtering.

In the diagram, three versions of `vote_quality` run in parallel. A tool aggregates the votes. The guard sends a record to `generate_answer` or drops it:

```mermaid
flowchart LR
    A[extract_qa] -->|"3 parallel"| B[vote_quality]
    B --> C["aggregate_votes (tool)"]
    C --> D{"guard: filter == 'keep'"}
    D -->|pass| E[generate_answer]
    D -->|filter| F[dropped]
```

**Step 1: Parallel voting.** Three independent LLM voters assess the quality:

```yaml
- name: vote_quality
  intent: "Vote quality"
  dependencies: [extract_qa]
  versions:
    param: voter_id
    range: [1, 3]
  prompt: $my_workflow.Vote_Quality
  schema: quality_vote
```

**Step 2: Aggregate votes.** A tool counts the votes and decides the verdict:

```yaml
- name: aggregate_votes
  intent: "Aggregate votes"
  kind: tool
  impl: aggregate_votes
  dependencies: [vote_quality]
  version_consumption:
    source: vote_quality
    pattern: merge
  schema: aggregate_result
```

```python
@udf_tool()
def aggregate_votes(data: dict[str, Any]) -> dict[str, Any]:
    """Majority vote across 3 parallel voters."""
    def verdict(i: int) -> str | None:
        # Version-merged outputs are namespaced by action name and arrive flat:
        # data["vote_quality_1"] is the voter's output dict ({"verdict": ...}).
        return data.get(f"vote_quality_{i}", {}).get("verdict")

    keep_count = sum(1 for i in range(1, 4) if verdict(i) == "keep")
    return {
        "filter": "keep" if keep_count >= 2 else "filter",
        "vote_summary": {"keep": keep_count, "filter": 3 - keep_count},
    }
```

**Step 3: Guard gate.** Only the records that passed the vote continue:

```yaml
- name: generate_answer
  intent: "Generate answer"
  dependencies: [aggregate_votes]
  guard:
    condition: 'aggregate_votes.filter == "keep"'
    on_false: filter
  prompt: $my_workflow.Generate_Answer
```

This pattern scales to any quality gate. Use it for content moderation, fact-checking, or approval workflows with many reviewers. The pattern has three important properties:

- Each voter runs independently. The versions share no context.
- The tool does a deterministic aggregation.
- The guard enforces the decision.

---

## Next Steps

These features make the patterns possible:

- **[Guards](../reference/execution/guards)**: Conditional execution
- **[Granularity](../reference/execution/granularity)**: Record and file modes
- **[Context Scope](../reference/context/context-scope)**: Control of the data flow
- **[Expectations](../reference/validation/expectations.md)**: Automatic refinement on failures
- **[Knowledge Bases and Retrieval](./knowledge.md)**: A local search that gives each record the matching passages of a large reference
