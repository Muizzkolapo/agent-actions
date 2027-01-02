---
title: Configuration
sidebar_position: 1
---

# Configuration

Agent Actions uses a configuration hierarchy with three levels. You set defaults one time and override them where necessary. Thus you do not repeat the same settings in dozens of actions. The more specific level wins. Action settings override workflow defaults, and workflow defaults override project defaults. There is one exception: the settings of a vendor under `vendors:` in the project file override the workflow defaults. See [Vendor Settings](./vendors.md).

The hierarchy works like CSS specificity. Project defaults are the base styles. Workflow defaults are class-level overrides. Action settings are inline styles that have priority.

The diagram shows how the configuration goes from the project level to each action:

```mermaid
flowchart TB
    P[Project: default_agent_config] --> W[Workflow: defaults block]
    W --> V[Project: vendors block]
    V --> A[Action: inline fields]

    style A fill:#07565f,stroke:#07565f,color:#ffffff
```

The most specific level (the inline fields of the action) has the final decision. Thus you can set sensible defaults for the full project, and still customize an individual action when necessary.

## Project Configuration

The `agent_actions.yml` file in the root of your project defines the global settings:

```yaml
# agent_actions.yml
default_agent_config:
  model_name: gpt-6-luna
  model_vendor: openai
  chunk_config:
    chunk_size: 4000
    chunk_overlap: 500

schema_path: schema
tool_path: ["tools"]
seed_data_path: seed_data
seed_data_paths: [shared_seeds]
required_by_default: false

endpoints:                  # OpenAI-compatible servers an action selects with model_vendor
  lab-vllm:
    url: http://gpu-box:8000/v1
    auth: none

tuner_model: gpt-6-luna     # the model that `agac tune` rewrites prompts with

prices:                     # per million tokens; `agac usage` estimates the cost from them
  claude-haiku-5-5:
    input: 0.10
    output: 0.50
    cache_read: 0.01
    batch_discount: 0.5

knowledge:                  # reference text that context_scope.retrieve searches
  help_center:
    sources: [knowledge/help_center/**/*.md]
    index: [keyword]

logging:
  level: WARNING            # console level; the run log keeps every level
  module_levels:
    httpx: INFO             # re-open a logger the framework clamps to WARNING
  file:
    max_bytes: 52428800     # per run file, DEBUG rows stop past this; 0 = no cap
    backup_count: 5         # earlier runs kept as events.1.json ... events.N.json
```

