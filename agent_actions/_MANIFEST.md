# Root Manifest

## Sub-Modules

| Sub-Module | Description |
|------------|-------------|
| [cli](cli/_MANIFEST.md) | Command-line interface for agent-actions. |
| [config](config/_MANIFEST.md) | Workflow configuration loading, validation, and path resolution. |
| [connections](connections/_MANIFEST.md) | Named database connections a workflow reads input from and writes results to. |
| [errors](errors/_MANIFEST.md) | Centralized error exports for agent-actions. |
| [expectations](expectations/_MANIFEST.md) | Declarative output expectations: typed rules, results, and the service that runs them. |
| [guards](guards/_MANIFEST.md) | Guard expression parsing and configuration. |
| [input](input/_MANIFEST.md) | Data ingestion utilities (context loaders, preprocessors, and transformers). |
| [knowledge](knowledge/_MANIFEST.md) | Knowledge bases: sources, chunks, content-addressed indexes and search. |
| [llm](llm/_MANIFEST.md) | LLM runtime connectors for batch/online execution. |
| [logging](logging/_MANIFEST.md) | Agent Actions logging infrastructure. |
| [models](models/_MANIFEST.md) | Unified data models for agent-actions. |
| [output](output/_MANIFEST.md) | Output serialization, schema loading, and response helpers. |
| [processing](processing/_MANIFEST.md) | Shared processing helpers (enrichment, error handling, recovery). |
| [prompt](prompt/_MANIFEST.md) | Prompt rendering, context building, and formatting helpers. |
| [record](record/_MANIFEST.md) | Single authority for record content assembly. |
| [skills](skills/_MANIFEST.md) | Reusable skills and templates for agent workflows. |
| [storage](storage/_MANIFEST.md) | Extensible storage backend module for workflow data persistence. |
| [traces](traces/_MANIFEST.md) | The trace engine: `TraceQuery` and the `TraceStore` port behind `agac traces`. |
| [tune](tune/_MANIFEST.md) | `agac tune`: tune one action's prompt on a few records of its last run, checked on held-back records. |
| [tooling](tooling/_MANIFEST.md) | Documentation generation and IDE tooling (docs site + LSP). |
| [utils](utils/_MANIFEST.md) | Core utilities for Agent Actions. |
| [validation](validation/_MANIFEST.md) | Configuration and workflow validation. |
| [workflow](workflow/_MANIFEST.md) | Workflow orchestration, runners, and schema services. |

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `__init__.py` | Module | Package entry point. Sets `DEFER_PYDANTIC_BUILD=false` (unless it is set already) before any provider SDK is imported, so the SDKs build their response models at import, not in several record threads at once. An SDK imported before `agent_actions` keeps the lazy build; the provider clients cover it with `llm/providers/sdk_models.py`. Re-exports `udf_tool`, `FileUDFResult`, `expectation_check`, `compare_metric` and `is_sandbox_run`, resolved on first access so the import stays light. | - |
| `__version__.py` | Module | Agent Actions version. | - |
