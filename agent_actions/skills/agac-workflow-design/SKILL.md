---
name: agac-workflow-design
description: Design an agent-actions workflow before you write its YAML, or review the design of one that exists. Split a task into actions, choose the kind of each step, the context it sees, the control flow, the quality checks and the run mode, then test the design offline and compare a change with statistics. Triggers on design a workflow, plan a pipeline, workflow architecture, how to split a task, which action kind, tool or LLM, route or guard, versions or loop, where to check quality, batch or online, cost of a workflow, review or refactor a workflow, choose a pattern, retrieval or RAG design, blind verification, independent verifiers, majority vote, hidden reference, display ids, or "how should I build this in agent-actions".
---

# Agent Actions Workflow Design

Design an agent-actions workflow before you write its YAML, and review the design of one that exists.

A workflow that runs is not yet a good workflow. The YAML can be valid while one action does three jobs, a model judges its own output, every action reads the whole input, or nothing checks the result. This skill gives a method to go from a task to a design, a catalog of the building blocks with when to use each, a pattern chooser, and a checklist. For the syntax of each block, use `agac-agent-skills`.

## Terms

| Term | Meaning in this skill |
|---|---|
| record | One unit of input that flows through the workflow, for example one ticket, one page or one pull request |
| unit of outcome | One decision or one artifact that one action produces for a record |
| step | One action of the design, before you choose its kind |
| bus | The record's `content`: each action adds its output under its own name |
| check | Anything that decides if an output is good enough: a schema, a rule, a check tool, a verifier, a person |

## Rules

1. **Design on paper first.** Write down what one record is, what the workflow must produce for it, and how you will know that the output is good. Write the YAML only after that.
2. **One action, one unit of outcome.** An action makes one decision or one artifact. A prompt that asks for "classify, then summarize, then write" is three actions. Small actions are cheaper to test, to check and to run again with `--rerun`. Do not split one unit of outcome before you must. An action that passes its checks needs no split. Split it when its checks keep failing and the failure does not show which part is wrong. Use the smallest model whose checks pass.
3. **Let code decide what code can decide.** Use a tool action, a check tool or a code rule for counting, matching, joining, deduplicating, formatting and limits. Use a model only for a step that needs judgment or language.
4. **Never let an action judge its own output.** Separate generation, judgment and formatting. A writer that also grades itself passes itself. Put the judgment in an `expect:` rule, a later action, or independent verifiers.
5. **Give each action the least context.** Distil a large input once, then observe the distilled field. Every observed field costs tokens on every record, and a large unrelated field pulls the model off its task.
6. **Every quality claim needs a check.** The schema checks the shape. An `expect:` rule checks one record. A check tool checks across the records of a file. Blind verifiers check without the reference. `agac traces --diff --stats` checks a change between two runs.
7. **Choose control flow by what the record needs.** A guard skips or filters one action. A router sends each record to exactly one branch. A loop runs a branch again when a later step says the output failed. Versions run independent attempts. An `expect:` repair asks the same action again when its own rules fail. The tables below pick one.
8. **Test the design before you pay for it.** Run it offline with `agac run --sandbox`, pin its outcomes with `agac sandbox check`, then run a few real records (`--record-limit`), then compare runs with `--stats` before you change a prompt or a model.

## The design method

Answer each question in order. Each answer is a decision you can write down and review.

