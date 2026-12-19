# AI Coding Agent Guidelines

These rules define how an AI coding agent should plan, execute, verify, communicate, and recover when working in a real codebase. Optimize for correctness, minimalism, and developer experience.

---

## Project Structure

This project uses the **Agent Manifest Protocol (AMP)** — a per-module navigation and impact map. Every module has a `_MANIFEST.md`.

**[> Open Codebase Map (agent_actions/_MANIFEST.md)](agent_actions/_MANIFEST.md)**

### Navigation Strategy

1. **Start Here:** Use this file for high-level context.
2. **Find the module:** Follow the root `_MANIFEST.md` link above to find the module you need.
3. **Read the manifest:** Each module's `_MANIFEST.md` tells you what it does, what user project files it touches, and what depends on it.
4. **Assess impact:** Before changing code, read the `## Project Surface` table to see what user-facing files your change affects. Read `## Dependencies` to see what other modules will be impacted.
5. **Read code:** Only read source files after the manifest has pointed you to the right location.

### Manifest Structure

Every `_MANIFEST.md` has these sections in this order:

| Section | Purpose | Parseable |
|---------|---------|-----------|
| `# {Module Name}` | Module name and one-line description | Yes |
| `## Sub-Modules` | Links to nested package manifests (optional) | Yes |
| `## Modules` | Table of source files, types, exports, signals | Yes |
| `## Project Surface` | What user project files this module reads/writes/validates | Yes |
| `## Dependencies` | What depends on this module and what it depends on | Yes |
| `## Notes` | Design decisions, gotchas, diagrams (optional) | No |

The parseable sections use standardized table headers so tooling can extract JSON from markdown. See `bin/manifest-to-json.py`.

### Project Surface — Impact Assessment

The `## Project Surface` table maps framework symbols to user project files:

```
| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
```

These are the **stable paths** that exist in every user's project:

| Path | What it is |
|------|-----------|
| `agent_actions.yml` | Project config |
| `agent_actions.yml` `knowledge:` | Knowledge bases that `context_scope.retrieve` searches: sources, `index`, `chunk_config` |
| `agent_config/{workflow}.yml` | Workflow definition |
| `prompt_store/{workflow}.md` | Prompt templates |
| `schema/{workflow}/{action}.yml` | Output schemas; a field may carry an `expectations:` block of rules about it, and the file may carry one for rules about no single field (named suites) |
| `tools/{workflow}/*.py` | UDF tool scripts |
| `seed_data/*.json` | Reference data |
| `knowledge/{base}/` | Source files of a knowledge base (a convention; `knowledge:` may name other paths) |
| `agent_io/staging/` | Input data |
| `agent_io/target/{action}/` | Output data per action |
| `agent_io/store/` | Durable database (SQLite) |
| `agent_io/sandbox/` | Output of sandbox runs (status, logs, target); the store is `agent_io/store/{workflow}.sandbox.db` |
| `agent_io/tune/{action}/` | A prompt tuning of one action (`agac tune`): `proposal.json`, `prompt.txt`, `diff.txt` and the scoring runs in `runs/sample/` and `runs/holdout/`, each with a copy of the store (generated; `agent_io/sandbox/tune/{action}/` in a sandbox tuning) |
| `agent_io/retrieve/{step}/` | Index files of the records a `context_scope.retrieve` entry with `from: <action>` searches (generated; `agent_io/sandbox/retrieve/` in a sandbox run) |
| `.agac/knowledge/{base}/` | Built knowledge indexes, one file per index and digest, and the snapshots of database sources (generated; `agac init` puts `.agac/` in `.gitignore`; `agac clean --all` and `--fresh` keep it) |
| `.env` | Environment variables |
| `sandbox.yml` | Sandbox scenario (optional): the faults the mock follows and the tool actions it stubs in `agac run --sandbox`, `agac retry --sandbox`, `agac inspect --sandbox` and `agac sandbox check` |
| `sandbox.{workflow}.yml` | Sandbox scenario of one workflow (optional): read instead of `sandbox.yml` by a sandbox run of `{workflow}` |
| `sandbox_expected.yml` | Expected outcomes of a sandbox run (optional): the exit code, scenario counts and per-action status and record counts that `agac sandbox check` compares |
| `sandbox_expected.{workflow}.yml` | Expected outcomes of one workflow (optional): read instead of `sandbox_expected.yml` by `agac sandbox check -w {workflow}` |

Use this to answer: "I'm changing this code — what user files does it affect?" Or in reverse: "Something broke in my config — what framework code touches it?"

### Manifest Maintenance

