# Record

**[> Architecture Deep Dive (ARCHITECTURE.md)](ARCHITECTURE.md)**

Single authority for record content assembly. Every action type, granularity, and strategy converges here.

## Modules

| Name | Type | Exports | Signals |
|------|------|---------|---------|
| `envelope.py` | Module | `RecordEnvelope`, `RecordEnvelopeError`. Tracking fields carried forward include `aggregated_by` and `folded_sources` (the records a FILE tool folded into the row, by action). | - |
| `tracking.py` | Module | `TrackedItem`, `is_input_position` | - |
| `state.py` | Module | `RecordState`, `PROCESSABLE_STATES`, `RESETTABLE_DOWNSTREAM_STATES`, `CASCADE_BLOCKING_STATES`, `CASCADE_BLOCKING_VALUES` | - |
| `reasons.py` | Module | Canonical reason string constants for disposition writes, tombstones, and telemetry (`SUCCESS`, `GUARD_SKIP`, `OBSERVE_FIELD_MISSING`, `SOURCE_UNRESOLVED`, ...). The exhaustion family names which recovery layer gave up: `RETRY_EXHAUSTED`, `EXPECTATIONS_EXHAUSTED`. Action-level skip reasons: `GUARD_FILTERED_ALL`, `NO_INPUT_FILES`. Node-level failure details: `HALTED_ON_EXHAUSTED`, and `EVERY_INPUT_FAILED` for an action that reached all of its input and failed on every part of it. `SENT_ELSEWHERE`: the reason on a `filtered` row of a record sent to another branch. `CONSUMED_INTO_ANOTHER_RECORD`: a fan-in's reason for a record one branch folded into another record's row. `EXPECTATIONS_FAILED` is the reason on a `success` disposition whose record shipped carrying a verdict with `overall_pass` false (`on_exhausted: return_last`, `repair: none`); it stays a success. | - |
| `elsewhere.py` | Module | A record sent to another branch. `SENDS_ELSEWHERE_KEY` (`_sends_elsewhere`) marks an action whose guard filter sends a record elsewhere, `GATHERS_KEY` (`_gathers`) one where records sent elsewhere above it come back; `sends_elsewhere()`, `gathers()`, `loop_guard()`, `until_of()` and `runs_again()` (the guard a loop writes, which runs a record again unless its `until` holds), and `guard_filter_reason()` (`SENT_ELSEWHERE` or `GUARD_FILTER`). | - |
| `__init__.py` | Re-export | `RecordState` | - |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `RecordEnvelope.build()` | `agent_io/target/{action}/` | Writes record with action output under namespace | - |
| `RecordEnvelope.build_content()` | `agent_io/target/{action}/` | Writes content dict (no record wrapper) | - |
| `RecordEnvelope.build_skipped()` | `agent_io/target/{action}/` | Writes record with null namespace for guard skip | - |
| `RecordEnvelope.transition()` | `agent_io/target/{action}/` | Only sanctioned writer of `_state`, `_state_history`, `_state_schema_version` | - |
| `TrackedItem` | `tools/{workflow}/*.py` | FILE tool input: dict subclass with hidden `_source_index` provenance | - |

## Dependencies

| Direction | Module | Why |
|-----------|--------|-----|
| **Depended on by** | `utils/content.py` | `get_existing_content()` synthesizes first-stage content via the envelope model |
| **Depended on by** | `utils/transformation/passthrough.py` | (Phase 2) record assembly after strategy |
| **Depended on by** | `workflow/pipeline_file_mode.py` | FILE mode tool + HITL assembly; TrackedItem wrapping |
| **Depended on by** | `utils/udf_management/registry.py` | `is_input_position` validates each declared contributor index |
| **Depended on by** | `processing/enrichment.py` | `is_input_position` bounds each contributor before lineage reads it |
| **Depends on** | `logging/diagnostics.py` | `envelope.py` marks the state-history truncation notice as framework-internal |
| **Depended on by** | `llm/providers/tools/client.py` | TrackedItem preservation in `_strip_internal_fields` |
| **Depended on by** | `processing/record_processor.py` | (Phase 2) tombstone builder |
| **Depended on by** | `processing/exhausted_builder.py` | (Phase 2) exhausted record builder |
| **Depended on by** | `llm/batch/processing/batch_result_strategy.py` | (Phase 2) batch result assembly |
| **Depended on by** | `workflow/managers/loop.py` | (Phase 2) version correlator |

## Notes

RecordEnvelope is a stateless utility -- all methods are `@staticmethod` and return plain dicts. There is no `RecordEnvelope` instance.

The module does NOT own:
- Framework metadata (`_unprocessed`, `metadata`, `_recovery`) -- callers add these after assembly
- Enrichment (lineage, node_id, target_id) -- `EnrichmentPipeline` handles post-assembly
- Initial source structuring -- `initial_pipeline.py` creates the first `source` namespace
- Observe/passthrough resolution -- `scope_application.py` reads FROM content

### transition() — legal state edges

| From | To | Allowed? |
|------|----|----------|
| `None` (new record) | any | Yes — first write |
| `ACTIVE` | any settled | Yes — normal progression |
| `PROCESSED`, `GUARD_SKIPPED` | `ACTIVE` | Yes — downstream reset |
| any | same state | Yes — idempotent re-application |
| `CASCADE_SKIPPED`, `FAILED`, `EXHAUSTED` | `ACTIVE` | **No** — cascade-blocking states cannot be reset |
| settled | different settled | **No** — cross-settled writes are not valid |

History is capped at 64 entries (oldest drops on overflow). The first truncation for each `action_name` in a process emits a `logger.warning` (`agent_actions.record.envelope`); subsequent truncations for the same action are silent. Schema version bumps when a required key is added to history entries or an existing key changes semantics.