| Step | Question | Write down |
|---|---|---|
| 1. Outcome | What must exist at the end, for whom, and in what form (rows in a table, a file, a review queue)? | The final output and where it goes: `agent_io/target/`, a database table (`outputs:`), a file a sink writes, a person |
| 2. Record | What is one record? Where does it come from? How many are there per run? Does the run repeat, for example each week? | The record unit, the data source (`staging/` files or a database), the volume, and how each run gets only its new records (a new input file, or a database query that `--refresh-input` reads again). A file tool works on the records of one input file: put the records that must be counted or grouped together in one file |
| 3. Units of outcome | Which decisions and artifacts lead from the record to the outcome? | A list of steps, one unit of outcome each, in the order they depend on each other |
| 4. Kind of each step | Does the step need judgment, or can code do it? Does it need a person, an outside tool, a large reference? | For each step: LLM, tool, check tool, MCP, HITL, with retrieval or seed data where needed (see the table below) |
| 5. Context | What is the least that each step must see? Which large field can one step distil for the others? | For each step: its `observe` list, its `passthrough`, its seed data |
| 6. Control flow | Does every record take every step? Do records take different paths? Must a step run again? | Guards, routers and joins, loops, versions (see the table below) |
| 7. Checks | How do you know each output is good? What must never reach the outcome? | For each step: its schema, its `expect:` rules, its check tools, its verifiers, its human gate |
| 8. Cost and scale | How many model calls does one record cost? Can the results wait hours? | `run_mode` (online or batch), the model of each step, `record_limit` for tests, prompt caching |
| 9. Test and compare | How will you test it without a model? How will you know a later change is better? | A `sandbox_expected.yml`, a labelled baseline run, a `compare:` block for the metrics that matter |

Draw the result as a graph before you write YAML: one box for each action, one arrow for each dependency, one diamond for each router. A design that you cannot draw is not ready.

## Choose the kind of each step

| The step needs | Use | Not when |
|---|---|---|
| Judgment, language, extraction from free text | An LLM action (the default kind) with a schema | Code can decide it: then a tool is cheaper and gives the same answer every time |
| A transform, a lookup, a join, a count, a format, a limit | `kind: tool` with a `@udf_tool` function | The step must read meaning in free text |
| Work across all the records of a file by code: deduplicate, count, rank, split into many records, merge | `kind: tool` with `granularity: file` | Each record can be done alone: a record tool is simpler |
| Judgment across records: group by meaning, choose the best of a set, write one summary of many | LLM actions run one record at a time, so pack first: a file tool packs the records into one record, an LLM action judges it, a file tool unpacks the result (Map-Reduce) | A rule can group the records (an exact key, a label an earlier LLM action gave): a file tool alone is cheaper |
| A rule across records: values that must differ, a share no value may pass, lengths that must not spread | A shipped check tool: `agac.check_distinct`, `agac.check_distribution`, `agac.check_length_spread` | The rule is about one record: use an `expect:` rule |
| A call to an outside system that an MCP server offers | `kind: mcp` with `server:` and `tool:` | You need logic around the call: write a tool action |
| A person to approve or reject, with a comment | `kind: hitl` (file granularity). The run waits while the review UI runs on localhost, at most `timeout` seconds (3600 at most) | The decision can be a rule or a judge. Or the reviewer answers days later: then keep the decisions as data that a later run reads ("Review Decisions as Data" in `agac-agent-skills`: `references/workflow-patterns.md`) |
| An export, a message, a write to another system as the last step | A tool action with `terminal: true` | Another action must read its output: a sink passes records on, and nothing depends on it |
| Facts from a large reference, or from what other records produced | `context_scope.retrieve` on the action that needs them (`from:` a knowledge base or an earlier action) | The reference is small and the same for every record: use seed data |
| Fixed reference data for every record (a policy, a list of values) | Seed data: declare it under `context_scope.seed` (`key: $file:<file>`), then read `{{ seed.key }}` with no observe | It is large: distil it, or retrieve only the part a record needs |

## Choose the control flow

| The records need | Use | Why not the others |
|---|---|---|
| Every record takes every step | A chain of `dependencies` | — |
| Some records skip one step, and continue | A guard with `on_false: skip` | The skipped action writes null: a later action must observe its fields as optional (`action.field?`) and wrap them in `{% if %}`, or the record fails |
| Some records stop here | A guard with `on_false: filter` | A filtered record is in no later action, so a later join cannot gather it |
| Each record takes exactly one of several paths, and the paths meet again | `- route:` with its cases and a `default:`, then `- join:` | Guards on parallel actions cannot be joined, and a record can pass two of them |
| The same group of steps in several places | A branch file and `- include:` (with `as:` for a second copy) | Copying actions makes them drift apart |
| A later step finds a fault, and the steps before it must run again with that finding | `- loop:` with `until:`, `feedback:` and `max_iterations` (1 to 10) | An `expect:` repair runs only the one action, against its own rules |
| One action's output fails its own rules, and a new attempt may pass | `expect:` with `repair: auto` | A loop is heavier: use it when the verdict comes from later actions |
| Several independent attempts at the same step, then one choice or a vote | `versions:` and a merge action with `version_consumption` | A loop runs attempts one after the other and each sees the last |