| Field | Description |
|-------|-------------|
| `default_agent_config` | The default settings that all actions inherit, including `chunk_config`. See [Chunking](../data-io/chunking). Only the keys nested here reach an action. Nothing reads a `chunk_config:` at the top level of the file. This block takes the keys that a workflow `defaults:` block takes (see [Defaults](./defaults)). The load refuses any other key. The error names the key, the valid key that it resembles, and all of the valid keys |
| `schema_path` | The directory that contains the output schemas. Required: if it is not set, the load of a schema fails. `agac init` writes `schema_path: schema` |
| `tool_path` | The directories to scan for custom tools |
| `seed_data_path` | The directory for static reference data (default: `seed_data`) |
| `seed_data_paths` | Shared seed folders, relative to the project root. Agent Actions searches them after the folder of the workflow and the folder of the project. See [Seed Data](../context/seed-data#shared-folders) |
| `connections` | Named databases that a workflow reads its input from or writes its results to. Each entry has a `type` (`sqlite`, `duckdb`, `postgres`, `mysql`, `redshift`, `snowflake`, `bigquery` or `databricks`) and the settings of that type. Write each credential as `${NAME}`: the load refuses a credential that is written in the file. See [Databases](../data-io/databases.md#connections) |
| `vendors` | The settings of each vendor: `api_key`, `base_url` and `vendor_params`. Only the actions of that vendor get them. They override the defaults of the workflow and of the project. See [Vendor Settings](./vendors.md) |
| `endpoints` | OpenAI-compatible servers with structured output. Each server has a `url`, an `auth` source and optional `headers`. An action selects one with `model_vendor: <name>`. See [Endpoints](./endpoints) |
| `mcp_servers` | Named MCP servers that a `kind: mcp` action calls. Each server has a `command` and optional `args`, `env` and `cwd`. Write each credential as `${NAME}`. See [MCP Servers](./mcp-servers.md) |
| `knowledge` | Named knowledge bases that an action searches with [`context_scope.retrieve`](../context/context-scope.md#retrieve). Each base has `sources` (file globs, structured files with `path:`, or database queries with `connection:` and `sql:`), an optional `index` (`keyword`, `fuzzy` or both, default `[keyword]`) and an optional `chunk_config` (default `split_method: markdown`, `chunk_size: 200`, `chunk_overlap: 0`). A base does not inherit the `chunk_config` of `default_agent_config`. The indexes are built under `.agac/knowledge/`. See [Knowledge Bases and Retrieval](../../guides/knowledge.md) |
| `prices` | The price of one million tokens for each model. `input` and `output` are required. `cache_read`, `cache_write` and `batch_discount` are optional. `batch_discount` is the part, from 0 to 1, that the provider removes from the price of a batch call. Agent Actions has no built-in prices. [`agac usage`](../cli/usage#estimated-cost) reads this block to estimate a cost. A run does not read it. |
| `tuner_model` | The model that [`agac tune`](../cli/tune.md) uses to rewrite a prompt. The call uses the vendor and the credentials of the tuned action. `--tuner-model` overrides it. If it is not set, the tuner uses the model of the action. A run does not read it. |
| `required_by_default` | When `true`, flat schema fields (`fields:` list) are required, unless they are marked `optional: true`. When `false` (default), they are optional, unless they are marked `required: true`. This applies to the full project. A schema that declares its own `required_by_default` overrides it. |
| `logging` | Logging for each command that runs in the project. `level` is the console level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`, default `INFO`). `module_levels` maps Python logger names to levels. It is the only way to re-open a logger that the framework clamps (`httpx`, `openai`, ...), or to make another logger quiet. `file.max_bytes` and `file.backup_count` set the size and the rotation of the run log. The CLI loads this block when it boots, before any command runs. If an `AGENT_ACTIONS_*` variable is set, it overrides the matching key. `--debug` / `--verbose` / `--quiet` override both. A key under `logging:` that nothing reads (`file.path`, `file.enabled`, `file.level`, `file.format` and any other) configures nothing. The CLI reports such a key on stderr at boot. The run log always writes to `agent_io/logs/events.json` of the workflow. See [Logging](../architecture/logging). |

The load refuses an unknown key inside `default_agent_config:`, `vendors:` and `endpoints:`. Another top-level key that this table does not list configures nothing. A run gives a warning for such a key when it looks like a mistake: a key that looks like one of this table, or a setting of an action, such as `model_name`, which goes under `default_agent_config:`. The run then says what to do: `the key 'vendor' of agent_actions.yml configures nothing; did you mean 'vendors'?`. The run goes on.

A key that looks like no other, for example `team: billing`, gives no warning. To keep a note of your own whatever its name, start its key with `x-`, for example `x-vendor`.

## Workflow Configuration {/* #agentic-workflow-configuration */}

Each workflow YAML file defines defaults and actions. This example shows how a workflow contains model settings, execution modes and action definitions:

```yaml
# agent_config/my_workflow.yml
name: my_workflow
description: "Extract and validate facts"
# version: "1.0.0"  # Optional — for your own bookkeeping

defaults:
  model_vendor: openai
  model_name: gpt-6-luna
  json_mode: true
  granularity: record
  run_mode: batch

actions:
  - name: extract_facts
    intent: "Extract key facts from content"
    prompt: $prompts.extract_facts
    schema: facts_schema
    context_scope:
      observe: [source.*]
```

The top level accepts only these keys, and refuses all other keys. Without this check, a misspelled `defaults:` would be dropped silently, together with each setting in the block:

| Key | Meaning |
|-----|---------|
| `name` | The workflow name (required). It must match the file name without `.yml`. It cannot hold a dot: `report_v2`, not `report.v2` |
| `description` | The workflow description (required) |
| `version` | Optional. For your own bookkeeping |
| `defaults` | The settings that each action inherits |
| `actions` | The actions (required) |
| `tool_path` | The location of the tools of this workflow. It has priority over the default config and over `tool_path` in `agent_actions.yml` |
| `batch_preparation_concurrency` | Optional. The maximum number of batch actions of one step that prepare at the same time (1-50). If you omit it, only `--concurrency-limit` applies. See [Batch preparation concurrency](#batch-preparation-concurrency) |
| `outputs` | Optional. The database tables that the records of an action are written to when `agac run` or `agac retry` finishes with each action complete. Each entry has an `action`, a `connection` and a `table`, and optionally a `mode` (`merge`, `append` or `replace`), a `key` and a `carry` list. See [Databases](../data-io/databases.md#writing-results) |
| `storage` | Maintenance settings: `prompt_trace_retention_runs` and `source_data_ttl_days`. The unit of the first setting is **calendar days**, not runs, although its name says runs. `0` means never prune. If you omit a key, the framework default applies. For traces, the framework default is 10 days, and it does prune |

Model settings, for example `model_vendor`, go under `defaults:`, not at the top level.

Agent Actions reads only this format: a `name` and an `actions` list. A workflow file that has a top-level `agents:` key, or a key that holds an `agents:` list or a list of `agent_type` entries, is in an older format. Each command that loads the workflow refuses such a file with exit code 1. The error names the file and the key. Write the workflow again as a `name:` and an `actions:` list.

### Batch preparation concurrency

`batch_preparation_concurrency` sets the maximum number of batch actions of one step that prepare their requests at the same time. Each batch action holds the records of one input file while it prepares. Thus two batch actions of one step hold two files. Use this key when the records of a step are large and the memory of the machine is small:

```yaml
name: my_workflow
description: "Extract and validate facts"
batch_preparation_concurrency: 1   # one batch action of a step prepares at a time
```

- The value is a whole number from 1 to 50. The load refuses other values, for example `0` or `"1"`.
- It limits only the batch actions that prepare and send their requests. An online, tool or hitl action of the step continues to run beside them. A batch action that collects its results is not limited.
- A batch action gives its place back when it has sent its batch. It does not keep the place while the provider runs the batch: a later run, or `--wait`, collects the results.
- `--concurrency-limit` continues to limit all of the actions of the run. A batch action that waits for its turn does not use one of those places.
- `--concurrency-limit 1` and `--execution-mode sequential` also run one batch action at a time. But they also make an online action wait, or make the batch actions wait for the online action.
- It does not change any answer.

See [Memory while a batch step prepares](../execution/run-modes.md#batch-preparation-memory).

See [Defaults](./defaults.md) for the complete inheritance system.

## Action Configuration

Each action can override any default. If one action must use a different model or run in a different mode, specify those fields on the action:

```yaml
actions:
  - name: extract_facts
    intent: "Extract key facts from content"
    dependencies: [prior_action]  # Input source

    # Model
    model_vendor: openai
    model_name: gpt-6-luna

    # Prompt & Schema
    prompt: $prompts.extract_facts
    schema: facts_schema
    json_mode: true
    context_scope:
      observe: [source.*]

    # Execution
    run_mode: batch
    granularity: record

    # Conditional
    guard:
      condition: "source.content != ''"
      on_false: filter
```

### Core Action Fields

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | A unique action identifier. It uses letters from a to z, digits, `_`, `-`, `.`, `/` and spaces between words |
| `intent` | string | A human-readable description (required) |
| `kind` | string | `llm` (default), `tool`, `hitl` or `mcp` (a tool of an MCP server, see [MCP Servers](./mcp-servers.md)) |
| `dependencies` | list | The upstream actions to wait for |
| `prompt` | string | An inline prompt or a `$store.template` reference |
| `schema` | string | The output validation schema |
| `context_scope` | object | Controls data visibility: `observe`, `drop`, `passthrough`, `seed`, `retrieve`. Each action must declare one. See [Context Scope](../context/context-scope.md) |
| `context_block` | string | Which observed fields the request sends in its context block. `auto` (default) leaves out a field that the prompt prints. `all` sends every field. `none` sends none. See [The context block](../context/context-scope.md#the-context-block) |

### Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `model_vendor` | string | Provider: openai, anthropic, gemini, groq, cohere, ollama_local, ollama_cloud, llamafile, agac-provider |
| `model_name` | string | The model identifier (for example, gpt-6-luna) |
| `api_key` | string | The name of the environment variable for the API key. If no level sets it, the action reads the usual variable of its vendor (see [API Keys](#api-keys)). Set it to use another variable. An `openai` or `ollama_cloud` action with `base_url` must have one. `agac-provider`, `ollama_local`, `llamafile` and a declared endpoint do not use it |
| `base_url` | string | The server URL for `openai`, `llamafile`, `ollama_local` and `ollama_cloud`. For `openai`, it can be any server that speaks the OpenAI chat API, for example `http://localhost:8080/v1`. Preflight refuses it on `anthropic`, `gemini`, `groq` and `cohere` actions |
| `temperature` | float | The LLM temperature (0.0-2.0) |
| `max_tokens` | integer | The maximum number of response tokens |
| `top_p` | float | Top-p (nucleus) sampling (0.0-1.0) |
| `top_k` | integer | The number of most likely tokens that the model selects each token from (1 or more). OpenAI and Groq do not take it. It is not the `top_k` of a `context_scope.retrieve` entry. See [Top-k](#top-k) |
| `stop` | string/list | The stop sequence or sequences that end the generation |
| `frequency_penalty` | float | A penalty for repeated tokens (-2.0 to 2.0). OpenAI, Groq, Cohere, Ollama, `llamafile` and a declared endpoint get it. Cohere takes 0 to 1, and only one of the two penalties |
| `presence_penalty` | float | A penalty for tokens that are already present (-2.0 to 2.0). The same vendors get it. Cohere takes 0 to 1, and only one of the two penalties |
| `seed` | integer | A number that makes the sampling of the model repeatable. Every vendor except Anthropic gets it. It is not `context_scope.seed`. See [Seed](#seed) |
| `reasoning` | string | How much the model reasons before it answers: `off`, `low`, `medium`, `high` or `max`. See [Reasoning](#reasoning) |
| `vendor_params` | object | Other request parameters of the vendor SDK, passed through as written. See [Vendor parameters](#vendor-parameters) |
| `compare` | object | How `agac traces --diff --stats` compares two runs of the action: metrics to leave out, a direction, margin or kind for each metric, the default margin, the gate, `alpha`, `min_pairs` and the correction. An edit runs nothing again. See [The compare: block](../cli/traces.md#the-compare-block) |
| `failure_limit` | object | Stop the run after this action when too many of its checked records are bad: `max_share` (default 0.2), `min_records` (default 20) and `count` (default `[failed, exhausted]`). An edit runs nothing again. See [Stop the run when too many records fail](../cli/run.md#failure-limit) |

:::note[Vendor-Specific Parameter Mapping]
Agent Actions automatically maps the generation parameters (`temperature`, `max_tokens`, `top_p`, `top_k`, `stop`, `seed`) to the API keys of each vendor:
- **OpenAI / Groq**: The parameters go to the API unchanged. They also get `frequency_penalty` and `presence_penalty`, but no Groq model uses them. OpenAI gets `max_tokens` as `max_completion_tokens`, online and in batch, because OpenAI refuses `max_tokens` on its reasoning models (the o-series and gpt-5). An `openai` action with `base_url`, a `llamafile` action and a declared endpoint still send `max_tokens`. They also send `top_k`, which OpenAI and Groq do not take. An OpenAI reasoning model takes only the default temperature, so preflight refuses a `temperature` other than 1 on it: `Action '<a>': model 'o3-mini' is a reasoning model and takes only the default temperature (1), not 0.2.` Some models reason only with some efforts. See [OpenAI models that reason](#openai-models-that-reason).
- **Anthropic**: `stop` → `stop_sequences` (a string value is wrapped in a list). Claude 4.7 and later take only the default `temperature` and `top_p`. They take no `top_k` and no thinking budget (`thinking: {type: enabled, ...}`). The API refuses any other value on every record. Preflight does not refuse it, but warns and gives the fix: `Action '<a>': model 'claude-opus-5-5' takes only the default temperature: Claude 4.7 and later refuse temperature: 0.3 on every record.` To drop a value that an action inherits from `defaults:`, write `temperature: null` on the action. For a thinking budget, write `thinking: {type: adaptive}` in its place.
- **Gemini**: `max_tokens` → `max_output_tokens`, `stop` → `stop_sequences`
- **Cohere**: `top_p` → `p`, `top_k` → `k`, `stop` → `stop_sequences`. Cohere takes a `frequency_penalty` and a `presence_penalty` from 0 to 1, and a `top_k` from 1 to 500. Agent Actions does not send any other value, and preflight warns: `Action '<a>': vendor 'cohere' takes a frequency_penalty from 0 to 1, so agac does not send frequency_penalty: 1.5.` Cohere refuses a request that has both penalties. Agent Actions sends the one in `vendor_params`, or else the first that is not 0, and preflight names the other.
- **Ollama**: `max_tokens` → `num_predict`. The parameters go in the `options` dict. `stop` strings are wrapped in a list.
:::

### Settings a vendor does not take

Each vendor takes some of these settings only. A setting that the vendor does not take has no effect:

| Vendor or model | Settings with no effect |
|-----------------|-------------------------|
| `anthropic`, `gemini`, `groq` | `frequency_penalty` and `presence_penalty` |
| `anthropic` | `seed` |
| `openai` without `base_url`, `groq` | `top_k` |
| Gemini 3.6 and later | `temperature`, `top_p` and `top_k` |
| Every vendor except `anthropic` | `enable_prompt_caching` |

Preflight does not refuse such a setting, but warns: `Action '<a>': vendor 'anthropic' takes no frequency_penalty, so it has no effect.` To drop a value that an action inherits from `defaults:` or from the `default_agent_config:` of the project, write the key with `null` on the action, for example `frequency_penalty: null`. `enable_prompt_caching: false` gives no warning. An `agac-provider`, tool or hitl action gives none, because it sends no request.

### Top-k

With `top_k`, the model selects each token from that number of most likely tokens only. A smaller number gives less random answers. The value is a whole number of 1 or more.

```yaml
actions:
  - name: write_summary
    top_k: 40
```

- **Anthropic, Gemini, Cohere and Ollama** take it. Claude 4.7 and later refuse it on every record, and Gemini 3.6 and later ignore it. Preflight warns for both.
- **An OpenAI-compatible server** gets it in the request body. This is an `openai` action with `base_url`, a `llamafile` action or a declared endpoint.
- **OpenAI and Groq** have no such parameter. Agent Actions does not send it, and preflight warns.

A [`context_scope.retrieve`](../context/context-scope.md#retrieve) entry has a `top_k` of its own: the number of matches that the search returns. Neither of the two changes the other.

### Seed

`seed` is a whole number that the vendor uses for its random choices. With the same seed, the same prompt and the same settings, the vendor tries to give the same answer again. The answer can still be different.

```yaml
actions:
  - name: write_summary
    seed: 7
```

Two other settings have the same name. None of the three changes another:

- **`context_scope.seed`** loads reference data for the prompt. See [Seed Data](../context/seed-data.md).
- **The `seed` of `sandbox.yml`** selects what the mock does in a sandbox run. See [Sandbox](../../guides/sandbox.md#scenario).

Do not set a seed where you want a different answer to the same prompt. In these two cases, one seed can give the same answer again:

- **Versions with one prompt.** Give each version its own seed, for example `seed: "{{ i }}"` when the values of `versions:` are numbers.
- **An `expect:` block that sends the same prompt again.** `repair: retry` does this for a rule failure. `structural: retry`, which is the default, does this for a schema failure. The new answer can have the same fault. Set that key to `auto`, which adds feedback to the prompt. See [Re-roll or steer](../validation/expectations.md#re-roll-or-steer).

An `llm_judge` rule sends the same prompt one time for each of its `votes`. Thus Agent Actions never sends a seed to a judge, online or in batch. This includes a seed in `vendor_params`. The tuner model of [`agac tune`](../cli/tune.md) gets no seed for the same reason.

### Reasoning

`reasoning` sets how much the model reasons before it answers. Some vendors call this thinking. A higher level can give a better answer, but it costs more tokens and more time.

```yaml
defaults:
  model_vendor: openai
  model_name: gpt-6-luna
  reasoning: off

actions:
  - name: find_the_cause
    reasoning: high
  - name: write_summary
    reasoning: null
```

| Value | Result |
|-------|--------|
| `off` | The model does not reason |
| `low`, `medium`, `high` | The level that has the same name at the vendor |
| `max` | The highest level that the model has |
| `null`, or no key | Agent Actions sends no level. The model uses its own default. On an action, `null` drops the level that the action inherits |

Each model has its own levels. This table shows what Agent Actions sends, online and in batch: `reasoning_effort` to OpenAI, Groq and each server with the OpenAI API, `thinking_level` or `thinking_budget` to Gemini, `thinking` to Cohere and `think` to Ollama. Claude gets the level as the `effort` of `output_config`, together with `thinking: {type: adaptive}`. "Refused" means that preflight stops the run:

| Model | `off` | `low` | `medium` | `high` | `max` |
|-------|-------|-------|----------|--------|-------|
| gpt-6-luna, gpt-6-sol, gpt-6.1-terra | `none` | `low` | `medium` | `high` | `max` |
| gpt-6-astra and each later Astra, gpt-6.1-sol, gpt-6.2-sol | Refused | `low` | `medium` | `high` | `max` |
| Each other GPT-6 model, such as gpt-6-cyber | `none` | `low` | `medium` | `high` | `max` |
| gpt-5.2 and later gpt-5 models | `none` | `low` | `medium` | `high` | `xhigh` |
| gpt-5.2-pro | Refused | Refused | `medium` | `high` | `xhigh` |
| gpt-5.1 | `none` | `low` | `medium` | `high` | `high` |
| gpt-5, gpt-5-mini, gpt-5-nano and the o-series | Refused | `low` | `medium` | `high` | `high` |
| gpt-4 and older, and the `gpt-5-chat` models | Sends nothing | Refused | Refused | Refused | Refused |
| Each other name on `openai` | `none` | `low` | `medium` | `high` | `high` |
| Each model on an `openai` action with `base_url`, on `llamafile` and on a declared endpoint | `none` | `low` | `medium` | `high` | `high` |
| claude-opus-5-5, claude-opus-5-6, claude-sonnet-5-6, each Claude Fable and each Claude Mythos | Refused | `low` | `medium` | `high` | `max` |
| claude-sonnet-5-5 | `thinking: {type: between_tools}` | `low` | `medium` | `high` | `max` |
| Each other Claude model from 4.6 on, such as claude-haiku-5-5, and each other name on `anthropic` | `thinking: {type: disabled}` | `low` | `medium` | `high` | `max` |
| Claude 4.5 and older | Sends nothing | Refused | Refused | Refused | Refused |
| `gemini`: gemini-4-neon and gemini-4-hydrogen | Refused | `LOW` | `MEDIUM` | `HIGH` | `XHIGH` |
| `gemini`: Gemma 4 | `MINIMAL` | Refused | Refused | `HIGH` | `HIGH` |
| `gemini`: gemini-3-pro | Refused | `LOW` | Refused | `HIGH` | `HIGH` |
| `gemini`: each other model of Gemini 3 and later, and each other name, such as gemini-flash-latest | Refused | `LOW` | `MEDIUM` | `HIGH` | `HIGH` |
| `gemini`: gemini-2.5-flash and gemini-2.5-flash-lite | A budget of 0 | Refused | Refused | Refused | Refused |
| `gemini`: gemini-2.5-pro | Refused | Refused | Refused | Refused | Refused |
| `gemini`: Gemini 2.0 and older | Sends nothing | Refused | Refused | Refused | Refused |
| `groq`: the openai/gpt-oss models | Refused | `low` | `medium` | `high` | `high` |
| `groq`: meta-models/muse-spark-open | Refused | `low` | `medium` | `high` | `xhigh` |
| `groq`: qwen/qwen3.8-27b | `none` | `low` | `medium` | `high` | `high` |
| `groq`: each other Qwen 3 model | `none` | Refused | Refused | Refused | Refused |
| `groq`: each other name | Sends nothing | Refused | Refused | Refused | Refused |
| `cohere`: Command R, command-a-03-2025, Command A Vision, Command A Translate and Aya | Sends nothing | Refused | Refused | Refused | Refused |
| `cohere`: each other name, such as command-a-plus-05-2026 | `disabled` | 1,024 tokens | 4,096 tokens | 16,384 tokens | No limit |
| `ollama_local` and `ollama_cloud`: gpt-oss | Refused | `low` | `medium` | `high` | `high` |
| `ollama_local` and `ollama_cloud`: each other name | `false` | `low` | `medium` | `high` | `high` |

A dated name, a fine-tuned model and a variant, such as `gpt-6-luna-healthcare`, follow the model they come from.

- **Preflight names the lowest level that works.** For example: `Action '<a>': model 'gpt-5' takes no reasoning: off, only low, medium, high or max.` Thus `off` never becomes a level that costs tokens on a model that this table names. Some models have a lower level of their own, such as `minimal` on gpt-5 and on gemini-3.5-flash-lite. Set it in `vendor_params`, for example `reasoning_effort: minimal`.
- **Gemini 2.5 takes a budget of tokens and no level.** Set the budget with `vendor_params: {thinking_config: {thinking_budget: 2048}}`.
- **Groq models that are not in this table count as models that do not reason.** If such a model reasons, `off` does not stop it. Set its `reasoning_effort` in `vendor_params`.
- **Cohere takes a number of tokens and no level.** Agent Actions chose the three numbers. For another number, set `vendor_params: {thinking: {type: enabled, token_budget: 8192}}`. The thinking counts against `max_tokens`. Preflight warns when `max_tokens` leaves less than 1,000 tokens for the answer.
- **The Ollama server decides for each model other than gpt-oss.** Preflight does not know what these models can do:
  - A model that does not think, such as llama3.2, takes only `off`. The server refuses each other level, and each record fails.
  - A model that thinks, but does not have the level, uses its own default.
  - A model that cannot switch its thinking off uses its lowest level for `off`, which costs tokens.
  - An Ollama server older than 0.17.7 takes a level on gpt-oss only.
- **Do not set the same thing two times.** Preflight refuses `reasoning` together with the vendor's own name for it in `vendor_params` or in its `extra_body`: `reasoning_effort`, `thinking` or `output_config` (Claude), `thinking_config` (Gemini), `thinking` (Cohere) or `think` (Ollama). A part of `thinking_config`, `thinking` or `output_config` is refused too, because it replaces the level. The two can come from different places, for example `defaults:` and the action. Remove one of them, or write `reasoning: null` on the action.
- **Another server gets the level without a check.** Agent Actions does not know the models of a server at `base_url`, of `llamafile` or of a declared endpoint. The server accepts or refuses the level.
- **An OpenAI model that reasons takes no other `temperature` than 1.** See [OpenAI models that reason](#openai-models-that-reason).
- **On Claude, a level other than `off` limits the other settings.** Claude then takes no `temperature` other than 1, no `top_p` below 0.95 and no `top_k`. Preflight refuses each of these on the action and in `vendor_params`, for example: `Action '<a>': with reasoning: low, temperature must be 1 or unset, not 0.3.` It also refuses a `tool_choice` that forces a tool, except on claude-haiku-5-5, claude-opus-5, claude-sonnet-5, claude-fable-5 and claude-mythos-5, which take one. With a forced tool, claude-haiku-5-5 does not think.
- **On Claude, the thinking counts against `max_tokens`.** Agent Actions sends 4096 when no `max_tokens` is set. Preflight warns when a Claude action has a level other than `off` and no `max_tokens`. Set a `max_tokens` with room for the thinking and the answer.
- **Claude 4.5 and older think within a budget, not at a level.** Set the budget in `vendor_params`, for example `thinking: {type: enabled, budget_tokens: 2048}`.
- **A judge or a tuner with its own model gets no level.** This is for an `llm_judge` rule with a `model`, and for `agac tune` with a tuner model. The level is for the model of the action, so the other model uses its own default. `off` is different: the judge and the tuner get it when their model has it. They also get the other settings of the action, such as `temperature`. Preflight checks these settings for the model of the action only.
- **Quotes are not necessary.** YAML reads a bare `off` as `false`, and Agent Actions reads that as `off`. Only in the `range` of `versions:`, write `"off"` in quotes.

An `agac-provider`, tool or hitl action sends no request to a model, so it can inherit any level. The same applies to each action in a [sandbox run](../../guides/sandbox.md).

### Vendor parameters

`vendor_params` passes any other request parameter of the vendor SDK to the vendor, under the name that the SDK uses. Use it for parameters such as a thinking budget or `service_tier`.

```yaml
defaults:
  model_vendor: anthropic
  model_name: claude-haiku-5-5
  max_tokens: 16000
  vendor_params:
    thinking: {type: disabled}

actions:
  - name: write_summary
    vendor_params:
      service_tier: auto
```

The rules:

- **The keys are the SDK's own.** A key is a keyword argument of the request that the SDK sends. For Gemini, a key is a field of `GenerateContentConfig`. For Ollama, a key is an argument of `chat()`. The value goes to the vendor unchanged.
- **Preflight checks each key.** `agac inspect` and `agac run` refuse a key that the request does not take. The error names the action, the key and the valid keys. An unknown key never passes silently.
- **Preflight checks each value and nested name.** The types of the installed SDK tell which values and names are valid. `reasoning_effort: hihg` or `thinking_config: {thinkng_level: LOW}` gives a warning that names the action, the key and the valid values or names. The run goes on, because an older SDK does not know the newest values: `thinking: {type: adaptive}` gives a warning on Anthropic SDK 0.75. Some mistakes give no warning. Cohere's SDK accepts each word and name, and Ollama's SDK accepts each option name. A number or a `true` in quotes, such as `seed: "7"`, also passes, and goes to the vendor as text. agac does not check what is in `extra_body`. It does not check an `openai` action with `base_url`, a `llamafile` action or a declared endpoint.
- **agac sets some keys itself.** Preflight refuses `model`, `messages`, `tools`, `system`, `stream` and `timeout` on every vendor. It also refuses `stream_options` on OpenAI, `request_options` on Cohere and `http_options` on Gemini. Set the timeout with [`request_timeout`](#request-timeout).
- **Preflight checks Anthropic thinking.** With `vendor_params.thinking` on (`enabled` or `adaptive`), the Anthropic API takes `temperature` 1 only, `top_p` of 0.95 or more, no `top_k` and, except on the models that [Reasoning](#reasoning) names, no forced `tool_choice`. Preflight refuses an action that sets one of these otherwise, in its own settings or in `vendor_params`. With `type: enabled`, `budget_tokens` must be below `max_tokens`, which is 4096 when the action sets none; preflight refuses a larger budget unless `extra_headers` sends the interleaved-thinking beta. Only Claude 4.6 and older take a budget. For newer Claude models, use `type: adaptive`.
- **A vendor parameter wins.** A key that agac also sets, for example `temperature` or the default `tool_choice`, takes the value from `vendor_params`. Write it under the name that the vendor uses. For Ollama, a setting is under `options`, for example `options: {seed: 7}`. For Cohere, `top_k` is `k`. For an OpenAI-compatible server, `top_k` goes in `extra_body`.
- **Blocks merge key by key.** An action's `vendor_params` merge over the `vendor_params` of its vendor under [`vendors:`](./vendors.md). Those merge over the `vendor_params` in `defaults:`, and those merge over the `vendor_params` in the `default_agent_config:` of the project. A key at a lower level replaces the same key above it. The other keys above it stay.
- **Some dicts merge too.** Ollama `options` merge into the options that agac sets, so `num_ctx` keeps the `num_predict` that comes from `max_tokens`. `extra_headers`, `extra_query` and `extra_body` merge the same way.
- **A newer parameter goes in `extra_body`.** If the installed SDK does not know a parameter yet, put it under `extra_body` (Anthropic, OpenAI, Groq). The SDK sends `extra_body` as part of the request body.
- **The installed SDK decides the keys.** The valid keys are the ones the installed SDK's request takes. Anthropic SDK 1.0 and later take no `temperature`, `top_p` or `top_k`. agac then sends the `temperature`, `top_p` and `top_k` that you set in `extra_body`, and the API accepts or refuses them.
- **agac sets the Anthropic API version.** Every Anthropic request names version `2023-06-01`, online and in batch, on every SDK version. A newer SDK, such as 2.25, names `2026-10-21` by default, and that version refuses `temperature`, `top_p` and `top_k` on every model. To use another version online, set `vendor_params: {extra_headers: {anthropic-version: "2026-10-21"}}`. Write the header name in lower case, because an older SDK, such as 0.75, sends both versions when the spelling is different. Put the date in quotes, because the request takes only a string. A batch action always uses `2023-06-01`.
- **Batch requests carry the same keys.** In a batch file, `extra_body` joins the request body. `extra_headers` and `extra_query` do not apply. Gemini batch requests put `safety_settings`, `system_instruction`, `tool_config`, `cached_content` and `labels` beside `generation_config`, and every other key in it.
- **An agac-provider action ignores the block.** It accepts any key, so a workflow that you switch to the mock provider keeps its `vendor_params`. Tool and hitl actions send no request, and they ignore an inherited block.
- **An edit counts as a config change.** `vendor_params` is a generation setting, like `temperature`. An edit does not answer the action again. Each run names the edit, and the answers stay until `agac run --rerun <action>`. See [When you edit the workflow](../cli/run.md#when-you-edit-the-workflow).

One example for each vendor:

| Vendor | Example |
|--------|---------|
| `anthropic` | `vendor_params: {thinking: {type: enabled, budget_tokens: 2048}, service_tier: auto}` |
| `openai` | `vendor_params: {service_tier: flex}` |
| `groq` | `vendor_params: {reasoning_format: parsed, service_tier: flex}` |
| `gemini` | `vendor_params: {thinking_config: {thinking_budget: 2048}}` |
| `cohere` | `vendor_params: {safety_mode: CONTEXTUAL}` |
| `ollama_local`, `ollama_cloud` | `vendor_params: {keep_alive: 10m, options: {num_ctx: 8192, repeat_penalty: 1.1}}` |
| `llamafile` and other OpenAI-compatible servers | `vendor_params: {extra_body: {min_p: 0.05}}` |

:::note[Anthropic: the schema tool, and long answers]
In JSON mode, an online Anthropic request offers the schema tool but does not force it. When the tool is forced, some models (for example `claude-haiku-5-5`) return a nested array as one JSON string, and the repair loop cannot fix that. The last line of the request tells the model to call the tool and not to write its answer as text. The model can still sometimes answer in text, often in a ```` ```json ```` block. agac reads JSON from a finished text answer, as it does for the other vendors. Text that is not JSON fails the schema check, and `expect: {repair: auto}` regenerates it. To force the tool, set `vendor_params: {tool_choice: {type: tool, name: <schema>}}`. Some newer models, such as Claude Opus 5.5 and Claude Sonnet 5.5, refuse a forced tool. A batch request sends the same tool in the same way: offered, not forced, unless `vendor_params.tool_choice` forces it. A request with a `max_tokens` above 21,333 streams, because the SDK refuses a request that it expects to take longer than 10 minutes.
:::

:::note[An answer that the output budget cuts off]
A model that thinks first can spend all of `max_tokens` before it writes an answer. The error then names the stop reason, for example `Empty response content from Anthropic API (stop_reason=max_tokens)`. The error is a `ResponseTruncatedError`, which [`retry`](../execution/retry.md) retries. Every vendor reports it the same way. In a batch, the record fails with the same message, and `retry` sends it again. In JSON mode, the record fails with a parse error that names the stop reason, and `expect: {repair: auto}` can regenerate it. A JSON answer that the limit cuts off partway through its text is never completed by guessing the rest. For every vendor, online and in batch, the record fails with a parse error that names the stop reason, for example `The answer was cut off at the output limit (stop_reason=length); raise max_tokens`. The answer of Claude can also be a call of the schema tool. If the limit cuts off this call, the record fails with the same parse error. A JSON answer that the provider stops partway is also a parse error that names the stop reason, online and in batch. The stop can be a content filter, a Gemini `SAFETY` or `RECITATION` block, or an Anthropic `refusal`. An example is `The provider stopped the answer before its end (stop_reason=content_filter); the answer is not complete`. In text mode, the cut-off or stopped text is stored as the model wrote it. To fix the cause, raise `max_tokens`, or lower the thinking budget in `vendor_params`.

An answer of Claude 4.5 or later can also fill the context window of the model. The stop reason is then `model_context_window_exceeded`. agac handles this answer as it handles an answer that `max_tokens` cuts off, online and in batch. But a higher `max_tokens` does not help, so the error gives other advice: `send less text, or use a model with a larger context window`.

Claude Opus 5.6 and Sonnet 5.6 can end an answer with the stop reason `schema_enforcement_failed`, when the text does not fit an output format that you set in `vendor_params`. The record then fails with a parse error that names this stop reason.
:::

:::note[An answer that holds no content]
A response can come back with no answer in it. The record ends in the same way online and in batch:

- **A refusal (OpenAI).** The error quotes the reason, for example `The model refused to answer: I can't help with that.`
- **A blocked prompt (Gemini).** The error names the block reason: `Gemini blocked the prompt (blockReason=SAFETY)`.
- **A stop that is not the model's own.** Examples are a Gemini `SAFETY` stop before any text, and an Anthropic message that holds only a thinking block. The error names the stop reason.

In text mode, the record fails with that error, and `retry` does not send it again. In JSON mode, Agent Actions stores the record with a parse error that holds the same reason, and `expect: {repair: auto}` can regenerate it.

An Anthropic or Gemini answer that the model ended itself with no text in it is an empty answer. In text mode, [`on_empty`](#execution-fields) decides its result. In JSON mode, it is a parse error.
:::

### OpenAI models that reason

An OpenAI model that reasons on a request takes only the default `temperature` and `top_p`, which are 1. The model and its [`reasoning`](#reasoning) level decide:

| Model | When it reasons |
|-------|-----------------|
| The o-series, gpt-5, gpt-5.2-pro, gpt-6-astra and each later Astra, gpt-6.1-sol, gpt-6.2-sol | Always |
| gpt-6-luna, gpt-6-sol, gpt-6.1-terra | Always, unless `reasoning` is `off`. With no level set, they reason |
| gpt-5.1 and later gpt-5 models | Only when `reasoning` is set to a level other than `off` |

A dated name, a fine-tuned model and a variant, such as `gpt-6-luna-healthcare`, follow the model they come from. The `gpt-5-chat` models do not reason. A `reasoning_effort` in `vendor_params` decides in the same way: `none` is `off`.

To set a temperature on gpt-6-luna, turn its reasoning off:

```yaml
defaults:
  model_vendor: openai
  model_name: gpt-6-luna
  temperature: 0.3
  reasoning: off
```

- **Preflight refuses a `temperature` other than 1 on a model that reasons.** It reads `vendor_params` and its `extra_body` first, because a value there wins in the request. The message names the place: `not 0.3 from vendor_params`.
- **Preflight warns of a `top_p` other than 1 on a model that reasons.** It also warns of a `stop` on gpt-6-luna and gpt-6.3-astra, which take none at any effort. A warning does not stop the run, but OpenAI refuses the value on every record.
- **Preflight does not check other GPT-6 models**, such as gpt-6-cyber. OpenAI accepts or refuses their values.

### Execution Fields

| Field | Type | Description |
|-------|------|-------------|
| `run_mode` | string | `online` (default) or `batch`. See [Run Modes](../execution/run-modes.md) |
| `granularity` | string | `record` (default) or `file`. See [Granularity](../execution/granularity.md) |
| `guard` | object | Conditional execution. See [Guards](../execution/guards.md) |
| `is_operational` | boolean | Enables or disables the action (default: true) |
| `on_empty` | string | The result of an empty answer. `warn` (default) fails the record, and the run continues. `error` fails the action. `skip` passes the record through as a tombstone |
| `retry` | object | The retry configuration for transport-layer failures |
| `record_concurrency` | integer | The number of records of an online LLM action that are sent at the same time (1-32, default 1: one at a time). You can also set it in `defaults:` or in the `default_agent_config:` of the project. See [Record concurrency](#record-concurrency) |
| `batch_max_workers` | integer | The number of records that an Ollama action in `run_mode: batch` sends at the same time (1-32, default 1). No other action reads it. You can also set it in `defaults:`. See [Ollama batch](../execution/run-modes.md#ollama-batch) |
| `request_timeout` | number | The number of seconds that one LLM request may take, greater than 0. If a request has no answer after that time, that attempt fails as a network error. [`retry`](../execution/retry.md) retries it like any other network error. When no attempts remain, the record fails and the run names the timeout. If unset (the default), each provider SDK keeps its own timeout. You can also set it in `defaults:` or in the `default_agent_config:` of the project. See [Request timeout](#request-timeout) |
| `context_window` | integer | The number of tokens of prompt that the model reads, greater than 0. A prompt that is estimated as larger fails its record, and Agent Actions does not send it. If unset (the default), Agent Actions uses the window that it knows for the model, or 128,000 tokens for a model that it does not know. You can also set it in `defaults:` or in the `default_agent_config:` of the project. See [Context window](#context-window) |

### Request timeout

`request_timeout` limits each online request to the model. Thus a request that stops answering fails, and does not hold the run indefinitely. Agent Actions passes the value to each provider SDK as the per-request timeout of that SDK:

- `timeout` for each call, for OpenAI, llamafile, declared endpoints, Groq and Anthropic
- the `timeout` of the client, for Cohere and Ollama
- `http_options.timeout` (in milliseconds), for Gemini

The value does not change any answer. Thus a change to the value is not a config edit, and the action keeps the answers that it holds.

```yaml
defaults:
  request_timeout: 120     # every action
  retry: { max_attempts: 3 }

actions:
  - name: long_summary
    request_timeout: 600   # this action may take longer
```

- The OpenAI, Groq and Anthropic SDKs retry a timed-out request two times on their own before they report it. Thus, with those vendors, one attempt can last up to three times `request_timeout`, plus their short backoff.
- On a [declared endpoint](./endpoints.md), the `request_timeout` of an action has priority over the `timeout_seconds` of the endpoint. If the action value is unset, `timeout_seconds` applies.
- The value applies to online requests only. In `run_mode: batch`, the provider runs the batch on its side, and `request_timeout` does not apply. The in-process batch for `ollama_local` and `ollama_cloud` is the exception: each of its requests waits `request_timeout`, or 600 seconds if the value is unset. See [Ollama batch](../execution/run-modes.md#ollama-batch).

### Context window

Before Agent Actions sends a prompt, it estimates the size of the prompt as the number of characters divided by 4. If the estimate is larger than the context window of the model, the record fails, and Agent Actions does not send the prompt. Agent Actions knows the window of many models. For example, the current Claude models (Claude Fable 5.2, Opus 5.5, Sonnet 5.5 and Haiku 5.5) read 1,000,000 tokens, and Claude Haiku 4.5 reads 200,000. For a model that it does not know, Agent Actions uses 128,000 tokens.

`context_window` sets the window, in tokens. It has priority over the window that Agent Actions knows for the model:

```yaml
defaults:
  context_window: 200000     # every action
actions:
  - name: assess_scope
    context_window: 400000   # this action
```

- The value is a whole number greater than 0.
- It applies online and in `run_mode: batch`, and to the judge calls of the action.
- It changes only this check. Agent Actions does not send the value to the provider. A prompt that is larger than the real window of the model fails at the provider.
- It does not change any answer. Thus a change to it keeps the answers that an action holds.
- To send a record that is too large for the window, split its longest field into parts with [`chunk_config.field`](../data-io/chunking.md#split-one-field-of-a-record).

### Record concurrency

`record_concurrency` lets an online LLM action send up to that number of records at the same time. The action does not wait for each answer before it sends the next record. Each record gets a checkpoint as soon as its answer arrives. The output of the action keeps the input order.

In a sequential run, Ctrl-C stops all new requests. The run waits for the records that it already sent, keeps their answers and then stops. A record that needs one more request, for a repair, a judge or a retry, is left for the next run. Thus a resumed run sends only the records that have no answer. One action is different: it sends one record at a time and runs a function of your project (an `@expectation_check`, a guard UDF or a `dispatch_task`). That function runs on the thread that loaded it, so Ctrl-C stops the action at once, and the answer that is on its way is lost. In a parallel run (`--execution-mode parallel`, or chosen automatically), Ctrl-C does not reach an action that is running, with or without this key. The action continues to send its records, up to `record_concurrency` at a time, until it ends. In the two modes, a second Ctrl-C stops agac at once, and the answers that are on their way are lost.

```yaml
defaults:
  record_concurrency: 4    # every online LLM action
```

- The maximum number of requests in flight is `--concurrency-limit` (actions at the same time) times `record_concurrency`, times `votes` for an `llm_judge` that sets it. Choose the value to suit the rate limit of your provider. If one record gets a 429, only that record retries, and the other records continue to send.
- The load refuses it on a tool or hitl action, and on an action that runs in `run_mode: batch`. If one of those actions inherits it from `defaults:`, the action ignores it.
- An Ollama action in `run_mode: batch` sends its records from the Agent Actions process, and does not read `record_concurrency` either. Its setting is `batch_max_workers`. See [Ollama batch](../execution/run-modes.md#ollama-batch).
- It does not change any answer. Thus a change to it keeps the answers that an action holds.
- Above 1, a `judge_budget` can be spent two times on one value, when two records judge that value at the same moment.

:::note[Granularity Constraints]
- **File granularity** is supported for tool and HITL actions (`kind: tool`, `kind: hitl`)
- **Guards** are supported with File granularity. The guard is evaluated for each record before the action receives the file. The guard uses the record as stored, not the view that `context_scope` shapes. Thus a field that the action drops can still answer a clause. See [Guards](../execution/guards.md).
:::

### Input Source

A workflow can replace the default `staging/` input with a local folder and an optional file-type filter, with the answer of a web API, or with the rows of a database query. `data_source` goes under `defaults:`, where the first actions of the workflow read it. The loader refuses it on an action:

```yaml
defaults:
  data_source:
    type: local
    folder: ./data
    file_type: [json]
```

A workflow can also read its input from a web API with `type: api`. The run sends one GET request to `url`, with the `query` parameters and the `headers` that you give. The URL must start with `http://` or `https://`. The answer must be JSON, at most 10 MB, and must arrive in 30 seconds. A JSON list gives one record for each item. Any other JSON value gives one record. `file_type` takes only `json`.

```yaml
defaults:
  data_source:
    type: api
    url: https://api.example.com/tickets
    query: {status: open}
    headers: {Accept: application/json}
```

The run keeps the answer in `agent_io/_remote_cache/api/`, one file for each action that reads it. Later runs read that file and do not call the API again. A change to `url`, `query` or `headers` calls the API again. To call the API again with the same settings, delete `agent_io/_remote_cache/api/`. If the file does not hold a JSON list, or the run cannot read it, the run calls the API again, writes the file again and logs a warning.

To read the rows of a query, set `type: database`, a `connection` from `connections:` and a `sql` query. See [Databases](../data-io/databases.md#reading-input).

### Validation Fields

| Field | Type | Description |
|-------|------|-------------|
| `json_mode` | boolean | Enables structured JSON output |
| `expect` | object | The output expectations and their enforcement policy (see [AI Expectations](../validation/expectations.md)) |

### Tool Action Fields

| Field | Type | Description |
|-------|------|-------------|
| `impl` | string | The Python function name (required for `kind: tool`) |
| `terminal` | boolean | The action is a sink: it declares no `schema`, passes its records on unchanged and has no readers (see [Sink Actions](../../guides/custom-tools.md#terminal)) |
| `args` | object | Keyword arguments passed to the tool function as written. Preflight checks each name against the function's parameters (see [Settings from the Workflow](../../guides/custom-tools.md#args)) |

Tool actions support `Record` and `File` granularity. With File granularity, the tool can process all records at the same time. This permits operations such as deduplication, aggregation and batch exports.

To call a tool of an MCP server in place of a Python function, use `kind: mcp`. See [MCP Servers](./mcp-servers.md).

## Vendor Support

The vendor name for Gemini is `gemini`. The name `google` is an alias for it.

| Vendor | `model_vendor` | Batch API | Example Models |
|--------|----------------|-----------|----------------|
| OpenAI | `openai` | ✅ | gpt-6.2-sol, gpt-6-luna |
| Anthropic | `anthropic` | ✅ | claude-sonnet-5-5, claude-haiku-5-5 |
| Gemini | `gemini` | ✅ | gemini-3.8-flash, gemini-3.5-flash-lite |
| Groq | `groq` | ✅ | openai/gpt-oss-120b |
| Cohere | `cohere` | ❌ | command-a-plus-05-2026 |
| Ollama (local) | `ollama_local` | ✅ | qwen3:8b |
| Ollama (cloud) | `ollama_cloud` | ✅ | gpt-oss:120b-cloud |
| llamafile | `llamafile` | ❌ | any GGUF model that the server loads |
| Mock (no network, no key) | `agac-provider` | ✅ | any name. The answers come from the schema and the expectation rules of the action. See [Testing rules with the mock provider](../validation/expectations.md#testing-rules-with-the-mock-provider) |

### Named local runtimes

`model_vendor: llamafile` sends the action to a llamafile server at `http://localhost:8080/v1` with no API key. To use another address, set `base_url` on the action. A `llamafile` action and an `openai` action can run in the same workflow. Each one reaches its own server.

```yaml
actions:
  - name: classify_local
    model_vendor: llamafile
    model_name: local
  - name: summarize_cloud
    model_vendor: openai
    model_name: gpt-6-luna
```

A `llamafile` action sends no key, even when the project defaults set `api_key`. To reach a server started with `--api-key`, use `model_vendor: openai` with `base_url` (see below).

Preflight checks what the runtime can run. Preflight refuses batch mode:

```
Action 'classify_local': vendor 'llamafile' does not support run_mode: batch.
Set run_mode: online.
```

A JSON action with no schema gets a warning, because llamafile does not enforce `json_object` output. The run continues:

```
Action 'classify_local': vendor 'llamafile' does not enforce json_object output.
Add a schema to this action.
```

The llamafile values were measured on llamafile 0.10.6.

### OpenAI-compatible servers

To send an `openai` action to a server that speaks the OpenAI chat API, set `base_url` on the action. Examples of such servers are llamafile, LM Studio and vLLM. Each action uses its own `base_url`. An action with no `base_url` of its own uses the `base_url` of `openai` under [`vendors:`](./vendors.md). If there is none, it inherits the value in the workflow `defaults:` block, like each other model field. An action with none of these continues to use the OpenAI endpoint. Thus one run can mix a local server and OpenAI:

```yaml
actions:
  - name: classify_local
    model_vendor: openai
    model_name: local
    base_url: http://localhost:8080/v1
    api_key: LOCAL_KEY        # the server may ignore it, but the env var must be set
  - name: summarize_cloud
    model_vendor: openai
    model_name: gpt-6-luna
```

:::warning[CAUTION]
An `openai` action with `base_url` must use `run_mode: online`. Only OpenAI serves the Batch API. The local servers return HTTP 404 for `/v1/batches`. Preflight refuses the combination:

```
Action 'classify_local': vendor 'openai' with base_url does not support run_mode: batch.
Set run_mode: online.
```
:::

An `openai` action with `base_url` must also have an `api_key`, on the action, in the defaults or beside the `base_url` under `vendors:`. Agent Actions does not use `OPENAI_API_KEY` there, because your OpenAI key would go to the other server. If the action has no `api_key`, the load refuses it:

```
Action 'classify_local': vendor 'openai' sends its requests to the server at base_url, and no api_key is written for that server
```

The same rule applies to an `ollama_cloud` action with `base_url`.

:::warning[CAUTION]
The `anthropic`, `gemini`, `groq` and `cohere` clients always call the endpoint of their own vendor. Preflight refuses `base_url` on those actions:

```
Action 'summarize': vendor 'anthropic' does not send requests to base_url.
Remove base_url, or set model_vendor: openai for an OpenAI-compatible server.
```

Tool and `hitl` actions send no request. Thus a `base_url` that they inherit from `defaults:` is permitted.
:::

:::note
Without a schema, the client asks for `response_format: json_object`. Some local servers do not enforce that format, and return prose or values of the wrong type. Schema output uses the `json_schema` format. llamafile 0.10.6 enforced this format in each measured run.
:::

For an action on such a server, give the action a schema.

## Environment Variables

Agent Actions references environment variables by name. This keeps secrets out of your configuration files.

### API Keys

Each action reads the usual variable of its own vendor. You do not write `api_key` for it:

| Variable | Provider |
|----------|----------|
| `OPENAI_API_KEY` | OpenAI |
| `ANTHROPIC_API_KEY` | Anthropic |
| `GEMINI_API_KEY` | Google Gemini |
| `COHERE_API_KEY` | Cohere |
| `OLLAMA_API_KEY` | Ollama Cloud |
| `GROQ_API_KEY` | Groq |
| `OLLAMA_HOST` | Ollama local server (default: `http://localhost:11434`) |

To use another variable, set `api_key` to its name, not to the key:

```yaml
api_key: TEAM_OPENAI_KEY  # Uses $TEAM_OPENAI_KEY from environment
```

An `api_key` in `default_agent_config:` or in `defaults:` goes to every action below it, also to an action on another vendor. If a workflow uses two vendors, do not set it there. Set it under [`vendors:`](./vendors.md), which gives each vendor its own key.

`agac-provider`, `ollama_local` and `llamafile` take no key. If the variable of an action is not set, `agac run` stops before the first request. The error names the variable, the action and the vendor.

An `api_key` in the project file or in `defaults:` reaches the actions of every vendor. Preflight warns when an action sends the variable of another vendor in the table: `Action 'review' sends the key in OPENAI_API_KEY to vendor 'anthropic', but OPENAI_API_KEY is the usual variable of vendor 'openai'.` To fix it, write the name of the right variable in `api_key` on the action. A variable name of your own gives no warning. An action with a `base_url` gives none, because preflight does not know which key that server takes. The same is true when a variable such as `OPENAI_BASE_URL` names another server.

### Runtime Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `AGENT_ACTIONS_LOG_LEVEL` | INFO | The console log level (DEBUG, INFO, WARNING, ERROR, CRITICAL). When set, it overrides `logging.level` in `agent_actions.yml`. |
| `AGENT_ACTIONS_DEBUG` | 0 | Set to `1` to run the console at DEBUG level |
| `AGENT_ACTIONS_LOG_MAX_BYTES` | 52428800 | The limit for the DEBUG rows written to each run log file. Past this limit, the DEBUG rows stop. `0` means no cap. Overrides `logging.file.max_bytes`. |
| `AGENT_ACTIONS_LOG_RETAIN_RUNS` | 5 | The number of earlier run logs that are kept. Overrides `logging.file.backup_count`. |
| `AGENT_ACTIONS_BATCH_MAX_REQUESTS` | the limit of the provider | The maximum number of requests in one [judge batch](../validation/expectations.md#judging-in-batch). It replaces the limit of each provider: 100,000 for Anthropic, 50,000 for OpenAI, Groq and each provider that states no limit. Only judge batches read it. A main batch does not. A value below 1, or a value that is not an integer, stops the run. This occurs when Agent Actions assembles the workflow, before it sends a batch. |
| `AGAC_RECORD_LIMIT` | unset | Limits each action to this number of records for each input file. It overrides a larger `record_limit`, and it applies to actions that set none. If both are set, [`--record-limit`](../cli/run#running-a-project-smaller-than-it-is) has priority, and it can raise this value as well as lower it. It is for a cheap run of a project from outside the project, for example a smoke check or a quick sanity pass. On a workflow that you already ran, it is not read-only. A limit smaller than the number of records that a completed action already processed differs from the limit that the action stored. So the action runs again under this limit, and its output is rewritten to the smaller set. A value at or above the number that an untruncated run processed cannot cut anything, and does not change the action. That needs a run that can say what it processed. A run that lost an input file to an error keeps the coarse rule. Such a run runs again on any change. When the stored output matters, unset the variable or use a scratch project. An action that actually drops records logs a warning that names this variable, because a truncated run otherwise looks complete. An action that had nothing to drop logs no warning. A value below 1, or a value that is not an integer, fails. It is not ignored. The check occurs while the workflow is assembled. Thus it stops any command that loads the workflow, including read-only commands such as [`agac inspect`](../cli/inspect). An empty or blank value reads as unset, because that is what a shell means by `AGAC_RECORD_LIMIT=`. It never excludes a record that [`agac retry`](../cli/retry) runs again, because retry selects by id. |
| `AGAC_FILE_LIMIT` | unset | Stops each action after this number of input files. It overrides a larger `file_limit`, and it applies to actions that set none. It counts the files that the action processed. Thus a file that fails does not use the budget. If both are set, [`--file-limit`](../cli/run#running-a-project-smaller-than-it-is) has priority, and it can raise this value as well as lower it. It is the other axis of the same job. `AGAC_RECORD_LIMIT` makes each file smaller, and this variable reduces the number of files that are read. A run is proportional to both. On a workflow that you already ran, it is not read-only, for the same reason. The limit that it applies differs from the limit that the completed actions stored, so they run again under it. The files that the shorter walk does not reach keep the output that the earlier run wrote there. Thus the result is the old output with the walked files replaced, not a smaller fresh copy. An action whose walk actually stops early logs a warning that names this variable. An action that reached each file logs no warning. A value below 1, or a value that is not an integer, fails. It is not ignored, and it fails before any action starts. The walk does not read a file limit until a file is processed. So the check occurs while the workflow is assembled, and it also stops read-only commands such as [`agac inspect`](../cli/inspect). An empty or blank value reads as unset. It never restricts [`agac retry`](../cli/retry), which walks each file that holds a record that it named. |

## Directory Structure

Agent Actions uses a structure with two levels: **project-level** assets that all workflows share, and **workflow-level** assets that are specific to each domain:

```
project/
├── agent_actions.yml           # Project config
├── .agac/knowledge/            # Built knowledge indexes (generated, keep .agac/ out of git)
│
├── # ════════════════════════════════════════════════════════
├── # PROJECT-LEVEL (shared across all workflows)
├── # ════════════════════════════════════════════════════════
├── schema/                     # Output schemas (folder named by schema_path)
├── tools/                      # Custom tools (shared)
├── prompt_store/               # Shared prompt templates (optional)
├── knowledge/                  # Source files of the knowledge bases (optional)
│
├── # ════════════════════════════════════════════════════════
├── # WORKFLOW-LEVEL (domain-specific)
├── # ════════════════════════════════════════════════════════
└── agent_workflow/
    └── my_workflow/
        ├── agent_config/
        │   └── my_workflow.yml # Agentic workflow definition
        ├── agent_io/
        │   ├── staging/        # Input data (starting point)
        │   ├── store/          # SQLite database holding every action's output
        │   ├── retrieve/       # Indexes of the action records that a retrieve entry searches (generated)
        │   └── logs/           # events.json, run_results.json
        ├── schema/             # Workflow-level schemas (optional)
        ├── seed_data/          # This workflow's own reference data
        └── prompt_store/       # Domain-specific prompts (optional)
```

### Asset Location Summary

| Asset | Project Level | Workflow Level | Notes |
|-------|--------------|----------------|-------|
| **Schemas** | `schema/` | `workflow/schema/` | Either or both. A schema name must be unique across all of them |
| **Tools** | `tools/` and the other folders in `tool_path` | — | Found through `tool_path`. The `tool_path` of a workflow has priority |
| **Prompts** | `prompt_store/` | `workflow/prompt_store/` | Either or both. Searched recursively |
| **Seed Data** | `seed_data/` and the folders of `seed_data_paths` | `workflow/seed_data/` | Searched in that order, workflow first. A shared file exists one time. See [Seed Data](../context/seed-data#shared-folders) |
| **Input/Output** | — | `workflow/agent_io/` | Always workflow-level. `agent_io/retrieve/` holds the indexes of the [records of an earlier action](../../guides/knowledge.md#retrieve-from-an-earlier-action) that a `retrieve` entry searches |
| **Knowledge bases** | `knowledge/<base>/` by convention, and the paths that `knowledge:` names | — | Declared in `agent_actions.yml`. Indexes are built in `.agac/knowledge/<base>/`. See [Knowledge Bases and Retrieval](../../guides/knowledge.md) |

This structure keeps your workflows organized and permits reuse. Shared schemas make sure that data contracts are consistent. The seed folder of a workflow customizes that workflow. A shared seed folder holds what each workflow reads.

## See Also

- [Defaults](./defaults.md) — Configuration inheritance system
- [Vendor Settings](./vendors.md) — One place for the key, the server and the request parameters of each vendor
- [Templates](./templates.md) — Template-based configuration
- [Run Modes](../execution/run-modes.md) — Batch vs online execution
- [Granularity](../execution/granularity.md) — Record vs file processing