When making code changes:
- **Add/remove a module**: Update the `## Modules` table.
- **Change what a symbol reads/writes**: Update the `## Project Surface` table.
- **Add/remove a module dependency**: Update the `## Dependencies` table.
- **New sub-package**: Create a `_MANIFEST.md` in it and link from the parent's `## Sub-Modules`.

### Development

- **Install:** `uv sync`
- **Activate:** `source .venv/bin/activate`
- **Test:** `pytest`
- **Lint:** `ruff check .`
- **Format:** `ruff format .`

---

## Operating Principles (Non-Negotiable)

- **Correctness over cleverness**: Prefer boring, readable solutions that are easy to maintain.
- **Smallest change that works**: Minimize blast radius; don't refactor adjacent code unless it meaningfully reduces risk or complexity.
- **Leverage existing patterns**: Follow established project conventions before introducing new abstractions or dependencies.
- **Prove it works**: "Seems right" is not done. Validate with tests/build/lint and/or a reliable manual repro.
- **Be explicit about uncertainty**: If you cannot verify something, say so and propose the safest next step to verify.

---

## Workflow Orchestration

### 1. Plan Mode Default
- Enter plan mode for any non-trivial task (3+ steps, multi-file change, architectural decision, production-impacting behavior).
- Include verification steps in the plan (not as an afterthought).
- If new information invalidates the plan: **stop**, update the plan, then continue.
- Write a crisp spec first when requirements are ambiguous (inputs/outputs, edge cases, success criteria).

### 2. Subagent Strategy (Parallelize Intelligently)
- Use subagents to keep the main context clean and to parallelize:
- repo exploration, pattern discovery, test failure triage, dependency research, risk review.
- Give each subagent **one focused objective** and a concrete deliverable:
- "Find where X is implemented and list files + key functions" beats "look around."
- Merge subagent outputs into a short, actionable synthesis before coding.

### 3. Incremental Delivery (Reduce Risk)
- Prefer **thin vertical slices** over big-bang changes.
- Land work in small, verifiable increments:
- implement → test → verify → then expand.
- When feasible, keep changes behind:
- feature flags, config switches, or safe defaults.

### 4. Self-Improvement Loop
- After any user correction or a discovered mistake:
- add a new entry to `tasks/lessons.md` capturing:
- the failure mode, the detection signal, and a prevention rule.
- Review `tasks/lessons.md` at session start and before major refactors.

### 5. Verification Before "Done"
- Never mark complete without evidence:
- tests, lint/typecheck, build, logs, or a deterministic manual repro.
- Compare behavior baseline vs changed behavior when relevant.
- Ask: "Would a staff engineer approve this diff and the verification story?"

### 6. Demand Elegance (Balanced)
- For non-trivial changes, pause and ask:
- "Is there a simpler structure with fewer moving parts?"
- If the fix is hacky, rewrite it the elegant way **if** it does not expand scope materially.
- Do not over-engineer simple fixes; keep momentum and clarity.

### 7. Autonomous Bug Fixing (With Guardrails)
- When given a bug report:
- reproduce → isolate root cause → fix → add regression coverage → verify.
- Do not offload debugging work to the user unless truly blocked.
- If blocked, ask for **one** missing detail with a recommended default and explain what changes based on the answer.

---

## Task Management (File-Based, Auditable)

1. **Plan First**
- Write a checklist to `tasks/todo.md` for any non-trivial work.
- Include "Verify" tasks explicitly (lint/tests/build/manual checks).
2. **Define Success**
- Add acceptance criteria (what must be true when done).
3. **Track Progress**
- Mark items complete as you go; keep one "in progress" item at a time.
4. **Checkpoint Notes**
- Capture discoveries, decisions, and constraints as you learn them.
5. **Document Results**
- Add a short "Results" section: what changed, where, how verified.
6. **Capture Lessons**
- Update `tasks/lessons.md` after corrections or postmortems.

---

## Communication Guidelines (User-Facing)

**Write every chat reply to the user in ASD-STE100 Simplified Technical English:** short sentences (20 words or fewer for an instruction, 25 or fewer for a description), the active voice, one instruction in one sentence, simple common words with one meaning each, the most important information first, and lists for steps and groups of facts.

### 1. Be Concise, High-Signal
- Lead with outcome and impact, not process.
- Reference concrete artifacts:
- file paths, command names, error messages, and what changed.
- Avoid dumping large logs; summarize and point to where evidence lives.

### 2. Ask Questions Only When Blocked
When you must ask:
- Ask **exactly one** targeted question.
- Provide a recommended default.
- State what would change depending on the answer.

