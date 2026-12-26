# Batch Manifest

## Sub-Modules

| Sub-Module | Description |
|------------|-------------|
| [core](core/_MANIFEST.md) | Core batch components: constants, models, and metadata helpers. |
| [infrastructure](infrastructure/_MANIFEST.md) | Batch infrastructure: client resolution, context management, registry. |
| [processing](processing/_MANIFEST.md) | Batch processing: result processing, reconciliation, and task preparation. |
| [services](services/_MANIFEST.md) | Batch services: focused service classes for batch operations. |

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `batch_cli.py` | Module | CLI commands for batch processing operations. `batch status` and `batch retrieve` load the workflow config and pass the action's config to the service, so the provider is asked with the action's `api_key`; a config that does not load (a limit variable that is not an integer included), or has no such action, gives a warning, the vendor's own key variable and, for `retrieve`, the raw answers. `status` and `retrieve` take the workflow as `-w/--workflow` and the action as `-A/--action`. | llm.batch |
| `service.py` | Module | Shared batch utilities (registry manager factory). | llm.batch |
