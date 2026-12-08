---
title: agac-blind-verification
description: The skill that teaches an AI assistant to check model outputs with independent verifiers that never see the reference
sidebar_position: 6
---

# agac-blind-verification

`agac-blind-verification` teaches an AI coding assistant to check model outputs with independent verifiers that never see the reference. A verifier that can see the reference agrees with it. A verifier that sees ids or an order that reveal the reference finds it without reading the source. Blind verification removes both leaks.

Use it for extraction QA (does the extracted total match the invoice?), data labelling, grading checks and fact checks.

## When the Assistant Uses It

The assistant loads this skill when a request is about:

- blind verification, independent verifiers, majority vote, consensus and verifier agreement
- display ids and a hidden reference
- label checks, extraction QA, grading checks and fact checks
- correlated verifier errors, or "the verifiers agree but the output is still wrong"

## What It Teaches

**The terms:** item, source, output, reference, candidate, verifier, blind view and comparison tool. Each term has one meaning in the skill.

**Five rules:**

1. Verifiers never see the reference.
2. Ids in the blind view must not reveal the reference.
3. The comparison is code: a tool compares the outputs with the reference.
4. Decide the vote rule before you look at the results.
5. Treat agreement as evidence, not proof.

**The pattern, with YAML and Python.** A tool builds the blind view. Three verifier actions choose from the source alone. A comparison tool maps the chosen display ids back and compares them with the reference.

**How to build the blind view:** a seeded shuffle, display ids in the shuffled order, and a prompt that says the ids are arbitrary labels.

**When an `llm_judge` expectation is enough,** and when you need blind verification.

**Gotchas:** a leak through the view text, a wildcard `observe` that shows the reference, and verifiers that share one blind spot.

## Files in the Skill

| File | What it holds |
|------|---------------|
| `SKILL.md` | The terms, the rules, the pattern, the blind view, when a judge rule is enough, and gotchas |
| `references/display-ids.md` | Why real ids leak, the fix, the verifier prompt, other leaks to remove, and how to check the view |
| `references/consensus.md` | How many verifiers to use, a vote rule that fits the bias of the prompt, correlated failures, ways to break the correlation, and how to use the result |

This skill has no scripts.

## Check the View Before a Full Run

Static checks do not find a leak in the view text. Read three rendered verifier prompts before a full run. A sandbox run renders them at no cost:

```bash
agac run -w <workflow> -u tools --sandbox
agac traces -w <workflow> -A verify_1 --sandbox
```

The offline mock answers the verifiers, so the vote counts of a sandbox run mean nothing.

## Example Requests

- "Check that each extracted invoice total matches the invoice, with three verifiers that do not see our answer."
- "Our verifiers agree with the label but the label is wrong. Why?"
- "Add a verifier on a second model."

## Where the Facts Live in the Docs

- [Context Scope](../../reference/context/context-scope.md)
- [Guards](../../reference/execution/guards.md)
- [Custom Tools](../custom-tools.md)
- [Expectations](../../reference/validation/expectations.md), for an `llm_judge` rule

## Related Skills

- [`agac-expectations`](./agac-expectations.md): a judge rule, when the judge needs no hidden reference
- [`agac-agent-skills`](./agac-agent-skills.md): the workflow, the tools and the sandbox
