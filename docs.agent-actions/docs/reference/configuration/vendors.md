---
title: Vendor Settings
description: Give each vendor its own key, server and request parameters in one place
sidebar_position: 3
---

# Vendor Settings

The `vendors:` block of `agent_actions.yml` holds the settings of each vendor. Only the actions of that vendor get them. This project uses two vendors:

```yaml
# agent_actions.yml
vendors:
  anthropic:
    api_key: TEAM_CLAUDE_KEY      # the name of the variable, not the key
    vendor_params:
      service_tier: auto
  openai:
    api_key: TEAM_OPENAI_KEY
    vendor_params:
      reasoning_effort: low
```

```yaml
# agent_workflow/tickets/agent_config/tickets.yml
name: tickets
description: "Summarize and sort support tickets"

actions:
  - name: summarize
    intent: "Summarize the ticket"
    model_vendor: anthropic       # gets TEAM_CLAUDE_KEY and service_tier
    model_name: claude-haiku-5-5
    prompt: "Summarize this ticket: {{ source.text }}"
    schema: {summary: string}
    context_scope:
      observe: [source.text]

  - name: sort
    intent: "Find the topic of the ticket"
    model_vendor: openai          # gets TEAM_OPENAI_KEY and reasoning_effort
    model_name: gpt-6-luna
    prompt: "Name the topic of this ticket: {{ source.text }}"
    schema: {topic: string}
    context_scope:
      observe: [source.text]
```

