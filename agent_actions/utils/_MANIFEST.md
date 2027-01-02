# Utils Manifest

**[> Architecture Deep Dive (ARCHITECTURE.md)](ARCHITECTURE.md)**

## Overview

Shared helpers for IDs, field management, metadata, lineage, UDF tooling, path
handling, formatting, and transformation utilities used by both CLI and runtime
pathways.

## Sub-Modules

| Sub-Module | Description |
|------------|-------------|
| [metadata](metadata/_MANIFEST.md) | Unified metadata extraction/ dataclasses for LLM responses. |
| [transformation](transformation/_MANIFEST.md) | Passthrough transformer + strategy helpers for context_scope.passthrough data. |
| [udf_management](udf_management/_MANIFEST.md) | UDF discovery, registry, and dynamic execution helpers. |

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `atomic_write.py` | Module | `atomic_json_write()` — write JSON via temp file + fsync + rename to prevent crash corruption. Data nested too deep for `json.dump` is written by `deep_json.dumps` instead. `atomic_file()` and `atomic_text_write()` do the same for any file, keep its permissions and follow a link, and write a pipe or a device directly. `remove_left_over_writes()` removes the temporary files of a dead process. | `file_io` |
| `deep_json.py` | Module | `loads` / `dumps` (`ensure_ascii`, `sort_keys`, `default`, `indent`): the json module's codec first, and only on its `RecursionError` (about 1000 levels on Python 3.11) the same text or values built on an explicit stack, so a record's nesting depth limits neither loading staging, its identity, the store, the batch context map, an LLM request, nor a written file. Used wherever a record's content is encoded or decoded whole. `nesting_depth` counts how deep a value goes without recursing. `loads(text, repeated)` and the hook `last_of_equal_keys` note each key that one object names twice. | `file_io`, `identity`, `storage` |
| `repeated_keys.py` | Module | `loads_file` (staged and seed JSON files, an API source) and `loads_answer` (a model's answer): what the json module reads, and one warning in a run for each file and each action whose JSON names a key twice in one object. `load_yaml` does so for a workflow, branch, schema, seed or project file. The last value counts. | `file_io`, `llm`, `logging` |
| `constants.py` | Module | Shared configuration key constants and reserved names used across CLI/workflows. | `configuration`, `validation` |
| `content.py` | Module | `get_existing_content` — the single function for reading a record's namespaced content; synthesizes `source` for a first-stage record whose user fields sit at the top level, with `RECORD_FRAMEWORK_FIELDS` drawing the boundary. `require_content_envelope` refuses a source-pool row that carries no `content` namespace dict: such a row has no boundary between the user's keys and the framework's, so both granularities guessed — FILE deleted a document field named `metadata` or `lineage`, RECORD published `source_guid` to the model. `is_version_merge` reports whether an action's content arrives pre-namespaced. `is_verdict` tells the verdict of `expect:` from a field of the same name, and `verdict_text` is the same for a copy of it. | `record.envelope` |
| `dict.py` | Module | `get_nested_value` helper for safely reading dot-separated fields from nested dicts. | `filtering`, `preprocessing` |
| `memory.py` | Module | `peak_rss_mb()`: the process's peak resident memory in MB from `resource.getrusage` (kilobytes on Linux, bytes on macOS), None where `resource` is missing (Windows). Cheap enough for every step and batch file. | `logging` |
| `gc_pause.py` | Module | `collector_paused()`: runs a block with the cyclic garbage collector paused, for a block that makes many objects none of which is in a cycle (reference counting still frees them). The collector is process-wide and such blocks overlap on other threads, so pauses are counted under a lock: the collector resumes when the last pause ends, and only if it ran when the first began, on every exit path. The store's read of a reconstructed file uses it. | `storage` |
| `graph_utils.py` | Module | Graph algorithms for dependency resolution (`topological_sort`). | `errors` |
| `limits.py` | Module | Resolves the per-action record and file limits, each from three sources: the workflow config, a limit carried on the action config for this run, and an environment variable (`AGAC_RECORD_LIMIT`, `AGAC_FILE_LIMIT`). Both axes share one copy of the precedence rules: a limit asked for on the run wins by source rather than by which number is smaller, the variable is validated either way, and a blank value reads as unset. The environment is checked once while the run is assembled, so an unusable value fails before any action starts. Resolving is silent — only the site applying a limit knows whether anything was actually held back, so it owns the announcement. Also decides which records a limit keeps: the first N by position, plus as many positions carrying an identity as the action already holds stored rows for, so a run repairing records cannot delete rows it is not rewriting nor backfill past a limit. Records what each slice admitted and whether it dropped anything, per action and per backend (`slice_observation`), so the completion stamp can tell a limit that truncated from one too large to have bitten; anything uncountable marks the action unknown rather than leaving a short total behind. | `config`, `storage` |
| `readonly.py` | Module | `readonly_view`, `plain_copy`, `ReadOnlyDict`, `ReadOnlyList`: the read-only view of a record handed to a guard UDF, and the deep writable copy of a record that does not recurse (what `copy.deepcopy` cannot take past about 500 levels), used where a record's content is copied for a snapshot, a scoped context, a stored-row read, a passthrough merge or an action's output. dict/list/set subclasses whose storage holds wrappers, so no route out reaches the record; a write is refused with `ReadOnlyError`, a `TypeError` of its own type so the guard path can tell it from the UDF's own errors and stop the action on it; `copy()` gives a plain writable structure with the record's shape. Built and copied by one loop with a memo, not by recursion, so nesting depth, cycles and shared containers are all viewed, each container once. | `guards`, `udf` |
| `jsonschema_cache.py` | Module | `checked_validator()` / `validate()` — JSON Schema validators checked against their meta-schema once per distinct schema (keyed by canonical JSON) and reused; `validate` raises the same `best_match` error as `jsonschema.validate`. Used by UDF output validation and LLM output field checks. | `validation`, `performance` |
| `module_loader.py` | Module | Thread-safe module loading and UDF discovery (`load_module_from_path`, `load_module_from_directory`, `discover_and_load_udfs`). No `sys.path` mutation. | `logging`, `errors`, `utils.udf_management` |
| `correlation.py` | Module | `VersionIdGenerator`: deterministic version correlation IDs for versioned-agent workflows. | `versioning` |
| `field_management.py` | Module | `FieldManager`: ensures processed items always expose the required metadata/IDs. | `metadata` |
| `json_safety.py` | Module | `ensure_json_safe()`: converts NaN/Infinity, bytes, sets, tuples, dates and non-string keys to JSON-safe values before an LLM request or a JSONL write. A value nested past the recursion limit is converted again on an explicit stack with the same result; a container that holds itself raises `ValueError`. `whole_characters()`: a text with half a character (a lone surrogate) as U+FFFD, for an error or an event. `not_json()`: the path and the words of the first value that JSON cannot hold (NaN, Infinity, half a character), or None. | `llm` |
| `id_generation.py` | Module | `IDGenerator`: UUID/deterministic ID helpers for target/node/source GUIDs. The string-field-name check walks a record on a stack of iterators, and a record too deep for the JSON encoder (about 1000 levels on Python 3.11) is serialized by `deep_json` to the same bytes `json.dumps(..., sort_keys=True, default=str)` gives, so a record's depth does not limit its identity. A staged record whose content another row in the same file already took is given a derived identity of its own (`derive_repeat_source_guid`), hashed in a separate UUID namespace so no record's content can produce one. | `identity` |
| `lineage.py` | Module | `LineageBuilder`: lineage chain building and ancestry propagation. | `lineage` |
| `path_utils.py` | Module | Convenience path helpers (ensure dirs, mirror target-to-source, resolve absolute paths, find project root) backed by `PathManager`. Thread-safe global singleton with double-checked locking. `set_path_manager()` allows explicit DI of a scoped instance. | `config.paths`, `file_io` |
| `safe_format.py` | Module | Robust exception formatting (safe formatting, root cause extraction, chain formatting). | `logging`, `errors` |
| `terminal_text.py` | Module | `printable()`: a text with each control character as a symbol, so the text of a record moves no cursor and sends a terminal no code. `printable_json()`: the same for a JSON text, which stays the same JSON. | `logging`, `cli` |
| `tools_resolver.py` | Module | `resolve_tools_path` gives the first `tool_path` entry of an agent config (a string or a list), anchored to the project root. `parse_udf_call` splits a `dispatch_task(...)` argument string. | `configuration`, `validation` |
| `error_handler.py` | Module | Error handling utilities for configuration and validation errors. | `errors`, `logging` |
| `error_wrap.py` | Module | Decorator for wrapping validation errors with additional context. | `errors`, `validation` |
| `file_handler.py` | Module | `FileHandler` static utility for recursive file/folder discovery. Imports `logging`, `os`, `collections.abc` and `config.path_config`. Moved from `output/`. `walk_files` enumerates a tree the way `Path.rglob` cannot: rglob drops a whole subtree it cannot read and raises nothing, so `walk_files` requires an `on_error` callback — no default, because a default would reinstate that silence. The two staging walks in `workflow/runner_file_processing.py` and the tool scan in `tooling/code_scanner.py` use it; other `rglob` callers in the tree are discovery paths where a missing file surfaces by name and have not been converted. | `file_io` |
| `project_root.py` | Module | Project root detection utilities (`find_project_root`, `ensure_in_project`). `refused_workflow_name` says why a name that holds a dot is refused (`-w`). Moved from `cli/`. | `errors` |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `find_project_root()` | `agent_actions.yml` | Reads | — |
| `ensure_in_project()` | `agent_actions.yml` | Validates | — |
| `resolve_tools_path()` | `agent_actions.yml` | Reads | `tool_path` |
| `FileHandler.get_agent_paths()` | `agent_config/{workflow}.yml` | Reads | — |
| `FileHandler.get_agent_paths()` | `agent_io/target/{action}/` | Reads | — |
| `discover_and_load_udfs()` | `tools/{workflow}/*.py` | Reads | — |
| `discover_and_load_udfs_recursive()` | `tools/{workflow}/*.py` | Reads | — |
| `load_module_from_path()` | `tools/{workflow}/*.py` | Reads | — |
| `execute_user_defined_function()` | `tools/{workflow}/*.py` | Transforms | — |
| `udf_tool` | `tools/{workflow}/*.py` | Reads | — |
| `resolve_seed_path()` | `seed_data/*.json` | Validates | — |
| `load_structured_file()` | `schema/{workflow}/{action}.yml` | Reads | — |
| `topological_sort()` | `agent_config/{workflow}.yml` | Transforms | `dependencies` |
| `contains_dangerous_pattern()` | `agent_config/{workflow}.yml` | Validates | `guard`, `where` |
| `get_nested_value()` | `agent_io/staging/` | Reads | — |
| `constants.RESERVED_AGENT_NAMES` | `agent_config/{workflow}.yml` | Validates | `name` |
| `constants.RESERVED_NAMES_NO_RECORD_HAS` | `agent_config/{workflow}.yml`, `prompt_store/{workflow}.md` | Validates | `prompt`, `guard`, `context_scope` |
| `constants.DANGEROUS_PATTERNS` | `agent_config/{workflow}.yml` | Validates | `guard`, `where` |

## Dependencies

| Package | Direction | Why |
|---------|-----------|-----|
| `config` | outbound | PathManager, project root resolution, and path configuration |
| `storage` | outbound | The record limit asks a backend how many rows an action already holds per identity |
| `errors` | outbound | Error types for validation, filesystem, and configuration errors |
| `logging` | outbound | Event firing for cache hits/misses and error formatting |
| `input` | inbound | Preprocessing uses dict helpers, field resolution, and UDF execution |
| `output` | inbound | Response expansion uses constants and FileHandler |
| `validation` | inbound | Validators use constants, schema utils, and UDF registry |
| `config` | inbound | Manager uses topological_sort, project_paths uses FileHandler |
| `tooling` | inbound | Code scanner and LSP use path_utils, file_utils, project_root, constants, and `file_handler.walk_files` |
| `guards` | inbound | Guard parser uses dangerous pattern constants |
| `prompt` | inbound | Context scope strategies use transformation utilities |
| `workflow` | inbound | The executor stamps the record limit and what a run processed; the file walk and the version correlator mark that count unknown for a file they lose |
| `storage` | inbound | The SQLite backend encodes and decodes stored rows with `deep_json`; `StorageBackend` reads a reconstructed file with the collector paused (`gc_pause`) |
| `llm` | inbound | The batch context map, batch prompt traces and each LLM request's context (online context string, batch `user_content`) are encoded with `deep_json`; the HITL provider decodes, fingerprints and serves its review context with it |
| `prompt` | inbound | The observed-context text, the Ollama context string and Jinja's `tojson` filter encode with `deep_json`; a render that runs out of stack names the deepest field with `nesting_depth` |
| `processing` | inbound | Prompt traces and input snapshots are encoded with `deep_json` |
