# Traces Module Architecture

`agent_actions/traces/` reads prompt traces. A query is plain data, a store is a port, and the adapters live with their storage. Later parts (trace history, run diff, statistics) build on this package, so each piece must be easy to move or replace.

```
cli/traces.py ─────────────┐          (option parsing, printing)
tooling/mcp (traces tool) ─┤ runs agac traces
                           ▼
traces/query.py   TraceQuery           (what to read: plain data)
traces/store.py   TraceStore, read_traces, resolve_run
traces/diff.py    compare, summarize   (two runs of one action, on plain traces)
traces/saved_run.py  save_run, load_run (one run in a versioned file)
                           ▲ implements
storage/backends/sqlite/trace_store.py   SQLiteTraceStore (SQL, decompression),
                                         handed out by SQLiteBackend.trace_store()
```

## Rules

1. **Contracts are plain data.** `TraceQuery` is a frozen dataclass, and a trace is a `dict` with plain text. No contract carries a connection, a cursor or a compressed column.
2. **Dependencies point inward.** `agent_actions.traces` imports only the standard library and itself. The CLI and the adapters import it, never the reverse. A test checks this.
3. **Each decision has one owner.** How a run suffix resolves, how an identifier is normalized and what the filters do in SQL belong to the adapter, behind `TraceStore`. What a query may contain belongs to `TraceQuery.problems()`. What counts as an empty answer and what text `--grep` reads belong to `query.py`. How a result prints belongs to the CLI.
4. **Names describe what, not how.** `traces(query)`, `runs(action)`, `TEXT_SEARCH`: nothing names SQLite, zlib or a column.
5. **Each contract has its own tests.** `tests/unit/traces/` tests the query and the port against a real SQLite store. The CLI and MCP tests test only their own layer.
6. **Optional capabilities have a fallback.** A store that can search text declares `TEXT_SEARCH`. A store that cannot gets `--grep` and the answer filter applied by `read_traces` in Python, so every store gives the same answer.

## Adding a store

Write a class with `capabilities`, `traces(query)` and `runs(action)` next to its storage backend. Return traces oldest first, with the same keys as `SQLiteBackend._TRACE_SELECT_LIST`, and raise `UnknownRunError` for a run it does not hold. `tests/unit/traces/test_a_trace_query_selects_from_the_store.py` builds a SQLite store; give the new store the same tests, through a fixture that writes the same traces.
