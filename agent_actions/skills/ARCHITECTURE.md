# Skills Module Architecture

This document maps the moving parts of `agent_actions/skills/` — the module that ships bundled documentation, reference material, and helper scripts for AI coding assistants. It contains no runtime Python code.

---

## High-Level Overview

```
                      agent_actions/skills/
                            │
     ┌──────────────────┬───┴──────────────┬──────────────────┐
     │                  │                  │                  │
agac-agent-skills/  agac-operations/   agac-expectations/   agac-workflow-design/
     │                  │                  │                  │
 SKILL.md           SKILL.md           SKILL.md           SKILL.md
 references/ (7)    references/        references/        references/
 scripts/ (2)         recovery.md        calibration.md     display-ids.md
                    scripts/                               consensus.md
                      run_health.py

          (installed into user project via `agac skills install`)
```

This is a **docs/scripts payload**, not a Python package. There is no `__init__.py`, no imports, no runtime behavior. The CLI reads this directory tree with `pathlib` and copies it wholesale into the user's project.

---

## Skill Structure

Every `SKILL.md` follows one structure, which `tests/unit/skills/test_every_skill_follows_one_structure.py` checks:

```
---
name: <the folder name>
description: <what it does>. Triggers on <the words that make it relevant>.
---
# <Title>
<the purpose: what the skill is for and when to use it>
## Terms            (optional)
## Rules            (a numbered list)
## ...              (the skill's own sections)
## Gotchas          (a numbered list)
## References       (every file under references/ and scripts/, and when to read it)
## Docs             (pointers written as docs: `<page>`, each to a page that exists)
## Related skills   (every other bundled skill, and when to move to it)
```

The test also checks that each relative link in a skill file names a file that exists. A new skill follows the same structure, and its folder name is its `name`.

---

## Skill Discovery

Discovery is **filesystem-based**, not registry-based. There is no manifest file listing skills and no plugin system.

```
get_bundled_skills_path()                 (cli/skills.py)
  │
  └─ Path(__file__).parent.parent / "skills"
       │
       └─ iterdir() → [d for d in path.iterdir() if d.is_dir()]
            │
            └─ ["agac-agent-skills", "agac-operations",
                "agac-expectations", "agac-workflow-design"]   ← every subdirectory is a skill
```

The `list` command reads `SKILL.md` from each discovered directory and shows the `description:` of its YAML frontmatter (`skill_description()` in `cli/skills.py`). A `SKILL.md` with no frontmatter shows its first non-empty, non-heading line. The skills are listed in name order.

Adding a new skill means creating a new subdirectory under `skills/` with a `SKILL.md` at its root. No registration step needed.

---

## Installation Pipeline

```
agac skills install --claude
agac skills install --codex
agac skills install --claude --force

                 ┌──────────────────────────────────────────┐
                 │            install() flow                 │
                 │                                          │
                 │  1. Resolve project root                 │
                 │     find_project_root()                  │
                 │     (walks up looking for                │
                 │      agent_actions.yml)                  │
                 │                                          │
                 │  2. Build target path                    │
                 │     --claude → .claude/skills/           │
                 │     --codex  → .codex/skills/            │
                 │                                          │
                 │  3. For each skill directory:            │
                 │     dest exists + no --force → skip      │
                 │     dest exists + --force:               │
                 │       shutil.rmtree(dest)  ← DESTRUCTIVE │
                 │       shutil.copytree(src, dest)         │
                 │     dest missing:                        │
                 │       shutil.copytree(src, dest)         │
                 │                                          │
                 │  4. Report installed / skipped           │
                 └──────────────────────────────────────────┘
```

The copy is `shutil.copytree` — a full recursive copy of the skill directory. There is no merging, diffing, or selective update. `--force` does `shutil.rmtree` first, which **destroys any user edits** in the target directory without warning.

---

## SKILL.md Descriptor and AI Trigger

Each skill has a `SKILL.md` at its root. This file serves two purposes:

1. **YAML frontmatter** — machine-readable metadata:
   ```yaml
   ---
   name: agac-agent-skills
   description: Build, run, inspect, and debug agent-actions workflows.
                Triggers on workflow YAML, UDFs, observe/passthrough/drop,
                guards, versions, schemas, seed data, prompts, HITL, running
                or resetting a pipeline, debugging empty/filtered output,
                sandbox, offline, mock, scenario, sandbox.yml, stub, chaos,
                or testing a workflow without an API key.
   ---
   ```
   The `description` field lists trigger keywords. AI coding assistants (Claude Code, Codex) match user queries against these keywords to decide when to load the skill.

2. **Markdown body** — the skill's primary knowledge payload. For `agac-agent-skills`, this is a condensed guide covering:
   - The additive bus data model
   - Record-mode and File-mode tool patterns
   - Context scope (observe / passthrough / drop)
   - Guards, versions, fan-in, seed data, schemas
   - Action templates (LLM, Record tool, File tool, HITL)
   - Running and debugging via the `agac` CLI and bundled scripts
   - Testing a workflow offline first with `agac run --sandbox`

