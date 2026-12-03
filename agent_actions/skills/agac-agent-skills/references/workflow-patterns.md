# Workflow Design Patterns

These are the building blocks of high-quality workflows. Compose them in phases — each phase narrows, enriches, or validates the record set before the next. The last five sections are rules for any workflow: separate generation from judgment, check structure defects, put a rule on every writer of a field, keep review decisions as data, and calibrate a dedup threshold.

## Diversity Extraction

Run the same extraction action N times with different iteration parameters so each pass surfaces what others missed. Merge into a single canonical set.

```mermaid
flowchart LR
    S[source] --> E1[extract v1]
    S --> E2[extract v2]
    S --> E3[extract v3]
    E1 & E2 & E3 --> C[canonicalize\nversion merge]
    C --> N[next phase]
```

```yaml
- name: extract_raw
  versions: { param: iteration, range: [1, 2, 3]}
  schema: { items: array }
  context_scope:
    observe: [source.*]

- name: canonicalize
  dependencies: [extract_raw]     # a version merge depends on the base name
  version_consumption: { source: extract_raw, pattern: merge }
  intent: "Deduplicate and canonicalize across extraction versions"
  context_scope:
    observe: [extract_raw.*]
```

## 1→N Expand

When an LLM returns a list, flatten it into individual records. Each item becomes its own record carrying the full upstream bus.

```mermaid
flowchart LR
    S[source] --> L[extract_items\nreturns list]
    L --> F[flatten\nFile tool]
    F --> R1[record 1]
    F --> R2[record 2]
    F --> RN[record N]
```

```yaml
- name: extract_items      # LLM returns: { items: [...] }
  schema: { items: array }
  context_scope:
    observe: [source.*]

- name: flatten_items
  kind: tool
  impl: flatten_items
  granularity: File         # receives all records; returns one record per item
  dependencies: [extract_items]
  context_scope:
    observe: [extract_items.items]
```

## Semantic Dedup

After expansion, remove near-duplicates before expensive downstream generation. Tag each record with a concept label, then keep the best per concept using a file-mode tool.

```mermaid
flowchart LR
    subgraph in[N records]
        A[record] & B[record] & C[record]
    end
    in --> TC[tag_concept\nLLM]
    TC --> DC[dedup_by_concept\nFile tool]
    subgraph out[M records M≤N]
        X[best per concept]
        Y[best per concept]
    end
    DC --> out
```

```yaml
- name: tag_concept         # LLM: assigns a coarse concept_label
  schema: { concept_label: string }
  context_scope:
    observe: [source.*]

- name: dedup_by_concept    # File tool: FileUDFResult, keeps best-scoring per concept
  kind: tool
  granularity: File
  dependencies: [tag_concept]
  context_scope:
    observe: [tag_concept.concept_label]
```

The `dedup_by_concept` tool must return `FileUDFResult` (not `list[dict]`) so its output namespace carries the fields downstream actions need to observe.

## Quality Voting

Run N independent voters. Aggregate by majority. Guard the next phase on the aggregate verdict.

```mermaid
flowchart LR
    R[record] --> V1[vote v1]
    R --> V2[vote v2]
    R --> V3[vote v3]
    V1 & V2 & V3 --> A[aggregate\ntool merge]
    A --> G{decision\n== keep?}
    G -->|pass| N[next phase]
    G -->|filter| X([dropped])
```

```yaml
- name: vote
  versions: { param: voter_id, range: [1, 2, 3]}
  schema: { vote: string, reasoning: string }
  context_scope:
    observe: [source.*]

- name: aggregate_votes
  kind: tool
  dependencies: [vote]
  version_consumption: { source: vote, pattern: merge }
  schema: { decision: string, vote_summary: string }
  context_scope:
    observe: [vote.*]

- name: next_phase
  dependencies: [aggregate_votes]
  guard: { condition: 'aggregate_votes.decision == "keep"', on_false: "filter" }
  context_scope:
    observe:
      - aggregate_votes.decision
```

## Parallel Generate → Consolidate

Generate N independent outputs, then consolidate — pick the best or synthesise across them. Reduces the risk of a single-model pass hallucinating.

```mermaid
flowchart LR
    R[record] --> G1[generate v1]
    R --> G2[generate v2]
    G1 & G2 --> C[consolidate\nversion merge]
    C --> N[next action]
```

```yaml
- name: generate_output
  versions: { param: variant_id, range: [1, 2]}
  context_scope:
    observe: [source.*]

- name: consolidate_outputs
  dependencies: [generate_output]
  version_consumption: { source: generate_output, pattern: merge }
  intent: "Select and ground the best result across independent generations"
  context_scope:
    observe: [generate_output.*]
```

## Distil Before Generating

Extract a tight context window before any generation action observes it. Never pass the full source page to a downstream action — always observe the distilled version.

```mermaid
flowchart LR
    RAW["source.raw_content\n(full page)"]:::danger --> EC[extract_context\ntool]
    REF[upstream_result.source_ref] --> EC
    EC --> CP["context_passage\n(distilled)"]:::good
    CP --> GO[generate_output]
    classDef danger fill:#c44,color:#fff
    classDef good fill:#4a4,color:#fff
```

