# Storage Manifest

**[> Architecture Deep Dive (ARCHITECTURE.md)](ARCHITECTURE.md)** — table schemas, storage format, disposition system, checkpoint model, thread safety, caveats.

## Overview

Extensible storage backend module for workflow data persistence. Provides a pluggable
storage layer that supports SQLite (default) with architecture designed for future
backends (S3, DuckDB, etc.). One database per workflow stored at
`{workflow}/agent_io/store/{workflow_name}.db`.

## Sub-Modules

| Sub-Module | Description |
|------------|-------------|
| [backends](backends/_MANIFEST.md) | Concrete storage backend implementations (SQLite, future: S3, DuckDB). |

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `__init__.py` | Module | Factory function and backend registry for creating storage instances. | `workflow`, `config` |
| `get_storage_backend` | Function | Factory that creates storage backend instances by type (default: sqlite). The database file is `config.sandbox.store_file`: `agent_io/store/{workflow_name}.db`, or `{workflow_name}.sandbox.db` in sandbox mode. | `workflow` |
| `run_lock.py` | Module | `hold_run_lock(io_dir, workflow_name)`: one run per workflow. An advisory, non-blocking, exclusive `portalocker` lock on `store/<workflow>.db.lock`, beside the database, held for the block; it first removes temporary files that a killed command left in `agent_io` and its `logs`; the holder's pid is written into the file. While another process holds it, raises `RunInProgressError` at once, naming the pid when the file holds one. The OS releases the lock when the holder exits or is killed, so no stale lock exists. `run_lock_path` names the file. | `errors`, `portalocker` |
| `disposition_counts.py` | Module | `record_counts(rows)`: disposition rows under the count names `agac dispositions --json` prints (success, failed_checks, failed, exhausted, guard_skipped, unprocessed, passthrough, filtered, skipped, deferred); they add up to the rows. `sent_elsewhere(row)`: a guard sent the record to another branch. `action_record_counts(backend, action)`: the counts of an action's records, its own `__node__` row and records sent elsewhere left out. | `record` |
| `BACKENDS` | Dict | Registry mapping backend type names to their implementation classes. | `config` |
| `backend.py` | Module | Abstract `StorageBackend` interface defining the contract for all backends. `clear_dispositions_batch` defaults to one `clear_disposition` per record id. `increment_metadata(key)` adds one to an integer metadata value, atomic across processes; the base raises `NotImplementedError`, as for the other metadata methods. `save_metadata_rows(rows)` stores several metadata pairs in one transaction. | `abc`, `typing` |
| `StorageBackend` | ABC | Abstract base class. `_STORAGE_FORMAT_VERSION` is the one storage format this version reads and writes: `initialize()` records it in a new store, and `_refuse_other_format()` raises `StoreFormatError` for a store recording any other format, or none, naming the store and `agac clean -w <workflow> --all`. `read_target()` is a template method: calls `_read_target_raw()` (abstract), then validates lifecycle and resets for downstream. `forget_reconstructed(action, relative_path)` drops one file from the reconstruction cache, which otherwise lasts until the next write, so the storage walk holds one file at a time; the version correlator drops each version file it reads, and batch submission drops the action's own stored file once its carried inputs are decided. `read_target_for_rewrite()` shares that reconstruction but skips the downstream reset, for a caller writing an action's rows back where they came from — the reset is the truth for a consumer reading forward and a lie about an action whose output already exists. It also hands back `_delta_mode: full` for rows stored whole, so a rewrite re-stores them the way they were stored rather than re-deriving a mode for them. `_rejoin_whole()` answers, for each row, whether a read of its delta would give back every other namespace that it holds, over the same actions, file and merge order as `_reconstruct_from_deltas()`; `write_target()` asks it once per call for the rows that are not marked whole, and `_extract_delta()` requires the answer, because storing a delta discards every namespace above the action. A row for which it says no is stored whole: one whose identity no upstream action holds, and one below a fan-in that a branch split, whose other branch knows only the row it was split from. `_reconstruct_from_deltas()` treats an upstream row stored whole as that identity's merge boundary and skips the boundary's own upstream, which its row already carries — not everything earlier in the list, which includes peers holding namespaces it never carried; where several upstream actions hold one whole, the shallowest is the boundary, because storage returns them in no defined order and the choice decides what the merge skips. Both read the upstream files one action at a time (`_each_upstream_raw()`, one `_read_target_raw_batch()` call per action) and keep only what they need of each row, its content or its identity: a delta row keeps its whole envelope, so every upstream file decoded at once weighed several times the file it rebuilds. A reconstruction (read, join, lifecycle check, copy) runs with the cyclic garbage collector paused (`utils.gc_pause.collector_paused`): it makes many objects and no cycle, and each collection it set off walked the whole heap. `target_rows_per_source_guid()` is a third template method over the same primitive, answering how many rows an action holds per identity without reconstructing, validating or resetting — none of which an identity needs. It counts `target_row_identities()`, which hands back each stored row's `(source_guid, parent_source_guid)` the same way, read whole from a delta row's envelope. `has_target_rows()` answers whether an action holds any row at all — not whether it has a file, since a guard that filters every record still stores its empty list, and not whether any row carries an identity. The base walks the stored files and stops at the first row; SQLite overrides it with one probe over `record_count`, which every stored file carries (`NOT NULL`). `source_files_for_records()` resolves stored input rows back to the staged files holding them. `claim_source_guid_for_run()` (abstract) is an in-memory, per-instance identity claim for the current run only, keyed by relative_path — never persisted, so it can't collide a renamed file with its own past self, and a claim under the SAME relative_path (independent actions sharing one staging file) is not a collision. `records_share_a_repeat_chain()` (default `True` — safe-by-default like `source_files_for_records()`'s empty-means-walk-everything, an unimplemented backend never silently narrows past a collision it can't detect) tells a repair walk when narrowing to the named record's file would leave out a sibling the identity re-derivation needs. `has_target_file()` answers whether an action stores one file, asked per input file, so a backend answers it with a point read (the default lists the action's files). `clear_batch_state()` keeps them. `delete_target_files()` deletes some of an action's stored files and keeps the rest, for a walk whose inputs no longer map to them; it leaves the recorded batch names to the caller, since which of them name those files is a batch rule. Both raise unless a backend overrides them. `stored_path()` gives the name a file written at a path is listed under, for a caller comparing its own names with `list_target_files()`; the default is the path itself. `note_staged_records()` / `records_staged_this_run()` keep, in memory and per action, every record a first stage's walk found staged this run (None for one that walked no file), and `source_guids_among()` says which record ids name a stored input row (default empty, so nothing is forgotten): with them the executor forgets the records no staged file holds any more. `credit_rows_collected()` / `rows_collected()` keep an in-memory, per-action tally of the rows runs have produced (the result collector credits it, carried-forward rows excluded); the executor reports the change across an execution as its record count, since the stored row total does not move when a run replaces rows. Subclasses implement `_read_target_raw()` and `claim_source_guid_for_run()`. | `abc` |

## Integration Points

- **workflow/coordinator.py**: Initializes storage backend in `AgentWorkflow.__init__`
- **workflow/runner.py**: Uses backend for dependency resolution via `list_target_files`
- **workflow/executor.py**: Verifies output exists in storage before skipping completed agents
- **workflow/pipeline.py**: Passes backend to `SourceDataLoader` for read operations
- **output/writer.py**: Uses backend for `write_target()` operations
- **output/saver.py**: Uses backend for `write_source()` operations
- **input/loaders/source_data.py**: Falls back to backend for `read_source()` operations
- **processing/task_preparer.py**: Passes backend for prompt trace writes
- **processing/invocation/online.py**, **processing/strategies/online_llm.py**: attach each repair attempt's response to its own trace row (`update_prompt_trace_response(attempt=)`)

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `get_storage_backend()` | `agent_io/store/{workflow_name}.db` | Writes | `storage_backend` |
| `get_storage_backend()` | `agent_io/store/{workflow_name}.sandbox.db` | Writes (in sandbox mode) | `--sandbox` |
| `hold_run_lock()` | `agent_io/store/{workflow_name}.db.lock` | Writes | — |
| `StorageBackend.write_target()` | `agent_io/target/{action}/` | Writes | — |
| `StorageBackend.read_target()` | `agent_io/target/{action}/` | Reads | — |
| `StorageBackend.read_target_for_rewrite()` | `agent_io/target/{action}/` | Reads | — |
| `StorageBackend.write_source()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `StorageBackend.read_source()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.list_target_files()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.has_target_file()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.source_files_for_records()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.records_share_a_repeat_chain()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.claim_source_guid_for_run()` | in-memory only, not persisted | — | — |
| `StorageBackend.target_rows_per_source_guid()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.target_row_identities()` | `agent_io/store/{workflow_name}.db` | Reads (every file, or only `relative_paths`) | — |
| `StorageBackend.has_target_rows()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.set_disposition()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `StorageBackend.get_disposition()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.save_checkpoint_records()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `StorageBackend.read_checkpoint_records()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `StorageBackend.delete_target()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `StorageBackend.delete_target_files()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `StorageBackend.initialize()` | `agent_io/store/{workflow_name}.db` | Writes | — |

**Internal only**: `SQLiteBackend._validate_identifier`, `SQLiteBackend._format_size`, `Disposition`, `VALID_DISPOSITIONS`, `NODE_LEVEL_RECORD_ID`, `DISPOSITION_*` constants -- no direct project surface.

## Dependencies

| Package | Direction | Why |
|---------|-----------|-----|
| `config` | outbound | Reads storage_backend type and defaults from project config |
| `llm.batch` | outbound | `clear_batch_state()` names the registry key prefix it clears (`BatchRegistryManager.METADATA_KEY_PREFIX`) |
| `logging` | outbound | Backends mark their bookkeeping notices as framework-internal |
| `errors` | outbound | `StoreFormatError` for a store of another storage format; `SerializationError` for a payload that cannot be read |
| `utils` | outbound | `plain_copy` of each row of a cached file (one copy per row, so no two rows a read hands back share a nested value), `deep_json` for stored rows, and `gc_pause` around a reconstruction |
| `record` | outbound | Lifecycle checks on stored rows, and `PARSE_ERROR` for the disposition of a schema-echo row |
| `traces` | outbound | `SQLiteTraceStore` implements the `traces.TraceStore` port with its `TraceQuery` and `UnknownRunError` |
| `output` | inbound | FileWriter and UnifiedSourceDataSaver delegate writes to StorageBackend |
| `input` | inbound | SourceDataLoader reads from StorageBackend |
| `workflow` | inbound | Coordinator initializes backend; runner and executor query target/disposition state |
| `processing` | inbound | Processor threads storage_backend through the processing pipeline |
| `prompt` | inbound | Context scope passes output_directory for backend data resolution |
