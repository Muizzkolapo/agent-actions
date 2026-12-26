---
title: agac-agent-skills
description: The skill that teaches an AI assistant to build, run, inspect and debug agent-actions workflows, and to test them offline
sidebar_position: 3
---

# agac-agent-skills

`agac-agent-skills` is the main skill. It teaches an AI coding assistant to build, run, inspect and debug agent-actions workflows. It also teaches the assistant to test each change offline with `agac run --sandbox` before a real run.

## When the Assistant Uses It

The assistant loads this skill when a request is about:

- workflow YAML, tool actions (UDFs), `observe`, `passthrough` and `drop`
- guards, versions, branches, `include` and `as:`, routes, joins and loops
- schemas, seed data, prompts and HITL
- running or resetting a pipeline, or output that is empty or filtered
- the sandbox: the offline mock, scenarios, `sandbox.yml`, stubs, the `chaos` preset, `agac sandbox check` and `sandbox_expected.yml`
- CSV input. The skill points to the example `csv_classify`, which runs an LLM over each row of a CSV file with checks
- knowledge bases, `context_scope.retrieve`, retrieval with citations and `agac knowledge`
- `agac tune`, or a prompt that fails its `expect:` rules on many records

## What It Teaches

**Eight rules.** The skill starts with rules that prevent the most common errors:

1. Each dependency needs at least one field in `observe`.
2. Each action that `observe`, a prompt or a guard names must be upstream through `dependencies`.
3. Each `{{ namespace.field }}` in a prompt needs a matching `observe` entry.
4. Observe only what the action needs.
5. A guard field carries the name of its action (`upstream.field == value`).
6. A record tool reads `data["action"]["field"]`. A FILE tool reads flat keys.
7. Seed data and `{{ retrieve.<entry>.matches }}` need no `observe`.
8. Test offline first, with `agac run --sandbox`.

**The project layout.** Where the workflow file, the prompts, the schemas, the tools, the branch files, the sandbox files and the knowledge sources go.

**Each action type, with YAML.** An LLM action, a record tool, a FILE tool, a versioned action with a merge, a guard with a conditional rewrite, an MCP action and a HITL action. It also shows:

- branches, routes, joins and loops
- tool `args:`, `terminal: true` for a sink, and the shipped check tools (`agac.check_*`)

**Keys and generation settings.** The key of each vendor and the `vendors:` block, the settings with one name for every vendor (`temperature`, `max_tokens`, `top_k`, `seed`, `reasoning` and others), and `agac inspect action`, which shows where each value comes from. The skill points to the example `mixed_vendors`.

**Prompts, context scope and schemas.** The prompt store format, the three context directives and the two schema forms.

**Commands.** Validate, run, resume, run with `--fresh`, run in the sandbox, check against `sandbox_expected.yml`, read dispositions, read usage, and tune a prompt with `agac tune`.

**Gotchas.** Five mistakes that fail without a clear message: a namespace typo in a tool, a field that the schema does not declare, a configuration edit that runs nothing again, `--fresh` that discards paid output, and a tool that the run cannot find.

**Debugging.** A checklist for output that is wrong when the pipeline did not fail. It also shows how to follow one record with `agac dispositions --record`, and how to read traces, records and previews.

## Files in the Skill

| File | What it holds |
|------|---------------|
| `SKILL.md` | The rules, the layout, the action types, prompts, context scope, schemas, commands and debugging |
| `references/workflow-patterns.md` | Eight patterns with YAML: diversity extraction, 1→N expand, semantic dedup, quality voting, parallel generate and consolidate, distil before generating, verify and rewrite if failed, HITL as a conditional gate. Five rules for any workflow: separate generation from judgment, check structure defects, put a rule on every writer of a field, keep review decisions as data, calibrate a dedup threshold |
| `references/context-scoping.md` | `observe`, `passthrough` and `drop`, the dependency anchor rule, wildcard and explicit fields, common mistakes |
| `references/loop-patterns.md` | When to use a `- loop:` entry, and chains of actions with guards: verify and rewrite, a fix round on an `expect` verdict, aggregate thresholds, sequential enrichment, contract checks |
| `references/pooling-approach.md` | Sequential and parallel pooling, the design of a selection action, pooling compared with versions |
| `references/prompt-engineering.md` | One unit of outcome for each action, distil before generating, seed data, output contracts, version diversity, nine lessons for prompting small models in pipelines, and when and how to tune a prompt with `agac tune` |
| `references/database-io.md` | `connections:`, a `database` data source and its snapshot, `outputs:` tables and their modes, `--refresh-input`, `agac export` |
| `references/knowledge-retrieval.md` | `knowledge:` bases, `context_scope.retrieve`, the search step, prompts with citations, `agac knowledge`, the change warning and `--rerun` |
| `references/sandbox-testing.md` | `agac run --sandbox`, what the mock answers, the scenario file, presets, the starter template, `agac sandbox check`, recipes and limits |
| `scripts/inspect_action.py` | Shows the configuration of one action and how its template variables resolve |
| `scripts/reset_workflow.py` | Resets the state of a workflow |

## The Scripts

Run the scripts from the project root, or from any folder below it. Each script finds the project root: it looks for `agent_actions.yml` in each parent folder.

```bash
# The configuration of one action, its dependencies, its observe fields,
# its output schema and how its template variables resolve
python3 .claude/skills/agac-agent-skills/scripts/inspect_action.py <workflow> <action>
python3 .claude/skills/agac-agent-skills/scripts/inspect_action.py <workflow> <action> --tools tools

# Soft reset: remove .agent_status.json so that the next run drives the workflow again.
# The store stays, so completed records are carried forward, not answered again.
python3 .claude/skills/agac-agent-skills/scripts/reset_workflow.py <workflow>

# Full reset: remove target/, the store (all but its run lock file), the status file
# and sandbox/, and the local records of the workflow's batches
python3 .claude/skills/agac-agent-skills/scripts/reset_workflow.py <workflow> --full
```

`reset_workflow.py --full` takes the run lock that `agac run` takes. It exits with code 75 while a run of the workflow is in progress. On Windows, with a plain `python3`, it cannot check the lock and only warns.

## Example Requests

- "Add an action that summarises each ticket, and test it in the sandbox."
- "Why does `review_answers` have no records?"
- "Route each record by `classify.format` to its own branch, then join the branches."
- "Search the policy knowledge base for each claim and cite the source."

## Where the Facts Live in the Docs

- [Configuration](../../reference/configuration/index.md), [Branches](../../reference/configuration/branches.md), [Routes](../../reference/configuration/routes.md) and [Loops](../../reference/configuration/loops.md)
- [Context Scope](../../reference/context/context-scope.md) and [Guards](../../reference/execution/guards.md)
- [Tool Actions](../../reference/tools/index.md) and [Custom Tools](../custom-tools.md)
- [Sandbox](../sandbox.md), [Knowledge Bases](../knowledge.md) and [Human-in-the-Loop](../human-in-the-loop.md)
- [Prompt Tuning](../prompt-tuning.md) and [tune Command](../../reference/cli/tune.md)

## Related Skills

- [`agac-operations`](./agac-operations.md): run a large workflow and check its output counts
- [`agac-expectations`](./agac-expectations.md): `expect:` rules, judges and their calibration
- [`agac-workflow-design`](./agac-workflow-design.md): blind verification, with verifiers that never see the reference