## Choose the checks

Put a check where the fault starts. Use the cheapest check that can decide.

| Level | Check | Catches | Costs |
|---|---|---|---|
| Shape | The schema, with `required: true` on each field a later step reads | A missing field, a wrong type, a value outside an `enum` | Nothing |
| One record, by code | `expect:` rules: `not_null`, `accepted_values`, `matches_regex`, `word_count_between`, `no_forbidden_phrases` | A value outside the rule, with a repair round if you allow it. A rule reads the action's own output only: to compare it with the input (a quote that must be in the source), check it in a tool action | Nothing, plus the repair calls |
| One record, by judgment | An `llm_judge` rule; `context:` gives the judge fields of upstream actions (not `source`: let a tool copy a staged field first) | A fault that only a reader can see | One call for each vote, record and repair round |
| Across records | A check tool at file granularity | Outputs that all open the same way, one value that takes over, lengths that spread | Nothing |
| Independent of the reference | Blind verifiers and a vote ([references/blind-verification.md](references/blind-verification.md)) | A grader that agrees because it saw the expected value | One call for each verifier and record |
| A person | `kind: hitl` | What no rule can state | A person's time |
| Between two runs | `agac traces --diff A B --stats`, with a `compare:` block and `--fail-on` in CI | A prompt or model change that made a field, a rule or the answer worse | Nothing: it reads the stored traces |

## Choose cost and scale

- **Count the calls of one record.** Add up the LLM actions, the versions, the judge votes and the repair rounds. Multiply by the records of a run. Then decide.
- **Then measure.** Run 10 to 30 real records and read `agac usage -w <workflow>`: the tokens and the cost of each action. Divide by the records, then multiply by the full run. Count only the actions of the current design. The usage of a test session also holds reruns and removed actions, so its total is higher than one clean pass.
- **`run_mode: batch`** costs less (up to half) and takes hours. Use it for large runs that can wait. Use `online` while you build and for runs that must answer now. One workflow can mix them by action.
- **`record_limit`** on the first action, or `--record-limit N` on `agac run`, tests the design on a few records.
- **`enable_prompt_caching: true`** (Anthropic) lowers the price when many records share a long prompt. Put the shared part first, and `{% cache_point %}` after it.
- **Choose the model by the step.** A distil or classify step can use a small model. Keep the large model for the steps that need it, and compare the swap with `--stats --margin` before you keep it.
- **`on_empty`** says what an empty answer does: `warn` (the default), `error` or `skip`.

## Pattern chooser

| Problem | Pattern | Where |
|---|---|---|
| A long input that several steps read | Distil before generating | `agac-agent-skills`: `references/workflow-patterns.md` |
| A model misses items in one pass | Diversity extraction: versions, then a merge | `agac-agent-skills`: `references/workflow-patterns.md` |
| One input holds many items that each need work | 1→N expand with a file tool | `agac-agent-skills`: `references/workflow-patterns.md` |
| The same item comes back in different words | Semantic dedup: an LLM action labels each item, a file tool keeps one per label. agac has no embeddings; a tool that calls an embedding service runs for real in a sandbox run | `agac-agent-skills`: `references/workflow-patterns.md` |
| Items must be grouped, counted or ranked by meaning across records | Map-Reduce: pack with a file tool, judge with an LLM action, unpack with a file tool | docs: `guides/design-patterns` |
| One judgment is not reliable enough | Quality voting: versions and a vote | `agac-agent-skills`: `references/workflow-patterns.md` |
| You want the best of several drafts | Pooling: generate candidates, then select one | `agac-agent-skills`: `references/pooling-approach.md` |
| Records need different handling by type | A router and a join | docs: `reference/configuration/routes` |
| A later check finds faults that a rewrite can fix | Verify, then rewrite: a loop, or a guarded rewrite | `agac-agent-skills`: `references/loop-patterns.md` |
| Outputs must be checked without the reference | Blind verification | [references/blind-verification.md](references/blind-verification.md) |
| A person must approve before the output goes on | HITL as a gate | `agac-agent-skills`: `references/workflow-patterns.md` |
| Answers must come from documents | Retrieval with citations: index, query, rerank, cite and measure | [references/retrieval-patterns.md](references/retrieval-patterns.md) |
| One workflow serves many domains (products, customers, regions), each with its own facts and terms | Keep the prompts and tools neutral. Put the facts of each domain in its own seed file, and let `select_by: source.<field>` choose the file for each record. A record of a new domain needs a new seed file, not a new workflow | docs: `reference/context/seed-data` |

