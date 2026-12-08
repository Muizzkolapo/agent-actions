# Loop Patterns

To run a group of actions again for each record whose check failed, use a `- loop:` entry (docs: `reference/configuration/loops`). Its first iteration runs every record; each later iteration runs only the records that failed the check. The patterns below are chains of actions with guards: the output of one feeds the next, and guards decide whether the chain continues. Use them when a record must run the group once only, or when the condition is not a check of the group.

## Verify → Rewrite loop

The most common loop. N verifiers run in parallel, a tool aggregates their verdicts, and the rewrite action only fires for records that failed. Clean records skip the rewrite with `on_false: skip` (not filter — the record continues downstream either way).

```mermaid
flowchart LR
    O[output] --> V1[verify v1]
    O --> V2[verify v2]
    O --> V3[verify v3]
    V1 & V2 & V3 --> AV[aggregate\nverification]
    AV --> G{has_failures?}
    G -->|true| RW["rewrite\n(on_false: skip)"]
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
  schema:
    selected_answer: string
    reasoning: string
  context_scope:
    observe: [original_output.output]

- name: aggregate_verification
  kind: tool
  dependencies: [verify]          # a version merge depends on the base name
  version_consumption: { source: verify, pattern: merge }
  schema:
    answer_matches: boolean
    has_failures: boolean
    failure_summary: string
  context_scope:
    observe: [verify.*]

- name: rewrite
  dependencies: [aggregate_verification]
  guard: { condition: 'aggregate_verification.has_failures == true', on_false: "skip" }
  context_scope:
    observe:
      - aggregate_verification.failure_summary
      - aggregate_verification.has_failures
      - original_output.*
```

`rewrite` can observe `original_output` because `original_output` is upstream of it, through `aggregate_verification` and `verify`. An action reads only what is upstream of it through `dependencies`: naming another action in `observe` or in a guard does not wire it in, and pre-flight refuses a name that is not upstream.

The rewrite action observes `failure_summary` so the LLM knows exactly what to fix. After rewriting, a downstream action that needs the final output should observe both the original output and the rewrite, using `{% if %}` to pick whichever is non-null. Observe the rewrite as optional (`"rewrite.corrected_output?"`): on a record that skipped the rewrite its namespace is null, and a prompt that reads a field of it fails the record unless the field is optional.

```
{% if rewrite.corrected_output %}
{{ rewrite.corrected_output }}
{% else %}
{{ original_output.output }}
{% endif %}
```

## Fix round on an expect verdict

When the check is the `expect:` rules of the action itself, no aggregate tool is necessary. The action keeps a failed output with `repair: none`, and the fix reads the verdict in its guard and its prompt. Only the records that failed run the fix.

```yaml
- name: write_answer
  schema: { answer: string }
  context_scope:
    observe: [source.*]
  expect:
    repair: none
    expectations:
      - id: answer_length
        type: word_count_between
        field: answer
        params: { min: 20, max: 120 }
        hint: "Write between 20 and 120 words."

- name: fix_answer
  dependencies: [write_answer]
  schema: { answer: string }
  guard: { condition: 'write_answer.expect.overall_pass == false', on_false: "skip" }
  context_scope:
    observe:
      - write_answer.answer
      - write_answer.expect
```

The fix prompt reads the reasons from `write_answer.expect.outcomes`:

```
{% for outcome in write_answer.expect.outcomes if not outcome.passed %}
- {{ outcome.id }}: {{ outcome.detail }}
{% endfor %}
```

Observe the full key `write_answer.expect`. A prompt cannot read a field that `observe` names by a nested path (`write_answer.expect.outcomes`): pre-flight accepts it, and each record then fails at run time. Downstream, observe the fix as optional (`"fix_answer.answer?"`) and pick it when it is non-null, as in the Verify → Rewrite loop. For more than one fix round, use a `- loop:` entry whose `until:` reads the verdict (`until: write_answer.expect.overall_pass == true`): the branch is the one action, and each iteration runs only the records that failed.

## Aggregate threshold patterns

The aggregate tool decides pass/fail. Three common threshold approaches:

**Majority (2 of 3):** Pass if at least 2 verifiers agree.
```python
votes = [data[f"verify_{i}"]["selected_answer"] for i in [1,2,3]]
majority = Counter(votes).most_common(1)[0]
answer_matches = majority[1] >= 2
```

**Unanimous:** Fail if any verifier disagrees. Use for high-stakes checks.
```python
answer_matches = len(set(votes)) == 1
```

**Any failure:** Fail if any verifier flagged an issue. Use when false negatives are costly.
```python
has_failures = any(data[f"verify_{i}"]["passed"] == False for i in [1,2,3])
```

## Sequential enrichment loop

Each step adds context the next step uses. Unlike the verify loop, these actions don't share a parallel structure — they form a straight chain where each action enriches what the next observes. Because the bus accumulates, later actions can still reach earlier namespaces directly.

```mermaid
flowchart LR
    A[step_a] --> B[step_b\nobserves a]
    B --> C[step_c\nobserves a + b]
    A -.->|bus| C
```

```yaml
- name: step_a
  schema: { output_a: string }
  context_scope:
    observe: [source.*]

- name: step_b
  dependencies: [step_a]
  schema: { output_b: string }
  context_scope:
    observe: [step_a.*]

- name: step_c
  dependencies: [step_b]
  schema: { output_c: string }
  context_scope:
    observe:
      - step_a.output_a   # still accessible — bus is cumulative
      - step_b.output_b
```

Because the bus accumulates, `step_c` can still observe `step_a.output_a` even though `step_b` is the declared dependency. The dependency sets execution order; observe controls what data the LLM receives.

## Contract check loop

A quality contract action scores the output against a rubric. If it fails, the rewrite fires. The contract and the rewrite together form a bounded correction gate — not an unbounded retry.

```mermaid
flowchart LR
    OUT[assembled_output] --> QC[quality_contract\nscores dimensions]
    QC --> G{overall_pass?}
    G -->|false| RW["rewrite_output\n(on_false: skip)"]
    G -->|"true → skip"| NEXT[next action]
    RW --> NEXT
```

```yaml
- name: assembled_output
  schema: { output: string }
  context_scope:
    observe: [source.*]

- name: quality_contract
  dependencies: [assembled_output]
  schema:
    dimension_a_pass: boolean
    dimension_b_pass: boolean
    overall_pass: boolean
    total_score: integer
    failure_notes: string
  context_scope:
    observe: [assembled_output.*]

- name: rewrite_output
  dependencies: [quality_contract]
  guard: { condition: 'quality_contract.overall_pass == false', on_false: "skip" }
  context_scope:
    observe:
      - quality_contract.failure_notes
      - quality_contract.overall_pass
      - assembled_output.*
```

The contract action explicitly scores multiple dimensions (each as a boolean + score), making the failure reason structured and actionable for the rewrite.
