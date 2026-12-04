# MCP Manifest

## Overview

A Model Context Protocol server for one project. An AI assistant starts `agac mcp`
and calls tools that each run one `agac` command. Standard library only.

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `server.py` | Module | `McpServer`: JSON-RPC 2.0 on standard input and output, one message a line. Answers `initialize` (the client's protocol version when known, else the newest) and `ping`; other methods come from `handle(method, handler)`. A notification gets no reply. A method registered `in_background` (`tools/call`) runs on one of `WORKERS` threads, so other requests are answered meanwhile; `notifications/cancelled` calls each `on_cancel` hook with the request id, and the cancelled request gets no reply; when input ends, each request that still runs is cancelled. `current_request` holds the id a handler answers. `RpcError(code, message)` is a handler's protocol error. | `json`, `threading`, `__version__` |
| `tools.py` | Module | The tools (`TOOLS`) and how each is run. `call_tool` checks the arguments against the tool's schema, refuses a real run, retry or export unless `Context.allow_real_runs` (`ToolRefused`), and runs one `agac` subprocess in the project root with options written `--name=value`. A scenario or expectations path must be a `sandbox*.yml` file of the project and `user_code` a project folder, outside `agent_io`. A list of record ids (one line each) is passed in a temporary file. A real run does not wait for a batch unless asked. `stop_call(request_id)` stops the command a call runs (terminate, then kill after `STOP_GRACE_SECONDS`). Output over `MAX_OUTPUT_CHARS` is cut; a JSON list of records is cut to `limit`. A run's exit codes 0, 3 and 4 are outcomes, not errors. `list_workflows` reads the project folder. `run_workflow` and `retry_workflow` take `label`. `traces` takes the filters of `agac traces` (`_TRACE_FILTERS`), `runs`, and `diff` (two runs, `minItems`/`maxItems` checked) with `stat`, `stats` (the metric table, with `margin` for the verdicts; one longer than `MAX_OUTPUT_CHARS` drops the metric details, then the lowest rows, `_fitted_stats`), `all` and `diff_context`, whose side is refused when it names a file (a saved run can only be read on the shell); a diff longer than `MAX_OUTPUT_CHARS` keeps its first whole pairs (`_fitted_diff`), so it stays valid JSON, and the run list is never cut; only `workflow` is required, and the lengths may be 0 (`LENGTH`). | `subprocess`, `cli.main` |
| `app.py` | Module | `build_server(context)`: registers `tools/list`, `tools/call`, `resources/list` and `resources/read`, and the instructions an assistant reads first. Resources are the files that define the project's workflows (`PROJECT_FILES`; a read matches its URI against those patterns and refuses a symlink) and the bundled skill guides. | `server`, `tools`, `skills/` |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `list_workflows()` | `agent_config/{workflow}.yml` | Reads | — |
| `build_server()` resources | `agent_actions.yml`, `agent_config/{workflow}.yml`, `prompt_store/*.md`, `schema/**/*.yml`, `tools/**/*.py`, `sandbox*.yml` | Reads | — |
| `call_tool()` | `agent_io/target/{action}/`, `agent_io/store/` | Reads and writes, through the `agac` command each tool runs | — |

## Dependencies

| Module | Direction | Description |
|--------|-----------|-------------|
| `cli` | inbound | `agac mcp` builds and serves the server |
| `cli` | outbound | Each tool runs `python -m agent_actions.cli.main` as a subprocess |
| `skills` | outbound | The bundled skill guides are served as resources |

## Notes

- Standard output carries only the protocol. A subprocess's output is captured and returned in the tool result.
- `.env` and stored data are never resources.