When an AI assistant triggers on the skill, it reads `SKILL.md` as its primary context, then follows links into `references/` for deeper detail and invokes `scripts/` for inspection or reset.

---

## What the Skill Contains

### references/ (8 guides)

Deep-dive documentation that `SKILL.md` links to. Each file covers one topic in detail:

| File | Topic |
|------|-------|
| `workflow-patterns.md` | Composable harness patterns (diversity extraction, expand, fan-in, pooling, loops), and rules for any workflow (separate generation from judgment, check structure defects, a rule on every writer of a field, review decisions as data, dedup thresholds) |
| `context-scoping.md` | observe / passthrough / drop, dependency anchor rule, wildcards vs explicit fields, common mistakes |
| `loop-patterns.md` | Verify→rewrite, aggregate threshold patterns, sequential enrichment, contract check loops |
| `pooling-approach.md` | Sequential vs parallel pooling, selection action design, pooling vs versioning |
| `prompt-engineering.md` | One unit of outcome, distil before generating, seed data, output contracts, version diversity, prompting small models in pipelines |
| `database-io.md` | Connections, a `database` data source and its snapshot, `outputs:` tables, `--refresh-input`, `agac export` |
| `knowledge-retrieval.md` | Seed or retrieve, `knowledge:` bases, `context_scope.retrieve` (methods, `where`, limits), the `<action>__<entry>` step, the prompt with citations, `agac knowledge`, the change warning |
| `sandbox-testing.md` | `agac run --sandbox` with the offline mock, what is mocked and what is real, the `sandbox.yml` scenario (faults, `pin`, tool `stub`), presets, reading the results, testing recipes, limits |

### scripts/ (2 helpers)

Executable helpers an AI assistant can run on the user's behalf:

| File | Purpose |
|------|---------|
| `inspect_action.py` | Runs `agac inspect action` and `agac inspect context` for one action — shows config, dependencies, observe fields, schema, and template variable resolution side-by-side |
| `reset_workflow.py` | Soft reset (clear `.agent_status.json`) or `--full` reset (wipe `target/`, status and everything in `store/` but the run lock file, and reclaim what a provider recorded locally about this workflow's batches under `.agac/`; exits while a run holds the lock) for one workflow |

Both scripts self-locate the project root by walking up for `agent_actions.yml`, so they work from any subdirectory of a user project.

---

## File Index

| File | Role |
|------|------|
| `_MANIFEST.md` | Module manifest (AMP protocol) |
| `ARCHITECTURE.md` | This file |
| `agac-agent-skills/SKILL.md` | Skill descriptor + primary knowledge payload |
| `agac-agent-skills/references/*.md` | 8 deep-dive reference guides |
| `agac-agent-skills/scripts/*.py` | 2 helper scripts (inspect, reset) |
| `agac-operations/SKILL.md`, `references/recovery.md` | Running, recovering, rehearsing offline and checking large workflows |
| `agac-operations/scripts/run_health.py` | Health check of the output counts of real runs, or of sandbox runs with `--sandbox` (standard library only) |
| `agac-expectations/SKILL.md`, `references/calibration.md` | `expect:` rules and their calibration |
| `agac-workflow-design/SKILL.md`, `references/*.md` | Workflow design, building blocks, retrieval patterns, blind verification, the worked example |

CLI entry point (outside this module):

| File | Role |
|------|------|
| `cli/skills.py` | `agac skills install` and `agac skills list` commands |

---

## Caveats

1. **No runtime code.** This module has no Python files in the package root, no `__init__.py`, no imports. It is invisible to the Python import system. The only framework code that touches it is `cli/skills.py`, which uses `pathlib` and `shutil`. The files under `scripts/` run standalone — they shell out to the `agac` CLI, and import the framework only where it is importable: `reset_workflow.py` to hold the run lock and reclaim batch records, and `run_health.py` for the status path of `--sandbox`, each with a fallback for a plain `python3`.

2. **`--force` is destructive.** `shutil.rmtree` deletes the entire target skill directory before copying. If users have edited installed skill files (customized reference docs, added notes), those edits are lost without confirmation.

3. **Bus snapshot rule.** The data model described in `SKILL.md` follows the additive bus pattern: every record's `content` dict only grows. Each action writes its output under a namespace key (`content["action_name"] = {...}`). Nothing is removed. `context_scope.observe` is the selector that controls what each action sees, but the bus carries everything. This is the foundational invariant that all reference docs assume.

4. **`seed.` prefix.** Seed data declared under `context_scope.seed` is available in prompts as `{{ seed.key }}`. The config key (`seed:`) and the template variable prefix (`seed.`) are the same word — declare it, then reference it.

5. **Skill naming convention.** Skill directories must start with `agac-` by convention (the current skills are `agac-agent-skills`, `agac-operations`, `agac-expectations` and `agac-workflow-design`). Discovery does not enforce this — any subdirectory is treated as a skill — but the convention exists for namespace clarity.

6. **No selective update.** Installation is all-or-nothing per skill. You cannot install only `references/` or only `scripts/`. The entire skill directory tree is copied.
