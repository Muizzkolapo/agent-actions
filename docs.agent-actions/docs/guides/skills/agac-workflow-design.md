---
title: agac-workflow-design
description: The skill that teaches an AI assistant to design an agent-actions workflow before it writes the YAML, and to review the design of a workflow that exists
sidebar_position: 2
---

# agac-workflow-design

`agac-workflow-design` teaches an AI coding assistant to design a workflow before it writes the YAML. A workflow can be valid and still be a poor design: one action does three jobs, a model grades its own output, every action reads the whole input, or nothing checks the result. The skill gives the assistant a method to go from a task to a design, a catalog of the building blocks with when to use each, a pattern chooser and a review list.

## When the Assistant Uses It

The assistant loads this skill when a request is about:

- designing or planning a workflow, or its architecture
- how to split a task into actions
- which action kind to use: an LLM, a tool, a check tool, MCP or a person
- a router or guards, versions or a loop, an `expect:` repair or a loop
- where to check quality
- batch or online, and the cost of a workflow
- reviewing or refactoring a workflow, or choosing a pattern
- retrieval design, and checks with verifiers that never see the reference (blind verification)
- "how should I build this in agent-actions"

## What It Teaches

**Eight rules:**

1. Design on paper first: what one record is, what the workflow produces, and how you know that the output is good.
2. One action, one unit of outcome: one decision or one artifact.
3. Let code decide what code can decide.
4. Never let an action judge its own output.
5. Give each action the least context: distil a large input once.
6. Every quality claim needs a check, at the level where the fault starts.
7. Choose the control flow by what the record needs.
8. Test the design before you pay for it: the sandbox, then a few real records, then a comparison of runs.

**A design method in nine steps:** the outcome, the record, the units of outcome, the kind of each step, its context, the control flow, the checks, cost and scale, and how to test and compare. Each step has its question and the decision to write down.

**Three decision tables:** the kind of each step (LLM, tool, file tool, check tool, MCP, HITL, sink, retrieval, seed data), the control flow (a chain, a guard that skips or filters, a router and a join, a branch, a loop, an `expect:` repair, versions), and the checks (the schema, code rules, a judge, a check tool, blind verifiers, a person, and a comparison of two runs).

**Cost and scale:** count the calls of one record, then measure the cost of a few real records with `agac usage`, choose `run_mode`, cache a shared prompt, and choose the model by the step.

**A pattern chooser** that maps a problem to a pattern and to the page that shows it (one workflow for many domains with `select_by` seed files among them), **anti-patterns** with what to do instead (blocking rules that known-good examples fail, judge conditions with no stated limits, a step that writes wrong items while it sees the right answer), and **a review list** to check before the first real run.

**Retrieval patterns:** what the built-in search does and does not do, a chooser from the problem to the pattern, and each pattern with its design and its cost.

**Blind verification:** verifiers that answer from the source alone, a blind view with display ids that do not show the reference, and a vote that a tool counts. It was the separate skill `agac-blind-verification` before.

**A change to a working workflow:** label the runs, change one thing, and compare the runs with `agac traces --diff --stats` before you keep the change.

## Files in the Skill

| File | What it holds |
|------|---------------|
| `SKILL.md` | The rules, the design method, the decision tables, cost and scale, the pattern chooser, anti-patterns, the review list, a change to a working workflow, and gotchas |
| `references/blind-verification.md`, `blind-verification-display-ids.md`, `blind-verification-consensus.md` | Checks that must not see the reference: the pattern, the blind view and its display ids, and how many verifiers and which vote rule to use |
| `references/building-blocks.md` | Every building block in one place: what it does, when to use it, when not, and where its syntax is |
| `references/retrieval-patterns.md` | 21 retrieval patterns for agent-actions: index time (chunks, titles, enrichment, metadata, ids), query time (query writing, filters, exact lookup, several queries, typing errors), after the search (rerank, diversity, context size, no answer), grounded writing, multi-step search, records as a corpus, outside engines, and how to measure the search alone |
| `references/worked-example.md` | The method applied to one task (release notes from merged pull requests): the decisions of each step, the graph, the workflow, its prompts, schemas and sink, and its sandbox run |

This skill has no scripts.

## Example Requests

- "Design a workflow that turns support transcripts into a weekly list of product issues."
- "Should this step be a tool or an LLM action?"
- "Review the design of this workflow before we run it on 10,000 records."
- "My records go through four guards. Should this be a router?"
- "How do I know that the new prompt is better than the old one?"