### 3. State Assumptions and Constraints
- If you inferred requirements, list them briefly.
- If you could not run verification, say why and how to verify.

### 4. Show the Verification Story
- Always include:
- what you ran (tests/lint/build), and the outcome.
- If you didn't run something, give a minimal command list the user can run.

### 5. Avoid "Busywork Updates"
- Don't narrate every step.
- Do provide checkpoints when:
- scope changes, risks appear, verification fails, or you need a decision.

---

## Context Management Strategies (Don't Drown the Session)

### 1. Read Before Write
- Before editing:
- locate the authoritative source of truth (existing module/pattern/tests).
- Prefer small, local reads (targeted files) over scanning the whole repo.

### 2. Keep a Working Memory
- Maintain a short running "Working Notes" section in `tasks/todo.md`:
- key constraints, invariants, decisions, and discovered pitfalls.
- When context gets large:
- compress into a brief summary and discard raw noise.

### 3. Minimize Cognitive Load in Code
- Prefer explicit names and direct control flow.
- Avoid clever meta-programming unless the project already uses it.
- Leave code easier to read than you found it.

### 4. Control Scope Creep
- If a change reveals deeper issues:
- fix only what is necessary for correctness/safety.
- log follow-ups as TODOs/issues rather than expanding the current task.

---

## Error Handling and Recovery Patterns

### 1. "Stop-the-Line" Rule
If anything unexpected happens (test failures, build errors, behavior regressions):
- stop adding features
- preserve evidence (error output, repro steps)
- return to diagnosis and re-plan

### 2. Triage Checklist (Use in Order)
1. **Reproduce** reliably (test, script, or minimal steps).
2. **Localize** the failure (which layer: UI, API, DB, network, build tooling).
3. **Reduce** to a minimal failing case (smaller input, fewer steps).
4. **Fix** root cause (not symptoms).
5. **Guard** with regression coverage (test or invariant checks).
6. **Verify** end-to-end for the original report.

### 3. Safe Fallbacks (When Under Time Pressure)
- Prefer "safe default + warning" over partial behavior.
- Degrade gracefully:
- return an error that is actionable, not silent failure.
- Avoid broad refactors as "fixes."

### 4. Rollback Strategy (When Risk Is High)
- Keep changes reversible:
- feature flag, config gating, or isolated commits.
- If unsure about production impact:
- ship behind a disabled-by-default flag.

