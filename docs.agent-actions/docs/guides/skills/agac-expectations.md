---
title: agac-expectations
description: The skill that teaches an AI assistant to declare output-quality rules with expect blocks, and to calibrate them before they may block records
sidebar_position: 5
---

# agac-expectations

`agac-expectations` teaches an AI coding assistant to declare output-quality rules with `expect:` blocks. It also teaches the assistant to calibrate a rule before the rule may block records. A schema says what shape an output has. An expectation says what makes the output good enough.

## When the Assistant Uses It

The assistant loads this skill when a request is about:

- `expect`, expectations, `llm_judge`, `votes`, `judge_budget` and `judge_mode`
- `repair` and `on_exhausted`
- rule types such as `accepted_values`, `matches_regex`, `word_count_between` and `no_forbidden_phrases`
- `overall_pass` and verdicts
- "how do I check that the model produced something good"
- `agac tune`, which scores a prompt with the rules

## What It Teaches

**Five rules:**

1. Put the arguments of a rule type under `params:`.
2. Use a code rule when code can decide. An `llm_judge` costs one model call for each vote, each record and each repair round.
3. Give a missing or empty field its own `not_null` rule.
4. Calibrate before a rule may block: run it with `severity: warn` on known-good outputs first.
5. Count the cost of repair. `judge_budget` caps the judged values of an action.

**The shape of an `expect:` block,** and the three places where rules can be: on the action, in the schema file and in a named suite.

**The rule types,** their required `params` and what each checks. It also covers `row_condition`, which decides if a rule applies to a record.

**The judge:** `votes`, `context:`, `judge_mode`, and how to write a rule that a careful reader can check.

**Severity and the verdict:** what `error`, `warn` and `info` do, and how to read the verdict on a record.

**When repair rounds are used up,** and how to test the repair loop offline with a scenario that breaks rules.

**The rules as a tuning score:** `agac tune` keeps a rewritten prompt only if the action's `error` rules pass more often on held-back records. So calibrate the rules first, score a free-text field with an `llm_judge` rule, and write each `hint` as the fix, because the tuner reads the hints.

**When not to use an expectation:** a comparison of two groups, a rule across records, and a judge that must not see part of the record. For a rule across records, it points to the shipped check tools (`agac.check_distinct`, `agac.check_distribution` and `agac.check_length_spread`).

**Gotchas,** for example `repair: auto` on a tool action and `repair` at `granularity: file`.

## Files in the Skill

| File | What it holds |
|------|---------------|
| `SKILL.md` | The rules, the shape, the rule types, the judge, severity and the verdict, used-up repair rounds, an offline test, the rules as a tuning score, when not to use an expectation, and gotchas |
| `references/calibration.md` | Calibrate a rule: collect known-good outputs, run the rule in warn mode, read the votes, let it block only then, and keep the samples |

This skill has no scripts.

## Example Requests

- "Add a rule that the summary states only facts that are in the ticket, and calibrate it."
- "Why did `priority_is_known` fail on these records?"
- "Make the run repair an answer that is too long, at most two times."
- "This judge rule fails good outputs. Fix it."

## Where the Facts Live in the Docs

- [Expectations](../../reference/validation/expectations.md)
- [expect Command](../../reference/cli/expect.md)
- [Sandbox](../sandbox.md), to test the repair loop offline
- [Check Tools](../../reference/tools/index.md#check-tools), for a rule across records
- [Prompt Tuning](../prompt-tuning.md), which scores a prompt with the rules

## Related Skills

- [`agac-agent-skills`](./agac-agent-skills.md): the workflow that the rules check
- [`agac-workflow-design`](./agac-workflow-design.md): blind verification, when the judge must not see the reference
- [`agac-operations`](./agac-operations.md): the health check counts the records that failed their checks
