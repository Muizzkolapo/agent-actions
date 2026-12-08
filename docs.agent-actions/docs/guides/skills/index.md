---
title: AI Assistant Skills
description: The five skills that agent-actions ships for Claude Code and OpenAI Codex, what each teaches, and how to install them
sidebar_position: 1
---

# AI Assistant Skills

A skill is a folder of instructions that an AI coding assistant reads when a task needs it. agent-actions ships five skills. They teach Claude Code or OpenAI Codex how to design, build, run and check agent-actions workflows. Thus you do not explain the framework again in each session.

## Install the Skills

Run this command one time in each agent-actions project:

```bash
agac skills install --claude   # Claude Code: .claude/skills/
agac skills install --codex    # OpenAI Codex: .codex/skills/
```

The command copies all five skills. It does not replace a skill that is already in the target folder. After you upgrade agent-actions, add `--force` to replace the installed skills with the new ones. See [skills Command](../../reference/cli/skills.md).

## The Five Skills

| Skill | Use it to | The assistant loads it for |
|-------|-----------|----------------------------|
| [`agac-workflow-design`](./agac-workflow-design.md) | Design a workflow before you write its YAML, or review a design | Design a workflow, plan a pipeline, which action kind, tool or LLM, route or guard, versions or loop, where to check quality, batch or online, "how should I build this" |
| [`agac-agent-skills`](./agac-agent-skills.md) | Build, run, inspect and debug a workflow, and test it offline | Workflow YAML, tools, context scope, guards, versions, branches, routes, loops, schemas, prompts, HITL, the sandbox, knowledge bases |
| [`agac-operations`](./agac-operations.md) | Run a large workflow safely, recover it without paying twice, and check its output counts | Batch or online mode, resume, `--rerun`, `retry --all`, exit codes, cost, memory, context window limits, "the run succeeded but the output is wrong" |
| [`agac-expectations`](./agac-expectations.md) | Declare output-quality rules, and calibrate them before they may block records | `expect:`, `llm_judge`, votes, repair, `on_exhausted`, the rule types, verdicts |
| [`agac-blind-verification`](./agac-blind-verification.md) | Check outputs with verifiers that never see the reference | Blind verification, majority vote, consensus, display ids, extraction QA, label checks |

Start with `agac-workflow-design` for a new workflow, and with `agac-agent-skills` to write or fix one. Each skill names the other four, and the assistant moves to them when the task needs them.

## How an Assistant Uses a Skill

1. The assistant reads the `description:` of each installed `SKILL.md`. The description lists the words that make the skill relevant.
2. When your request matches a skill, the assistant reads its `SKILL.md`.
3. `SKILL.md` links to longer files in `references/`. The assistant reads one of them only when the task needs it.
4. Some skills have helper scripts in `scripts/`. The assistant runs them from the project root with `python3`.

Each skill has this layout:

```
.claude/skills/<skill>/
├── SKILL.md           # The rules, the patterns and the commands
├── references/        # Longer guides that SKILL.md links to
└── scripts/           # Helper scripts, where the skill has them
```

## One Structure for Each Skill

Each `SKILL.md` has the same sections, in this order. Thus an assistant finds the same kind of information in the same place in each skill.

| Section | What it holds |
|---------|---------------|
| Frontmatter | `name` (the folder name) and `description`, which ends with the words that make the skill relevant (`Triggers on ...`) |
| Title and purpose | What the skill is for, and when to use it |
| `## Rules` | Numbered rules that prevent the most common errors |
| The skill's own sections | The patterns, the commands and the examples |
| `## Gotchas` | Numbered mistakes that pass the checks or fail without a clear message |
| `## References` | Each file in `references/` and `scripts/`, and when to read it |
| `## Docs` | The documentation pages that hold the full facts. Each entry names a page as a `docs:` pointer |
| `## Related skills` | The other four skills, and when to move to each |

A test of agent-actions checks this structure. It also checks that each file and each documentation page that a skill names exists.

## Skills and the MCP Server

The skills teach the assistant. The MCP server (`agac mcp`) gives the assistant tools that run and read workflows. An assistant with a shell can use the two together. An assistant without a shell, for example Claude Desktop, can use the server only. The `agac-operations` skill maps each command to its MCP tool. See [mcp Command](../../reference/cli/mcp.md).

## Keep the Skills Current

The skills describe the agent-actions version that installed them. After an upgrade, run `agac skills install --claude --force` (or `--codex --force`). An old skill can teach a key or a flag that the new version refuses.
