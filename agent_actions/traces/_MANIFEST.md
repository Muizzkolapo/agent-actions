# Traces Manifest

The engine that reads prompt traces: a query as plain data, and the port every trace store implements. It imports nothing else from agac.

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `query.py` | Module | `TraceQuery`: the filters of `agac traces` as a frozen dataclass (`action`, `record`, `vendor`, `model`, `run_mode`, `run`, the answer and prompt length bounds, `grep`, `grep_in`, `answer`). `problems()` names what contradicts itself (blank values included), `has_filter()`, `matches_content()` applies `--grep` (any case) and the answer filter to the decoded text, `describe()` writes the filters as options for a message. `searchable_text` decodes a JSON field and drops its keys; `answer_state` is `unanswered` (no response recorded), `empty` (no words, such as `[{}]`) or `answered`. `ALL_RUNS`, `GREP_FIELDS`. | - |
| `TraceQuery` | Class | The traces to read; `None` means any. | - |
| `store.py` | Module | `TraceStore`, the port: `capabilities`, `traces(query)` (oldest first, text plain), `runs(action)` (newest first). `read_traces` applies `--grep` and the answer filter in Python when the store lacks `TEXT_SEARCH`. `UnknownRunError` names the runs that do have traces, or the runs an ambiguous suffix matched. | - |
| `TraceStore` | Protocol | Where traces live; the adapter owns how they are stored. | - |
| `read_traces` | Function | The traces a query selects, through any store. | - |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|

This package reads no project file. The adapter (`storage/backends/sqlite/trace_store.py`) reads `agent_io/store/{workflow}.db`.

## Dependencies

| Module | Direction | Description |
|--------|-----------|-------------|
| `cli` | inbound | `agac traces` builds a `TraceQuery` and reads through `read_traces` |
| `storage.backends.sqlite` | inbound | `SQLiteTraceStore` implements `TraceStore`; `SQLiteBackend.trace_store()` hands it out |

## Notes

- The rules that keep this package easy to move or change are in [ARCHITECTURE.md](ARCHITECTURE.md). `tests/unit/traces/test_the_trace_engine_imports_only_itself.py` checks the import rule.