If each key is in the [usual variable](./index.md#api-keys) of its vendor, leave out `api_key`.

To check the keys, run `agac inspect -w tickets`. If the variable of an action is not set, the command names the action and the variable.

## Which value wins

The value on the action wins, then the value under `vendors:`, then the value in `defaults:`, then the value in `default_agent_config:`.

**The action wins over `vendors:`.** With the project file above, this action reads `SORT_KEY`:

```yaml
actions:
  - name: sort
    model_vendor: openai
    api_key: SORT_KEY
```

**`vendors:` wins over the defaults.** With the project file above, the OpenAI actions of this workflow read `TEAM_OPENAI_KEY`:

```yaml
defaults:
  model_vendor: openai
  api_key: OLD_KEY                # loses
```

The load gives a warning:

```
The defaults of workflow 'tickets' write api_key for vendor 'openai', but other values under vendors.openai in agent_actions.yml win. Write a value on the action that needs it, or remove it from the defaults.
```

For this warning, the load looks only at the vendor that the defaults name. If only the actions name a vendor, a key in `defaults:` that loses gives no warning. A value in `default_agent_config:` that loses gives no warning either.

**`vendor_params` join key by key.** Each parameter follows the same order:

```yaml
# agent_actions.yml
vendors:
  openai:
    vendor_params: {reasoning_effort: low, seed: 7}
```

```yaml
defaults:
  model_vendor: openai
  vendor_params: {seed: 1, service_tier: flex}

actions:
  - name: sort
    vendor_params: {reasoning_effort: high}
```

The request of `sort` has `reasoning_effort: high` from the action, `seed: 7` from `vendors:` and `service_tier: flex` from `defaults:`.

## Limits

**`vendor_params` win over a key of agac.** One such key is `temperature`. The action below writes `0.9`. If `vendors:` has `vendor_params: {temperature: 0}` for `groq`, the request has `0`:

```yaml
actions:
  - name: write_title
    model_vendor: groq
    temperature: 0.9              # loses to vendor_params
```

To send `0.9`, write `vendor_params: {temperature: 0.9}` on the action.

**A key in the defaults still goes to the other vendors.** An `api_key` in `defaults:` or in `default_agent_config:` goes to each vendor that has no `api_key` under `vendors:`. In this project, the Claude actions send the OpenAI key:

```yaml
# agent_actions.yml
default_agent_config:
  api_key: OPENAI_API_KEY         # delete this line
vendors:
  openai:
    api_key: TEAM_OPENAI_KEY
```

Delete that line. Then the Claude actions read `ANTHROPIC_API_KEY`. An older `agac init` wrote this line in each new project.

**A key goes only to its own server.** The `api_key` under `vendors:` belongs to the `base_url` beside it. With no `base_url` beside it, the key belongs to the server of the vendor. An action with a `base_url` from another place does not get the key. Write the key of that server on the action:

```yaml
actions:
  - name: sort_local
    model_vendor: openai
    model_name: local
    base_url: http://localhost:8080/v1
    api_key: LOCAL_KEY
```

:::warning[CAUTION]
The `vendor_params` under `vendors:` still go to that server. Do not write a secret in them. agac reads no `${NAME}` in them.
:::

A `base_url` in the defaults also keeps the key away, unless `vendors:` has its own `base_url`. To drop it, write `base_url: null` on the action. The action then uses the server of the vendor, and gets the key under `vendors:`.

### What you can write

| Setting | Meaning |
|---------|---------|
| `api_key` | The name of the environment variable that holds the key: `NAME` or `${NAME}` |
| `base_url` | The URL of another server. Write the URL itself, because agac reads no `${NAME}` here. If the vendor takes a key, write `api_key` beside it. Thus no key from the defaults goes to that server. An `api_key` that you write on an action still goes there, unless the action writes its own `base_url` |
| `vendor_params` | Request parameters of the vendor. See [Vendor parameters](./index.md#vendor-parameters) |

Write all other settings, for example `model_name`, in `defaults:` or on the action.

The load refuses a mistake in the block, and names the vendor and the setting. These are mistakes:

- A vendor name or a setting that agac does not know.
- An `api_key` or a `base_url` that is empty or `null`.
- A setting that the vendor does not use, for example `base_url` for `anthropic`.

## Each vendor

These parts name some of the `vendor_params` of each vendor. For their values, see the table in [Vendor parameters](./index.md#vendor-parameters).

### OpenAI (`openai`)

- **Key:** `OPENAI_API_KEY`.
- **Batch:** Yes, but not with a `base_url`.
- **Its own settings:** `reasoning_effort` and `service_tier` in `vendor_params`. With `base_url`, the requests go to a server that speaks the OpenAI chat API. See [OpenAI-compatible servers](./index.md#openai-compatible-servers).

### Anthropic (`anthropic`)

- **Key:** `ANTHROPIC_API_KEY`.
- **Batch:** Yes.
- **Its own settings:** `thinking` and `service_tier` in `vendor_params`. `enable_prompt_caching` is not in `vendors:`. Write it on the action or in `defaults:`. See [Prompt Caching](../prompts/prompt-caching.md).

### Gemini (`gemini` or `google`)

- **Key:** `GEMINI_API_KEY`.
- **Batch:** Yes.
- **Its own settings:** `thinking_config` and `safety_settings` in `vendor_params`.

### Groq (`groq`)

- **Key:** `GROQ_API_KEY`.
- **Batch:** Yes.
- **Its own settings:** `reasoning_effort` in `vendor_params`.

### Cohere (`cohere`)

- **Key:** `COHERE_API_KEY`.
- **Batch:** No.
- **Its own settings:** `k` and `safety_mode` in `vendor_params`.

### Ollama (`ollama_local` and `ollama_cloud`)

- **Key:** `OLLAMA_API_KEY` for `ollama_cloud`. `ollama_local` takes no key.
- **Batch:** Yes. Ollama has no batch API, so agac sends the requests itself. See [Ollama batch](../execution/run-modes.md#ollama-batch).
- **Its own settings:** `base_url`, and `think`, `keep_alive` and `options` in `vendor_params`. `batch_max_workers` is not in `vendors:`. Write it on the action or in `defaults:`.

### llamafile (`llamafile`)

- **Key:** None.
- **Batch:** No.
- **Its own settings:** `base_url`, if the server is not at `http://localhost:8080/v1`.

### A server that you declare

For the name of an [endpoint](./endpoints.md), `vendors:` takes only `vendor_params`. The URL and the key are in `endpoints:`. An endpoint has no batch.
