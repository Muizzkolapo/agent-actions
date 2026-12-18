---
title: Stability Policy
description: Which changes come only in a major release, how long a deprecated key or flag keeps working, and what the policy does not cover
sidebar_position: 11
---

# Stability Policy

Agent Actions is in beta, and it is stable within a major version. An upgrade in the same major version, for example from 5.0.0 to 5.3.0, does not break a workflow, a script or a tool that uses only the documented interfaces. A change that can break them comes only in a major release, for example 6.0.0. This page lists the interfaces that the policy covers, the rules for a deprecated key or flag, and the parts that the policy does not cover.

## Version Numbers

Agent Actions uses semantic versioning. A version number has three parts: `MAJOR.MINOR.PATCH`.

| Release | Example | What the release can contain |
|---------|---------|------------------------------|
| Major | 5.3.0 to 6.0.0 | A breaking change to a [covered interface](#covered-interfaces). The [changelog](https://github.com/Muizzkolapo/agent-actions/blob/main/CHANGELOG.md) lists each breaking change under **Breaking Change** and tells you what to change |
| Minor | 5.0.0 to 5.1.0 | A new feature: a new command, flag, key, MCP tool or JSON key. A [deprecation](#deprecation). A workflow, a script and a tool that worked with the earlier release still work |
| Patch | 5.0.0 to 5.0.1 | Bug fixes, security fixes and internal changes |

Each changelog entry has a kind, and the kind sets the release. An entry of the kind `Breaking Change` makes the next release a major release. An entry of the kind `Enhancement or New Feature` makes it a minor release, or a major release. The kinds `Bug Fix`, `Security` and `Under the Hood` need a patch release only.

## Covered Interfaces {/* #covered-interfaces */}

A change to one of these interfaces that can break the current use of the interface comes only in a major release:

| Interface | Breaking change (major release only) | Not a breaking change |
|-----------|--------------------------------------|-----------------------|
| Workflow and project YAML: `agent_config/{workflow}.yml`, `agent_actions.yml`, the schema files, `sandbox.yml` and `sandbox_expected.yml` | Remove or rename a key. Change the meaning or the default value of a key. Refuse a value that an earlier release accepted. For example, 4.0.0 refused the retired keys as unknown keys | Add an optional key. Accept a new value |
| CLI commands and flags, with their short forms | Remove or rename a command, a flag or a short form. Change what a flag does, or its default value. For example, 5.0.0 removed `-a` for the workflow | Add a command, a flag or a short form |
| [Exit codes](./cli/run.md#exit-codes) | Change the exit code of a result, or the meaning of an exit code. For example, 4.0.0 made a paused run exit `4`, not `0` | Add an exit code for a result that no earlier release had |
| [The store](./data-io/output-format.md) `agent_io/store/{workflow}.db` | A new [storage format](./data-io/index.md#storage-format): the new release refuses a store that an earlier release wrote, and you must remove the store. Remove or rename a table or a column that the docs describe | A change that keeps the storage format and the documented tables and columns |
| The output records and the [runtime files](./execution/artifacts.md) that the docs describe | Remove or rename a documented field. Change the meaning of a field | Add a field |
| The `--json` output of a command, and the event codes in `events.json` | Remove or rename a key or a code. Change the meaning of a key or a code | Add a key or a code |
| The [tool `data` shape](./tools/index.md): the input that a tool function receives, and the output that it returns | Remove or rename a key that a tool receives. Change how the input is nested, or the output that a tool must return | Add a key to the input |
| The Python names that a tool script imports: the names in `agent_actions.__all__` (`udf_tool`, `FileUDFResult`, `expectation_check`, `compare_metric`, `is_sandbox_run`), and the import paths that the docs show | Remove or rename a name or an import path. Change the parameters of a name in a way that breaks a call | Add a name. Add an optional parameter |
| Environment variables, for example `AGAC_RECORD_LIMIT` | Remove or rename a variable. Change its meaning. For example, 2.0.0 renamed `AGAC_MAX_RECORDS` | Add a variable |
| The [`agac` MCP tools](./cli/mcp.md) | Remove or rename a tool or an argument. Change the meaning of an argument | Add a tool or an optional argument |
| The commands and scripts that the bundled [skills](../guides/skills/index.md) document, for example `reset_workflow.py --full` | Remove or rename a command, a script or a flag of a script | Add a command or a script. Change the text of a skill |

A bug fix can change a behavior that is not the documented behavior. If a workflow or a script uses such a behavior, a patch release can break it. The changelog lists each fix of this type under **Bug Fix**.

A security fix can break a covered interface in a minor or a patch release, but only when no compatible fix is possible. The changelog lists the fix under **Security** and tells you what to change.

## Deprecation {/* #deprecation */}

A deprecated key, flag or command keeps working for a period before a major release removes it. Thus you can change your workflows and scripts before the removal. These rules apply to the covered interfaces:

1. A minor release can deprecate a key, a flag, a command, an environment variable or an MCP tool argument. The deprecated form keeps working as before.
2. Each time that you use the deprecated form, Agent Actions writes a warning to stderr. The warning names the deprecated form and the replacement. For a workflow key, the warning occurs when the workflow loads, and `agac inspect` also shows it.
3. The deprecated form keeps working in the release that deprecates it, and in at least the next two minor releases. For example, a flag that 5.1.0 deprecates works in 5.1, 5.2 and 5.3. The first release that can remove it is the next major release after 5.3.0.
4. Only a major release can remove a deprecated form. The changelog lists the deprecation in the minor release, and the removal under **Breaking Change**.
5. After the removal, Agent Actions refuses the removed form. A removed workflow key stops the load as an unknown key. A removed flag is a usage error, with exit code `2`.

This is an example of a deprecation warning that Agent Actions wrote, for `-a` in `agac traces`:

```text
Warning: -a is deprecated in 'agac traces', where it names the action, and will name the workflow as it does in the other commands. Type -A or --action for the action, and -w or --workflow for the workflow.
```

After 5.0.0 removed `-a`, each command refuses it, and the error names the replacement:

```text
Error: No such option: -a
-a was removed: pass the workflow as -w or --workflow.
```

:::note
Before this policy, a major release removed some keys and flags with no deprecation period. The deprecation rules apply to the deprecations that come after this policy.
:::

## Not Covered {/* #not-covered */}

The policy does not cover these parts. A minor or a patch release can change them:

- **Internal Python modules.** A module or a name that is not in `agent_actions.__all__`, and that the docs do not show in an import, is internal. For example, `agent_actions.workflow` and `agent_actions.storage` are internal. The constants on the [Internal Defaults](./architecture/internal-defaults.md) page are also internal.
- **Text for people.** The words of a message, a log line, a table, a progress line or the help text. A script must read the exit code or the `--json` output, not the text.
- **Generated files that the docs do not describe.** For example, the knowledge indexes in `.agac/knowledge/` and the retrieve indexes in `agent_io/retrieve/`. Agent Actions builds these files again when it needs them.
- **Anything that the docs do not describe.** A behavior that you find in the code, but not in the docs, can change in any release.
- **Experimental features.** A feature is experimental only when its docs page says so, in a CAUTION at the top of the page or of its section. An experimental feature can change, or be removed, in a minor release. The changelog lists each change to it.
- **The behavior of the providers.** The models, the prices, the limits and the API rules of each LLM provider belong to the provider. For example, the [prompt caching rules](./prompts/prompt-caching.md) of Anthropic can change.

At this time, no feature is marked experimental. Some options are planned but not available: the `vector` index of a knowledge base, and the `key` method on the records of an action. The load refuses them. See [Knowledge Bases and Retrieval](../guides/knowledge.md#limits-of-keyword-search).

## See Also

- [Changelog](https://github.com/Muizzkolapo/agent-actions/blob/main/CHANGELOG.md): The changes in each release, with the breaking changes first
- [Exit Codes](./cli/run.md#exit-codes): The exit codes of `agac run` and `agac retry`
- [Storage Format](./data-io/index.md#storage-format): The rule for a store of a different format
- [mcp Command](./cli/mcp.md): The `agac` MCP tools
