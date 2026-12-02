# UDF Management Manifest

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `registry.py` | Module | Thread-safe UDF registry decorator plus helpers for retrieving metadata and clearing the cache. Each UDF registers with `source_digest`, a digest of its file as it was loaded, which the executor stamps as `udf_source_hash`. | `errors`, `logging` |
| `FileUDFResult` | Dataclass | Optional FILE-granularity return wrapper. Tools can return plain lists instead — the framework handles all metadata. Validates each output's `source_index` at construction: a non-negative int, a list of them, or `None`. | `record` |
| `udf_tool` | Function | Decorator that registers UDFs with optional schema typing/validation control. | `config`, `logging` |
| `get_udf` | Function | Case-insensitive lookup for registered UDF functions (raises `FunctionNotFoundError`). | `errors` |
| `get_udf_metadata` | Function | Returns stored metadata (schema, granularity, module info) for a UDF. | `errors` |
| `list_udfs` | Function | Enumerates the project's registered UDFs with schema summaries for CLI exposure; not the shipped check tools. | `logging` |
| `user_udfs` | Function | The registry without the shipped check tools: what discovery returns and what a function-not-found error lists. | — |
| `clear_registry` | Function | Clears the registry (test cleanup) in a thread-safe manner; the shipped check tools are registered again. | `logging` |
| `checks.py` | Module | The check tools agac ships, registered as FILE tools under the reserved names in `CHECK_TOOLS` (`agac.check_distinct`, `agac.check_distribution`, `agac.check_length_spread`). Each measures `args.field` across the records of a file and writes `CHECK_OUTPUT_FIELDS` (`passed`, `value`, `limit`) for each record as a `FileUDFResult` at its own position. A value outside the limit raises `CheckFailedError` (the file's records fail) under `on_fail: fail`, or logs a warning and writes `passed: false` under `warn`. `args_problem` and `unobserved_field` give preflight the value and field checks; the tools run `args_problem` too. | `errors` |
| `tooling.py` | Module | Utilities for executing registered user-defined functions with schema validation support. `execute_user_defined_function` passes `udf_kwargs` (a tool action's `args`) to the UDF as keyword arguments whatever their names, so a parameter named like one of its own (`validate_output`, `input_data`) still gets its value. | `errors`, `logging` |
| `execute_user_defined_function` | Function | Runs a UDF (RECORD-mode dict input wrapped in a `Bus`; optionally validates output against compiled schemas) and surfaces validation errors. | `errors` |
| `output_schema_errors` | Function | Each item of a UDF's output (a list, a `FileUDFResult`'s `data`, or one non-list result at position `None`) its per-item schema refuses, as `(position, SchemaValidationError)`. `execute_user_defined_function` raises the first; `FileToolStrategy` uses all of them to fail only the records the refused rows name. | `errors` |
| `bus.py` | Module | The action-name-keyed namespace dict handed to RECORD-mode UDFs, with a strict accessor. `ReadOnlyBus` is that Bus as a read-only view, a `ReadOnlyDict` by inheritance, for the guard path; a write to it raises `ReadOnlyError`. | `utils` |
| `Bus` | Class | `dict` subclass: `get`/`[]`/iteration stay tolerant; `require(namespace)` raises naming the unknown key and the available namespaces. | — |