```yaml
- name: upstream_result
  schema: { source_ref: string, output_text: string }
  context_scope:
    observe: [source.*]

- name: extract_context     # tool: extracts the relevant passage from the source
  kind: tool
  dependencies: [upstream_result]
  schema: { context_passage: string }
  context_scope:
    observe:
      - upstream_result.source_ref
      - source.raw_content

- name: generate_output
  dependencies: [extract_context]
  context_scope:
    observe:
      - extract_context.context_passage   # distilled passage, not source.raw_content
      - upstream_result.output_text
```

## Verify → Rewrite-if-Failed

Run N verifiers in parallel. Aggregate their verdicts. The rewrite action only fires when failures are confirmed — clean records skip it entirely with `on_false: skip`.

```mermaid
flowchart LR
    O[output] --> V1[verify v1]
    O --> V2[verify v2]
    O --> V3[verify v3]
    V1 & V2 & V3 --> AV[aggregate\nverification]
    AV --> G{has_failures?}
    G -->|true| RW[rewrite\non_false:skip]
    G -->|"false → skip"| NEXT[next action]
    RW --> NEXT
```

```yaml
- name: original_output
  schema: { output: string }
  context_scope:
    observe: [source.*]

- name: verify
  dependencies: [original_output]
  versions: { param: verifier_id, range: [1, 2, 3]}
  schema: { passed: boolean, failure_reasons: string }
  context_scope:
    observe: [original_output.output]

- name: aggregate_verification
  kind: tool
  dependencies: [verify]
  version_consumption: { source: verify, pattern: merge }
  schema: { has_failures: boolean, combined_issues: string }
  context_scope:
    observe: [verify.*]

- name: rewrite
  dependencies: [aggregate_verification]
  guard: { condition: 'aggregate_verification.has_failures == true', on_false: "skip" }
  context_scope:
    observe:
      - aggregate_verification.combined_issues
      - original_output.*
```

## HITL as Conditional Gate

Route only uncertain records to human review — clear passes skip it. Use `on_false: skip` (not filter) before the HITL action, then a normalize tool merges auto-pass and human-approve into a single boolean.

```mermaid
flowchart LR
    QS[quality_screen] --> G{needs_review?}
    G -->|"true"| HR[human_review\nHITL]
    G -->|"false → skip"| MD
    HR --> MD[merge_decisions\ntool]
    MD --> G2{approved?}
    G2 -->|true| N[next action]
    G2 -->|filter| X([dropped])
```

```yaml
- name: quality_screen
  schema: { passed: boolean, needs_review: boolean, reason: string }
  context_scope:
    observe: [source.*]

- name: human_review
  kind: hitl
  granularity: file
  dependencies: [quality_screen]
  guard: { condition: 'quality_screen.needs_review == true', on_false: "skip" }
  hitl: { instructions: "Approve or reject each flagged record" }
  context_scope:
    observe: [quality_screen.needs_review, quality_screen.reason]

- name: merge_decisions      # tool: merges auto-pass + human-approve → approved: boolean
  kind: tool
  dependencies: [human_review, quality_screen]
  schema: { approved: boolean }
  context_scope:
    observe: [human_review.*, quality_screen.passed]

- name: next_action
  dependencies: [merge_decisions]
  guard: { condition: 'merge_decisions.approved == true', on_false: "filter" }
  context_scope:
    observe: [merge_decisions.approved]
```

## Separate Generation, Judgment and Formatting

Give each LLM action one of two jobs. A generation action creates content: its schema holds the content fields. A judgment action only evaluates: its schema holds the verdict and the reasons, and the content goes through `passthrough`. Formatting (joining, ordering, renaming) is a tool, with no model.

Test each LLM action with one question: does it create content, or evaluate content? An action that does both writes content that drifts from what it judged, and a verdict that judges its own rewrite.

## Structure Defects Need Checks, Not Instructions

A defect in the structure of the output does not go away with prompt text. Examples: one title in a list of generated titles is much longer than the others, the recommended product is always listed first, or every reply ends with the same sign-off. Telling the model "vary the length" does not fix it.

Check the defect and let the check decide:

- **In one record:** an `expect:` rule with `repair`, for example `word_count_ratio` for a list whose items differ too much in length, or `expression` for a position rule. Under `repair: auto` (the default), a failed record is generated again with the failure in the prompt. `repair: retry` sends the same prompt again.
- **Across records:** a shipped check tool, `agac.check_distinct`, `agac.check_distribution` or `agac.check_length_spread`. These tools find what no single record shows, for example most records getting the same category (docs: `reference/tools#check-tools`).

## One Rule for Every Writer of a Field

A rule on a field must be on every action that writes that field. A rule on the first writer of `summary` but not on a later fix step lets the fix step overwrite clean output with bad output, and no check sees it.

Before you add an `expect:` rule, find every action whose schema outputs that field and add the rule to each. A named suite (`expect: {suite: <name>}`) keeps one copy of the rules for all of them.

## Review Decisions as Data

When people review records and remove some, keep their decisions in a file, not in code: a JSON list of the record keys to drop and the reason for each. A FILE tool reads the list (pass its path with `args:`) and removes those records. People who do not write code can edit the list, each removal is visible in the file history, and a run with the same list gives the same result.

## Calibrate a Dedup Threshold

A similarity threshold for deduplication with embeddings depends on the embedding model and the data. Do not copy a number. Start high (0.95 cosine similarity), look at the groups it makes, and lower it while the groups still hold the same item in different words. In one pipeline, 0.8 grouped items that only shared a topic.