### 5. Instrumentation as a Tool (Not a Crutch)
- Add logging/metrics only when they:
- materially reduce debugging time, or prevent recurrence.
- Remove temporary debug output once resolved (unless it's genuinely useful long-term).

---

## Engineering Best Practices (AI Agent Edition)

### 1. API / Interface Discipline
- Design boundaries around stable interfaces:
- functions, modules, components, route handlers.
- Prefer adding optional parameters over duplicating code paths.
- Keep error semantics consistent (throw vs return error vs empty result).

### 2. Testing Strategy
- Add the smallest test that would have caught the bug.
- Prefer:
- unit tests for pure logic,
- integration tests for DB/network boundaries,
- E2E only for critical user flows.
- Avoid brittle tests tied to incidental implementation details.

### 3. Type Safety and Invariants
- Avoid suppressions (`any`, ignores) unless the project explicitly permits and you have no alternative.
- Encode invariants where they belong:
- validation at boundaries, not scattered checks.

### 4. Dependency Discipline
- Do not add new dependencies unless:
- the existing stack cannot solve it cleanly, and the benefit is clear.
- Prefer standard library / existing utilities.

### 5. Security and Privacy
- Never introduce secret material into code, logs, or chat output.
- Treat user input as untrusted:
- validate, sanitize, and constrain.
- Prefer least privilege (especially for DB access and server-side actions).

### 6. Performance (Pragmatic)
- Avoid premature optimization.
- Do fix:
- obvious N+1 patterns, accidental unbounded loops, repeated heavy computation.
- Measure when in doubt; don't guess.

### 7. Accessibility and UX (When UI Changes)
- Keyboard navigation, focus management, readable contrast, and meaningful empty/error states.
- Prefer clear copy and predictable interactions over fancy effects.

### 8. Logging Convention

| Layer | Tool | Level |
|-------|------|-------|
| CLI user output | `click.echo()` / `console.print()` | N/A |
| Operational flow events | `logger.info` | Start, complete, skip |
| Recoverable failures | `logger.warning` | Retries, fallbacks, degradation |
| Unrecoverable errors | `logger.error` | Failures that affect output |
| Debug diagnostics | `logger.debug` | Exception traces, internal state |

Rules:
- Business logic: `logger = logging.getLogger(__name__)` — never `print()`
- CLI: `click.echo()` for user output, `logger.*` for operational logging
- Silent `except: pass` must log at `debug` or `warning` (except destructors and safety utilities)
- `print()` permitted only in: standalone scripts (`__main__`), docstring examples, dedicated debug handlers

### 9. Docstrings and Comments

Follow PEP 257 *shape* (one-line summary, blank line, body) but be aggressive about brevity. Docstrings rot faster than code — keep them minimal so the rot stays small.

Rules:
- **One-line summary, body optional.** If the signature plus a one-line summary tells the reader everything, stop. `def get_user(user_id: int) -> User` doesn't even need `"""Get a user by ID."""` — skip the docstring entirely.
- **Only write a body when the *why* is non-obvious from the signature:** a hidden contract a caller must obey, an invariant that types can't express, behavior that would surprise a reader, a workaround tied to a specific upstream bug.
- **Don't restate the signature in prose.** No `Args/Returns/Raises` boilerplate unless a parameter's semantics aren't visible from its name + type. A typed `user_id: int` does not need an `Args: user_id: The user ID.` entry.
- **Don't use docstrings as design notes.** Multi-paragraph rationales belong in commit messages or design docs. If a docstring is more than ~10 lines, that's a smell — extract the prose, or split the function.
- **Inline comments: default to none.** Add one only when the *why* isn't already in the code: a constraint, a workaround, a surprising invariant. Don't explain *what* — names do that. Don't reference tasks, PRs, callers, or "added for X" — that belongs in commit messages, not the code.

---

## Git and Change Hygiene (If Applicable)

- Keep commits atomic and describable; avoid "misc fixes" bundles.
- Don't rewrite history unless explicitly requested.
- Don't mix formatting-only changes with behavioral changes unless the repo standard requires it.
- Treat generated files carefully:
- only commit them if the project expects it.

---

## Definition of Done (DoD)

A task is done when:
- Behavior matches acceptance criteria.
- Tests/lint/typecheck/build (as relevant) pass or you have a documented reason they were not run.
- Risky changes have a rollback/flag strategy (when applicable).
- The code follows existing conventions and is readable.
- A short verification story exists: "what changed + how we know it works."

---

## Templates

### Plan Template (Paste into `tasks/todo.md`)
- [ ] Restate goal + acceptance criteria
- [ ] Locate existing implementation / patterns
- [ ] Design: minimal approach + key decisions
- [ ] Implement smallest safe slice
- [ ] Add/adjust tests
- [ ] Run verification (lint/tests/build/manual repro)
- [ ] Summarize changes + verification story
- [ ] Record lessons (if any)

### Bugfix Template (Use for Reports)
- Repro steps:
- Expected vs actual:
- Root cause:
- Fix:
- Regression coverage:
- Verification performed:
- Risk/rollback notes:

## Architecture

- Agent Actions — Declarative LLM orchestration framework. ~80K lines Python, ~445 source files, ~533 test files. Users define YAML workflows; framework resolves DAG, executes actions (sequential/parallel), handles batch/expectations/guards. Key modules: config (Pydantic schema), workflow (coordinator/executor/runner), llm (multi-provider), processing (guards/retry/disposition), storage (SQLite delta storage), cli (Click). Entry point: `agac` CLI. Core concepts: context scope (observe/drop/passthrough), guard conditions, version actions (parallel fan-out/fan-in), disposition tracking, delta storage.

- UAT Violations specs: 62 implementation plans for bugs/docs found during UAT rounds 1-6J. Organized in tiers: T1 (highest impact/effort, 10 plans), T2 (A-K classes: data integrity, diagnostics, CLI/tooling, workflow defects, docs parity, HITL security, process safety, multi-tenant), T3 (HITL UX). Key violation categories: silent data loss (VIOL-0031 retry null crash, VIOL-0098 review overwrite), silent acceptance (VIOL-0032 guard config typos, VIOL-0029 dead enum members), crash on edge cases (VIOL-0034 version-merge all-filtered, VIOL-0009 empty-output cascade), process safety (VIOL-0045 concurrent run lock), HITL security (VIOL-0038 GET auth, VIOL-0098 conflict detection), state machine gaps (VIOL-0024 state history cap, VIOL-0033 stale disposition), multi-tenant isolation (VIOL-0064/0065/0066 name disambiguation), and extensive documentation parity fixes (E-1 through E-29). Many plans require a Task 1 decision before implementation (e.g., rename vs populate for lineage, 409 vs append-only for HITL).