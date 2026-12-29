# SQLite Backend Mixins

Plain mixin classes, one per concern, that `SQLiteBackend` (in `../sqlite_backend.py`) composes. `SQLiteBackend` keeps its name, module and import path, its table DDL, connection, storage format check and `close()`; the table-level methods live here. Nothing outside `sqlite_backend.py` should import these modules.

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `__init__.py` | Module | Package marker; exports nothing. | — |
| `common.py` | Module | `logger` (named `agent_actions.storage.backends.sqlite_backend`, so log records keep the logger name they had before the split), `_SQL_MAX_PARAMS` (IN-list chunk size under SQLite's 999-parameter default), and `SQLiteHost`, the attributes the mixins use from `SQLiteBackend` — a `StorageBackend` subclass for the type checker only, `object` at runtime. | `logging`, `storage.backend` |
| `codec.py` | Module | `SQLitePayloadCodecMixin`: zlib payload columns against per-`(scope, "<table>.<column>")` dictionaries in `prompt_trace_dictionary` (`_compress`, `_forget_dictionary`, `_dictionary`, `_inflate`), and their readers (`decompress_trace_text`, `payload_text`, `decode_payload` — the last two raise `SerializationError` naming the row). Base of every mixin below except metadata. | `zlib`, `utils.deep_json`, `errors.processing` |
| `SQLitePayloadCodecMixin` | Class | Payload compression and decoding; also holds the dictionary-key constants (`_TARGET_DATA`, `_SOURCE_DATA`, `_CHECKPOINT_DATA`, `_SNAPSHOT`, `_SOURCE_SCOPE`, `_TRACE_TEXT_COLUMNS`). | — |
| `metadata.py` | Module | `SQLiteMetadataMixin`: `workflow_metadata` key/value reads, writes and listing and deletion by a prefix matched exactly and with case (`substr`, not `LIKE`, which ignores ASCII case). `save_metadata_rows(rows)` writes several pairs, all or none. `increment_metadata(key)` adds one to an integer value (absent is 0) and returns it, in one `BEGIN IMMEDIATE` transaction (`UPDATE`, an `INSERT` when no row was there, `SELECT`), so two processes on one store never read the same count; it uses no upsert and no `RETURNING`, which SQLite before 3.24 and 3.35 does not have. | — |
| `SQLiteMetadataMixin` | Class | `workflow_metadata` access. | — |
| `source_data.py` | Module | `SQLiteSourceDataMixin`: `write_source` (fails loud on a blank `source_guid`, fills `repeat_of_source_guid`, `''` when the row repeats nothing, and fails loud on a value that is not a non-empty string), `read_source`, `claim_source_guid_for_run`, `list_source_files`, `source_files_for_records`, `source_guids_among`, `records_share_a_repeat_chain`, `clear_source_data`. | `errors.validation`, `utils.deep_json` |
| `SQLiteSourceDataMixin` | Class | `source_data` access. | — |
| `target_data.py` | Module | `SQLiteTargetDataMixin`: `_write_target_raw` (deletes the file's checkpoint rows in the same transaction), `_read_target_raw(_batch)`, `list_target_files`, `has_target_rows`, `has_target_file`, `preview_target`, `delete_target`, `delete_target_files`. | `storage.backend`, `utils.deep_json` |
| `SQLiteTargetDataMixin` | Class | `target_data` access. | — |
| `dispositions.py` | Module | `SQLiteDispositionMixin`: `set_disposition(s_batch)`, `get_disposition`, `actions_with_dispositions`, `has_disposition`, `get_terminal_record_ids`, `clear_dispositions_batch`, `clear_disposition`. | `storage.backend`, `record` |
| `SQLiteDispositionMixin` | Class | `record_disposition` access. | — |
| `checkpoints.py` | Module | `SQLiteCheckpointMixin`: `save_checkpoint_records`, `read_checkpoint_records`, `clear_checkpoint_records`. | `errors.validation`, `utils.deep_json` |
| `SQLiteCheckpointMixin` | Class | `checkpoint_output` access. | — |
| `prompt_traces.py` | Module | `SQLitePromptTraceMixin`: `write_prompt_trace` (at attempt 0 it renames another run's rows of the same `record_id` to `<record_id>~<run_id>`, so they stay as history and no response reaches them; a rename that fails is logged and the new row is still written), `update_prompt_trace_response`, `get_prompt_traces` (reads through `SQLiteTraceStore` under one hold of the lock, keeping to the record id), `run_labels` (`{}` only for a store with no `run_label` table; any other error is raised), `preview_prompt_traces` (the current traces, newest page first, oldest first within a page so a reader keyed by `record_id` ends on the last attempt), `get_prompt_trace_summary` (the newest trace, with stats over the current traces), `get_prompt_trace_summary`, `preview_prompt_traces`, `clear_prompt_traces`; trace fields over `_MAX_TRACE_FIELD_SIZE` are replaced by a marker. | `logging`, `traces` |
| `SQLitePromptTraceMixin` | Class | `prompt_trace` access. | — |
| `trace_store.py` | Module | `SQLiteTraceStore`: the SQLite adapter of `traces.TraceStore`; read-only. Reached through `SQLiteBackend.trace_store()` and `get_prompt_traces`, so `prompt_trace` has one reader. Filters in SQL: the action and record id normalized as `write_prompt_trace` stores them, the record by `record_id` or `source_guid`, vendor and model in any case, lengths with NULL as 0. `current_ids` computes the current traces: a trace whose `record_id` is the `target_id` or `parent_target_id` of a stored row (read raw, since a delta keeps its envelope), every attempt; a record with no stored row keeps its newest preparation while a disposition holds it open or while it is in the action's newest run. The current ids are worked out only for actions with a row the other filters keep, once per store; an output file that cannot be read is logged and its records count as not stored. `runs()` gives `RunInfo` with the labels of `run_labels()` and the count of attempt-0 traces; `actions()` lists the actions with traces. Streams rows in batches of 256 and decompresses them. No `TEXT_SEARCH`: the text is compressed, so `--grep` and the answer filter run in the port. Has `COUNT`: `count()` counts in SQL, `--unanswered` as `response_text IS NULL`, and decompresses only the columns that `--grep` or `--empty` reads. | `traces` |
| `SQLiteTraceStore` | Class | Reads `prompt_trace` for the trace engine. | — |
| `maintenance.py` | Module | `SQLiteMaintenanceMixin`: `get_storage_stats`, `perform_maintenance` (WAL checkpoint, stale-disposition cleanup, trace retention, source TTL, VACUUM past `_VACUUM_FREE_FRACTION`), `scan_data`. | `config` |
| `SQLiteMaintenanceMixin` | Class | Store-wide statistics, maintenance and scanning. | — |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `SQLiteSourceDataMixin.write_source()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `SQLiteSourceDataMixin.read_source()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `SQLiteTargetDataMixin._write_target_raw()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `SQLiteTargetDataMixin._read_target_raw()` | `agent_io/store/{workflow_name}.db` | Reads | — |
| `SQLiteMetadataMixin._save_metadata_raw()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `SQLiteMetadataMixin.increment_metadata()` | `agent_io/store/{workflow_name}.sandbox.db` | Reads and writes (the sandbox scenario's attempt counts) | — |
| `SQLiteDispositionMixin.set_disposition()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `SQLiteCheckpointMixin.save_checkpoint_records()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `SQLitePromptTraceMixin.write_prompt_trace()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `SQLiteMaintenanceMixin.perform_maintenance()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `SQLiteTraceStore.traces()` | `agent_io/store/{workflow_name}.db` | Reads (`prompt_trace`, and `target_data` and `record_disposition` for the current view) | — |

## Dependencies

| Package | Direction | Why |
|---------|-----------|-----|
| `storage.backend` | outbound | Disposition constants and `StorageBackend` for typing |
| `utils` | outbound | `deep_json` encodes and decodes payload rows |
| `errors` | outbound | `SerializationError`, `DataValidationError` |
| `logging` | outbound | `DIAGNOSTIC` marks trace-truncation and missing-trace notices |
| `config` | outbound | `StorageDefaults` for maintenance retention defaults |
| `storage.backends.sqlite_backend` | inbound | `SQLiteBackend` composes every mixin here |
| `traces` | outbound | `TraceQuery`, `UnknownRunError` for `SQLiteTraceStore` |
| `cli` | inbound | `agac traces` reads through `SQLiteTraceStore` |