Most workflows combine three or four of these. The worked example in [references/worked-example.md](references/worked-example.md) combines distil, a router and a join, rules with repair, a check across records, and a sink.

## Anti-patterns

| You see | Why it is bad | Do this instead |
|---|---|---|
| One prompt that classifies, writes and grades | The grade passes its own writing, and a fault cannot be found or run again alone | One action for each unit of outcome |
| Every action observes `source.*` | Tokens on every record, and the model drifts to fields it does not need | Distil once, observe the distilled field |
| Records take different paths through a chain of guards | A filtered record never reaches a join, and two guards can both pass | `- route:` and `- join:` |
| A model counts, sorts, deduplicates or formats | It is slow, costs money and gives a different answer each time | A tool action |
| Quality is written into the prompt only ("make sure that…") | Nothing checks it, so nothing tells you when it fails | An `expect:` rule or a check tool |
| A rule blocks records from the first run | A wrong rule fails good outputs | Start with `severity: warn` and calibrate (`agac-expectations`) |
| A rule blocks records, but known-good examples of the outcome fail it too | The rule measures your taste, not quality, and it removes good outputs | Run each blocking rule on the known-good examples you have (reference samples, approved outputs). A rule that fails one of them only counts: keep it as `severity: warn` |
| An `llm_judge` condition does not say what it does not apply to | The judge applies each condition to every item it sees, and fails good outputs. For example, it fails the items that are wrong by design, because they are not true | Name the items each condition does not apply to, in the condition. Read the judge's failure reasons on a sample before the rule blocks |
| A step must write plausible wrong items (negative examples, decoy records, adversarial test inputs), and it observes the right answer in any field | It writes each wrong item as a contrast with the right one, so the output shows the answer. Removing the answer from the prompt words is not enough: a field that restates it has the same effect | Give the step only what a wrong item needs (the conditions, the common mistakes), and remove the answer from every field it observes. Check the result across records with a check tool |
| A prompt or model change is kept because a few outputs look better | Chance looks like a gain on a few records | Label the runs and read `agac traces --diff A B --stats` |
| `--fresh` after each edit | It throws away every paid output | `agac run --rerun <action>` |
| A separate translation action for input in many languages | One more call per record, for text no step needs | Ask the distil step to write its fields in one language. Translate on its own only when a later step needs the full translated text. Keyword retrieval is tuned for English |

## Review a design

Before the first real run, check each line:

1. Each action has one unit of outcome, and its `intent` says which.
2. Each LLM action's prompt reads only what it observes, and observes only what its prompt reads.
3. Each field that a later step reads is `required: true` in its schema.
4. No action reads a large field that an earlier action already distilled.
5. Code does every step that code can do.
6. No action grades its own output.
7. Each step that can fail has a check, and each check runs where the fault starts.
8. Different paths use a router and a join, not parallel guards.
9. The calls for one record, times the records, give a cost you accept.
10. `agac run --sandbox` completes, and `agac sandbox check` pins the counts you expect.

`agac inspect -w <workflow>` shows the graph and runs the pre-flight. Its warnings are design findings too: a prompt that reads a field its producer does not guarantee is a missing `required: true`.

## A change to a working workflow

A workflow is never done: prompts, models and rules change. Make each change measurable:

