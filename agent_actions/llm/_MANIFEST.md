# LLM Manifest

## Overview

LLM integrations provide both batch and online execution paths, vendor profile
configuration, and a growing set of provider adapters (OpenAI, Anthropic, Claude,
Cohere, etc.).

**[> Architecture Deep Dive (ARCHITECTURE.md)](ARCHITECTURE.md)** — full context graph with record flow, schema pipeline, prompt assembly, error handling, provider comparison, and observability.

## Sub-Modules

| Sub-Module | Description |
|------------|-------------|
| [batch](batch/_MANIFEST.md) | Batch execution helpers, CLI entrypoints, and services for running workflows as jobs. |
| [config](config/_MANIFEST.md) | Shared vendor configuration utilities. |
| [providers](providers/_MANIFEST.md) | Provider-specific clients, failure injection, usage tracking, and tooling. |
| [realtime](realtime/_MANIFEST.md) | Online runner utilities, context handlers, and invocation services. |

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `side_calls.py` | Module | Side calls: the model requests an action makes besides its main one, whatever feature asks (`llm_judge` is one requester). `SideCall` is one request: its kind, a stable `key` naming what it decides, the prompt, an optional model and how many independent `copies` to run; `request_config` is the action's config as each copy is sent under it, online or in a batch (text mode, `_request_varies_per_record` so no prompt-cache mark, no seed, the model if given; `for_model` then drops the `reasoning` level, and keeps `off` where that model has it). `without_seed` takes the seed out of a config, also one in `vendor_params`: with one seed, the copies would be one answer. `SideReplies` is what the copies answered, in order (None for one that answered nothing), or the `error` of a call a batch could not answer. A `SideCallExecutor` runs a call the way the action's run mode says, and the requester is handed one without knowing which: `OnlineSideCalls` makes each copy's call now through `ClientInvocationService.invoke_client` (as `<action>_<kind>`), copies in parallel, each on a pool thread in a copy of the caller's context so its model call is logged against the action that asked, and raises what the client raises; `HeldSideCalls` holds each call back by key and answers None, for a batch run to send (`llm.batch.services.side_batch`). `OnlineSideCalls.run` makes its copies under `usage_tracker.counted_as(call.kind)`, so a side call's usage is summed under its own kind, whatever kind that is. | `llm.realtime`, `output` |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `AgentManager.get_agent_paths()` | `agent_actions.yml` | Reads | — |
| `AgentManager.get_agent_paths()` | `agent_config/{workflow}.yml` | Reads | — |
| `ClientInvocationService.invoke_client()` | `.env` | Reads | `actions[].model_vendor` |
| `ToolClient.invoke()` | `tools/{workflow}/*.py` | Reads | `actions[].impl` |
| `api_key_env_var()` | `.env` | Reads | the vendor's key variable, such as `OPENAI_API_KEY` |
| `create_dynamic_agent()` | `schema/{workflow}/{action}.yml` | Reads | `actions[].schema` |
| `OutputHandler.save_main_output()` | `agent_io/target/{action}/` | Writes | — |
| `BatchSubmissionService.submit_batch_job()` | `agent_io/staging/` | Reads | — |
| `BatchSubmissionService.submit_batch_job()` | `agent_io/target/{action}/` | Writes | — |
| `BatchSubmissionService.submit_batch_job()` | `agent_io/store/{workflow_name}.db` | Writes | — |
| `BatchRetrievalService.retrieve_results()` | `agent_io/target/{action}/` | Writes | — |
| `batch_cli` | `agent_actions.yml` | Reads | — |

**Internal only**: `VendorType`, `BatchJobEntry`, `SubmissionResult`, `BatchContextManager`, `BatchRegistryManager`, `BatchContextMetadata`, `BatchTaskPreparator`, `BatchClientResolver`, `ContextService`, `PromptService`, `CLIENT_REGISTRY` -- no direct project surface.

## Dependencies

| Package | Direction | Why |
|---------|-----------|-----|
| `workflow` | inbound | Workflow executor invokes batch and online runners |
| `expectations` | inbound | `expectations.judge` makes each `llm_judge` call as a `side_calls.SideCall` on a `SideCallExecutor` |
| `cli` | inbound | CLI commands dispatch to batch_cli and realtime handlers |
| `prompt` | outbound | Uses MessageBuilder and PromptPreparationService for prompt assembly |
| `processing` | outbound | Uses UnifiedProcessor and BatchResultStrategy for result processing |
| `config` | outbound | Reads vendor profiles and project paths from config utilities |
| `config` | inbound | `ConfigManager.get_user_agents` validates the project's `endpoints:` block with `llm.config.endpoints.load_project_endpoints` and its `vendors:` block with `llm.config.vendor_settings.parse_vendor_settings` |
| `output` | outbound | Uses ResponseSchemaCompiler and FileWriter for output handling |
| `input` | outbound | Uses loaders and preprocessing for batch data preparation |
| `storage` | outbound | Persists batch registry and result dispositions via StorageBackend |
