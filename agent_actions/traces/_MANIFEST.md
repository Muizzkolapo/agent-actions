# Traces Manifest

The engine that reads prompt traces: a query as plain data, the port every trace store implements, the run diff and the paired statistics of two runs. It imports nothing else from agac; `statistics.py` uses numpy.

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `query.py` | Module | `TraceQuery`: the filters of `agac traces` as a frozen dataclass (`action`, `record`, `vendor`, `model`, `run_mode`, `run`, the answer and prompt length bounds, `grep`, `grep_in`, `answer`). `problems()` names what contradicts itself (blank values included), `has_filter()`, `as_written` normalizes an action name or record id as the writer stores it, for the adapter and for `matches()`. `matches()` applies every filter but the run in Python (for saved runs; a contract test checks it agrees with the SQL), `matches_content()` applies `--grep` (any case; the context and response decoded, the prompt as written) and the answer filter, `describe()` writes the filters as options for a message, each value shell-quoted. `searchable_text` decodes a JSON field and drops its keys; `answer_state` is `unanswered` (no response recorded), `empty` (no words, such as `[{}]`) or `answered`. `CURRENT_RUN` (the default), `ALL_RUNS`, `GREP_FIELDS`. | - |
| `TraceQuery` | Class | The traces to read; `None` means any. | - |
| `diff.py` | Module | The run diff, on plain traces. `last_attempts` keeps the answer that was sent on, reading a row kept as history (`<record_id>~<run_id>`) as its record; `compare(a, b, context=)` pairs records by `source_guid` (an expansion by position, `by_position`; one side only is `only_a`/`only_b`) and gives each `Pair` a unified diff of the prompt (and the context when asked), and for the answer a `FieldChange` list when both are JSON objects (a long text field gets a line diff), else a unified diff of the text, with `(no answer)` and `(truncated)` marked. `summarize` counts the pairs (a model-only change as `model_changed`). | - |
| `statistics.py` | Module | The paired tests, on numpy alone: `mcnemar` (exact binomial on the flips, its tail summed in log space so a large run stays fast), `sign_flip` (paired permutation of the mean difference), `label_permutation` (labels swapped within each pair, on `distribution_distance`, the total variation distance), `bootstrap` (95% percentile interval), `benjamini_hochberg`, `holm`. `RESAMPLES` (10,000) in blocks of at most 2,000,000 cells; `generator(metric)` seeds each metric on its own name, so the same runs give the same numbers and a new metric leaves the others' raw p-values and intervals as they were (not the corrected ones). A resample within a relative 1e-9 of the observed statistic ties with it. | - |
| `report.py` | Module | `build_report(action, a, b, pairs)`: the `ComparisonReport` (versioned JSON, `SCHEMA_VERSION`, `as_dict`) of the pairs found in both runs. Metrics: `rule.all` and `rule.<id>` (`_rule_metrics`: the `expect:` verdict each answer carries under `VERDICT_KEY`, its `overall_pass` and each outcome's `passed`; a pair where either side skipped a rule is left out, and `detail.definition_changed` marks a rule whose `definition_hash` differs between the runs; the verdict is not a field, and an answer holding only a verdict is empty), `answer.empty`, `answer.parse_error` (an answer a provider stored as `{"raw_response", "_parse_error"}` with raw text, or text that is not JSON; with blank raw text it is `answer.empty`), `answer.length`, and one for each answer field, its kind taken from the values: boolean, number, label (at most `LABEL_LIMIT` distinct values of at most `LABEL_LENGTH` characters on one line) or text (length change, median similarity); a field of lists, objects or mixed types is `skipped` with its reason, as are the fields of an answer of several objects; a NaN, infinite or too large value leaves its pair out, and a number field that overflows when compared is skipped. A label has a permutation test and no interval. A metric with fewer than `MIN_PAIRS` pairs of values, in a report with enough pairs, carries a `note`. `_judged` gives each metric its `direction` (`DIRECTIONS`: `answer.empty` and `answer.parse_error` are `LOWER_IS_BETTER`, every `rule.` metric `HIGHER_IS_BETTER`, the rest `NO_DIRECTION`; a label's direction is ignored, `detail.direction_ignored`), a `change` when significant (better or worse with a direction, else up or down), and, with `margin`, a non-inferiority `verdict` for a rate with a direction (`NON_INFERIOR`, `INFERIOR`, `INCONCLUSIVE` with `pairs_to_decide`). Under `MIN_PAIRS` (20) no interval or p-value; else the p-values are corrected (Benjamini-Hochberg), `significant` below `ALPHA`, and ranked. | - |
| `CompareSettings` | Class | How a comparison runs, as plain data: `exclude`, `metrics` (`MetricSettings`: direction, margin, kind) keyed by `metric_name`, `margin`, `alpha`, `min_pairs`, `correction` (`CORRECTIONS`), and the schema's field `kinds`; `build_report(settings=)` reads it, and a declared kind wins over the kind the values show. | - |
| `metric_names.py` | Module | `metric_name`: a metric as a person writes it, a bare field name becoming `field.<name>`; light, so the config and the expander use it with no numpy import. | - |
| `Metric` | Class | One row of the table: kind, pairs, changed share, A and B, effect, interval, p, corrected p. | - |
| `ComparisonReport` | Class | The stable boundary that every renderer reads. | - |
| `saved_run.py` | Module | One run of one action in a file (`save_run`, `load_run`): versioned JSON (`SCHEMA_VERSION`), gzip for `.gz` in any case and read as gzip by its magic bytes, holding the trace `FIELDS` the diff reads. `SavedRunError` names a file it cannot read, or the other `schema_version`. | - |
| `store.py` | Module | `TraceStore`, the port: `capabilities`, `traces(query)` (oldest first, text plain; `query.run` is `current`, `all` or an exact id), `runs(action)` (`RunInfo` newest first: id, trace count, first and last time, label, and `prepared`, the traces at attempt 0), `actions()` (the actions with traces, sorted). `resolve_run` turns what a person typed (an id, a label, a suffix) into its runs (`ResolvedRun.run_ids`): one, or every run of a label, with a note when there are several; `read_traces` reads each of them, oldest first. `read_traces` applies `--grep` and the answer filter in Python when the store lacks `TEXT_SEARCH`. `count_traces` counts what `read_traces` would give: through the adapter's `count` when it has the `COUNT` capability (`CountingStore`), else by reading the traces. `UnknownRunError` names the runs that do have traces, or the runs an ambiguous suffix matched. | - |
| `RunInfo` | Class | One run that wrote traces, with its label. | - |
| `resolve_run` | Function | A run id from an id, a label or a suffix. | - |
| `TraceStore` | Protocol | Where traces live; the adapter owns how they are stored. | - |
| `read_traces` | Function | The traces a query selects, through any store. | - |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|

This package reads no project file. The adapter (`storage/backends/sqlite/trace_store.py`) reads `agent_io/store/{workflow}.db`.

## Dependencies

| Module | Direction | Description |
|--------|-----------|-------------|
| `cli` | inbound | `agac traces` builds a `TraceQuery` and reads through `read_traces`; `--diff` and `--save-run` use `diff` and `saved_run`; `--stats` uses `report` |
| `storage.backends.sqlite` | inbound | `SQLiteTraceStore` implements `TraceStore`; `SQLiteBackend.trace_store()` hands it out |

## Notes

- The rules that keep this package easy to move or change are in [ARCHITECTURE.md](ARCHITECTURE.md). `tests/unit/traces/test_the_trace_engine_imports_only_itself.py` checks the import rule.
