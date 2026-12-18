---
title: Use agac from Your AI Coding Tool
description: Install the agac skills and the agac MCP server in Claude Code, OpenAI Codex and Cursor
sidebar_position: 8
---

# Use agac from Your AI Coding Tool

agent-actions gives an AI coding tool two parts:

| Part | What it does | Where it is |
|------|--------------|-------------|
| The [skills](./skills/index.md) | Teach the assistant how to design, build, run and check workflows | `agac skills install`, or the Claude Code plugin |
| The [MCP server](../reference/cli/mcp.md) | Gives the assistant tools that validate, run, retry and read workflows | `agac mcp` |

Install the skills and the server together. The skills tell the assistant what to build and what to check. The server runs the checks.

## Before You Start

1. Install agent-actions. The `agac` command must be on your `PATH`:

   ```bash
   uv pip install agent-actions
   agac --version
   ```

2. Open a terminal in the project root, the folder that holds `agent_actions.yml`.

If `agac` is in a virtual environment, give the full path of the command in each MCP configuration on this page, for example `/path/to/your/project/.venv/bin/agac`.

## The Server Is Safe by Default

- Each run and each retry of the server is a [sandbox run](./sandbox.md). A sandbox run calls no model, needs no API key and keeps its output apart from real output.
- The server refuses a real run, a real retry and an export.
- To permit them, add `--allow-real-runs` to the arguments of the server. A real run calls models and costs money.

The tools that read output can always read the output of real runs. A read changes nothing. See [Safety](../reference/cli/mcp.md#safety).

## Claude Code

Use one of the two options. Do not use the two options together, because then the assistant has two copies of each skill.

### Option A: The Plugin

The `agac` plugin holds the four skills and the MCP server. Run this command one time in the project root:

```bash
claude plugin install agac --marketplace Muizzkolapo/agent-actions --scope project
```

The command adds the `agent-actions` marketplace and installs the plugin. It needs Claude Code 2.1.275 or later. On an earlier version, use the two commands in the session that follow. `--scope project` enables the plugin in this project only. The server serves the project in which Claude Code starts (`${CLAUDE_PROJECT_DIR}`). If no `agent_actions.yml` is in that folder or in a folder above it, the server does not start. Thus do not install the plugin for all your projects.

You can also install the plugin in a Claude Code session:

```text
/plugin marketplace add Muizzkolapo/agent-actions
/plugin install agac@agent-actions
```

The plugin names each skill with the prefix `agac:`, for example `agac:agac-workflow-design`. The plugin server has no `--allow-real-runs`, so it runs sandbox runs only. To permit real runs, use option B and add `--allow-real-runs` to the server command.

The marketplace reads the plugin from the head of the default branch (`main`), not from a release tag. Thus a new install gets the skills as they are on `main`, which can be newer than the release that the plugin version names. The plugin version is the agent-actions version of the last release. An installed plugin updates only when its version changes, that is, at the next release. To get a new version, run these commands, then start Claude Code again:

```bash
claude plugin marketplace update agent-actions
claude plugin update agac@agent-actions
```

### Option B: The Skills and the Server, One at a Time

Run these commands in the project root:

```bash
agac skills install --claude    # copies the skills to .claude/skills/
claude mcp add agac -- agac mcp
```

To permit real runs, register the server with `claude mcp add agac -- agac mcp --allow-real-runs`.

After you upgrade agent-actions, run `agac skills install --claude --force` to replace the installed skills.

## OpenAI Codex

1. Install the skills. Run this command in the project root:

   ```bash
   agac skills install --codex     # copies the skills to .codex/skills/
   ```

2. Register the server. Give the full path of the project:

   ```bash
   codex mcp add agac -- agac mcp --project /path/to/your/project
   ```

   Or add this entry to the Codex configuration file `~/.codex/config.toml`:

   ```toml
   [mcp_servers.agac]
   command = "agac"
   args = ["mcp", "--project", "/path/to/your/project"]
   ```

To permit real runs, add `--allow-real-runs` to the arguments. After you upgrade agent-actions, run `agac skills install --codex --force`.

## Cursor

Cursor reads MCP servers from a JSON file: `.cursor/mcp.json` in the project, or `~/.cursor/mcp.json` for all your projects. Add this entry:

```json
{
  "mcpServers": {
    "agac": {
      "command": "agac",
      "args": ["mcp", "--project", "/path/to/your/project"]
    }
  }
}
```

To permit real runs, add `"--allow-real-runs"` to `args`.

`agac skills install` has no option for Cursor. The server gives each client the skill guides as [resources](../reference/cli/mcp.md#resources) (`agac://skills/...`), so Cursor can read them through the server.

## Other MCP Clients

The repository holds a `server.json` file for the official MCP Registry. The file describes the server as the PyPI package `agent-actions`, started with the `mcp` argument on standard input and output. A client that installs servers from the registry starts it with this command:

```bash
uvx agent-actions mcp --project /path/to/your/project
```

`agent-actions` is a second name of the `agac` command, so `uvx` finds the command in the package.

For a client that reads a JSON configuration file, use the entry in [Cursor](#cursor).

## See Also

- [mcp Command](../reference/cli/mcp.md): the tools, the options and the resources of the server
- [AI Assistant Skills](./skills/index.md): what each skill teaches
- [skills Command](../reference/cli/skills.md)