1. Label the run before the change: `agac run -w <workflow> --label baseline`.
2. Change one thing, then run again with its own label: `--label shorter_prompt`. Use `--rerun <action>` so only the changed action and the steps after it run again.
3. Compare the two runs of the action: `agac traces -w <workflow> -A <action> --diff baseline shorter_prompt --stats`. The table tests each field, each rule's pass rate and the answer itself, and says which change is more than chance.
4. For a model swap, give a margin: `--margin 0.03`. For CI, add `--fail-on inferior` or `--fail-on worse`, or set them in the action's `compare:` block.
5. A metric that your schema and rules do not measure can be a `@compare_metric` function in your tools.

## Gotchas

1. **A valid workflow is not a good design.** Pre-flight checks the wiring, not the split into actions, the checks or the cost. Use the review list above.
2. **A guard reads a field without observing it.** Observe a field only when the prompt or tool reads it, not to guard on it.
3. **A router needs a string field and a `default:`.** With `default: filter` and an `enum` on the field, every value of the enum needs a case.
4. **A filtered record is gone for every later action.** If a later step must count or gather every record, filter late, or route instead.
5. **The sandbox tests the wiring, not the quality.** The offline mock answers at random. Read real outputs, and compare real runs with `--stats`, before you trust a prompt.
6. **`--stats` pairs records by their source.** A record that a file tool builds from many inputs gets a new identity when its inputs change. Compare the actions above an aggregation, on the same input.
7. **A new field is missing from the stored answers.** agac keeps the answers of an action after you edit its schema or prompt. A later action that observes the new field then fails on each record answered before the edit (`declared fields ['<field>'] not found`). Observe the new field as optional (`action.field?`), guard on a field that every stored answer has, or answer the action again with `--rerun`.
8. **Run the repair again for the failed records only.** Some records can use up the `expect:` rounds. `agac run -w <workflow> --rerun <action> --where '<action>.expect.overall_pass == false'` answers only those records again. It runs that action and the actions that read it. The other records keep their answers. `--dry-run` counts them first.
9. **Output tables are written only when the run completes every action.** A sandbox run and a sampled run (`--record-limit`) write no table, and a record that a guard filtered writes no row: filter the rows that must not be written before the action that `outputs:` names.

## References

| File | Read it when |
|---|---|
| `references/blind-verification.md` | A check must not see the reference. Verifiers answer from the source alone, and a tool counts their vote |
| `references/blind-verification-display-ids.md` | You build the blind view: why real ids leak, the fix, and how to check the view |
| `references/blind-verification-consensus.md` | You choose how many verifiers to use, the vote rule, and how to break errors that the verifiers share |
| `references/building-blocks.md` | You need every building block in one place: what it does, when to use it, when not, and where its syntax is |
| `references/retrieval-patterns.md` | A step needs facts from documents or from other records: what to index, how to write the query, what to do with the matches, and how to measure the search |
| `references/worked-example.md` | You want to see the method applied: a task statement, the decisions of each step, the graph, the workflow, its prompts, schemas and tool, and its sandbox run |

## Docs

- Design patterns (docs: `guides/design-patterns`)
- Core concepts (docs: `tutorials/concepts`)
- Configuration (docs: `reference/configuration/index`)
- Routes and joins (docs: `reference/configuration/routes`), branches (docs: `reference/configuration/branches`) and loops (docs: `reference/configuration/loops`)
- Guards (docs: `reference/execution/guards`), versions (docs: `reference/execution/versions`), granularity (docs: `reference/execution/granularity`) and run modes (docs: `reference/execution/run-modes`)
- Expectations (docs: `reference/validation/expectations`) and check tools (docs: `reference/tools/index`)
- Prompt traces and run comparison (docs: `reference/cli/traces`)
- Sandbox runs (docs: `guides/sandbox`)

## Related skills

- `agac-agent-skills`: the syntax of each building block, prompts, tools, the sandbox and debugging
- `agac-expectations`: write and calibrate the `expect:` rules that the design calls for
- `agac-operations`: run the design at scale, recover a run, and check its output counts
