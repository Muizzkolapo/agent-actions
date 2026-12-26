---
title: agac-operations
description: The skill that teaches an AI assistant to run large agent-actions workflows safely, recover them without paying twice, and check their output counts
sidebar_position: 4
---

# agac-operations

`agac-operations` teaches an AI coding assistant to run a large workflow safely. It also teaches the assistant to find a run that ends with no error but with bad output. Use it when a workflow runs over hundreds or thousands of records, runs for hours, or costs real money. `agac-agent-skills` tells the assistant how to build a workflow. This skill tells it how to run, recover and check the workflow.

## When the Assistant Uses It

The assistant loads this skill when a request is about:

- batch or online mode (`run_mode`), resume after a crash, `--rerun`, `retry --all` and `--wait`
- exit codes, `agac usage`, `agac dispositions --json` and cost
- API keys and vendor settings: which key or setting an action sends, and where it comes from
- memory, context window limits and inputs that are too large
- a sandbox rehearsal
- "the run succeeded but the output is wrong or too small"

## What It Teaches

**Seven rules:**

1. Check the output, not only the exit code. A run can exit 0 and keep a small part of its records.
2. Test the run mode that the full run uses. A small online test does not predict a batch run.
3. Edit the staging input of a workflow that can resume only on purpose. `--fresh` discards all output.
4. Never change the agent-actions code that a live run imports.
5. Keep paid output: use `--rerun <action>`, and `--where` or `--records` to select records.
6. Read each preflight warning before you pay. A wrong key or setting is wrong for every record.
7. Rehearse a large run offline first: `agac run --sandbox --scenario chaos --wait`.

**The commands** to run, wait, rerun, retry, refresh a database source, export, tune a prompt, and read status, dispositions and usage.

**The exit codes** of `agac run` and `agac retry`, and what to do after each one.

**Batch or online.** When to choose each mode, and how `llm_judge` calls follow the mode of the action.

**Keys and vendor settings.** Where a key or a setting can be written and which one wins, how `agac inspect action` shows it, what each preflight warning means, how `seed` helps to compare two runs, how to choose a `reasoning` level by its cost and its answers, and what not to change while a batch is out.

**Resume and recovery.** How a run resumes after a crash, and how to recover a bad action without paying again for the actions before it.

**The health check** (`scripts/run_health.py`), which stops a run loop when an action keeps far less usable output than normal.

**An offline rehearsal** with the `chaos` preset, and the settings that a `chaos` run needs to complete.

**Scale limits.** The context window, memory, disk and rate limits, and how to split an input that is too large.

**Reading what happened.** Which command answers each question about a run, among them the trace filters that find empty answers, calls with no response, and answers that hold a phrase, how to read an earlier run by its label, and how to compare two runs with `--diff`.

**The MCP server.** Which MCP tool replaces each command, and how the server differs from the shell.

**Gotchas.** An exit code 0 with incomplete output, a health check that reads only counts, the old counts of an action that `--rerun` reset, `--fresh` over an open batch, a database source that reads its query once, and what a sandbox run cannot tell you: it sends no key and no request setting.

## Files in the Skill

| File | What it holds |
|------|---------------|
| `SKILL.md` | The rules, the commands, the exit codes (0, 1, 2, 3, 4, 5, 75 and 130), batch or online, keys and vendor settings, resume, the health check, the offline rehearsal, scale limits, reading a run, the MCP tools and gotchas |
| `references/recovery.md` | Recovery without paying twice: the decision, the recovery tool action with `--rerun`, the checks before you run again, a stop in the middle of a run, and an offline rehearsal of a recovery |
| `scripts/run_health.py` | Reports each finished action whose share of bad records is above a limit |

## The Health Check

`run_health.py` reads `agac dispositions --json` and `agent_io/.agent_status.json`. It needs only the Python standard library.

```bash
python3 .claude/skills/agac-operations/scripts/run_health.py -w <workflow>
python3 .claude/skills/agac-operations/scripts/run_health.py -w <workflow> --max-bad 0.2 --min-records 20
python3 .claude/skills/agac-operations/scripts/run_health.py -w <workflow> --counts counts.json
python3 .claude/skills/agac-operations/scripts/run_health.py -w <workflow> --sandbox
```

| Option | Meaning |
|--------|---------|
| `-w`, `--workflow` | The workflow (required) |
| `--max-bad` | The highest share of bad records that an action may keep (default 0.2) |
| `--min-records` | An action needs at least this many checked records before the script judges it (default 20) |
| `--counts` | Read a saved `agac dispositions --json` report, not the store |
| `--sandbox` | Read the output of sandbox runs |

- A bad record has the disposition `failed`, `failed_checks` or `exhausted`.
- The script checks only actions that the status file marks `completed` or `completed_with_failures`.
- Exit code 0: no action is above the limit. 1: at least one action is above the limit. 2: the script cannot read the counts or the status file.

Calibrate `--max-bad` on a good run of your own workflow. An action that filters many records on purpose needs a higher limit. The script reads counts, not the content of the output.

## Example Requests

- "Run the full workflow in batch mode, and tell me if any action lost records."
- "`classify` gave bad output. Fix it without paying again for `extract`."
- "Rehearse this run offline with faults before I pay for it."
- "Why did the run exit 3?"
- "Which records got an empty answer, and from which model?"
- "I changed the prompt of `classify`. What changed in its answers?"

## Where the Facts Live in the Docs

- [run](../../reference/cli/run.md), [retry](../../reference/cli/retry.md), [dispositions](../../reference/cli/dispositions.md), [usage](../../reference/cli/usage.md) and [tune](../../reference/cli/tune.md)
- [Run Modes](../../reference/execution/run-modes.md) and [Batch Recovery](../../reference/execution/batch-recovery.md)
- [Context Handling](../../reference/execution/context-handling.md) and [Chunking](../../reference/data-io/chunking.md)
- [Sandbox](../sandbox.md) and [mcp Command](../../reference/cli/mcp.md)

## Related Skills

- [`agac-agent-skills`](./agac-agent-skills.md): build the workflow, and the full sandbox scenario format
- [`agac-expectations`](./agac-expectations.md): the rules whose failures the health check counts
