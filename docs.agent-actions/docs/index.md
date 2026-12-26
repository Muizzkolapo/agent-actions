---
title: Agent Actions
description: Build LLM workflows from declarative YAML and run them in your terminal
sidebar_position: 1
slug: /
---

# Agent Actions

Agent Actions is an agentic workflow engine that runs in your terminal. You define LLM workflows in YAML. The engine does the orchestration, the validation and the error recovery.

## Get started

**Prerequisites:** Python 3.11+ and an API key from any supported provider (OpenAI, Anthropic, Gemini, Groq, Cohere, Ollama).

**Install Agent Actions:**

```bash
uv pip install agent-actions

# Or with pip
pip install agent-actions
```

**Run a workflow:**

```bash
cd your-project
agac run -w my_workflow
```

Then continue with the [Quickstart](./tutorials/) →

For the configuration options, see [Installation](./installation.md). If a problem occurs, see [Troubleshooting](./guides/troubleshooting.md).

## What to build

**[CSV classify](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/csv_classify)**: Run an LLM over each row of a CSV file. The model gives a category, an urgency and a summary, `expect:` rules check each answer and repair a broken one, a guard skips spam, and a tool writes a CSV table. It runs offline with `--sandbox` and no key. Start here for CSV work.

**[Mixed vendors](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/mixed_vendors)**: Use one model for each kind of work. A small OpenAI model reads expense claims, Claude decides by a policy, and a local model writes the answer. The [`vendors:` block](./reference/configuration/vendors.md) gives each vendor its own settings. It runs offline with `--sandbox` and no key.

**[Incident triage](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/incident_triage)**: Triage real incident reports on a local model. Three voters report the impact, a policy in seed data sets the severity, the plan copies steps from past incidents, and a person approves each page.

**[Contract review](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/contract_reviewer)**: Review real contracts on a local model. agac splits each contract into parts, the model reports the clauses of each part with quotes, a tool checks each quote and a second call confirms it, a file tool joins each contract again, and a policy decides which contracts go to a lawyer.

**[Review analysis](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/review_analyzer)**: Find the problems in real product reviews on a local model. A tool checks each quoted problem, expect rules check each draft reply, a file tool counts the problems of each category, and a person approves each reply.

**[Book catalog enrichment](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/book_catalog_enrichment)**: Classify real books under the Library of Congress classes, write a catalog note, and find similar books with a catalog search from which the model picks by number. Tools check each quote and each pick, a tool compares the class with the class that a library gave the book, and a person approves each entry.

**[Product listing enrichment](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/product_listing_enrichment)**: Turn the title and the description of a real product into a listing: a category, a title and three bullets. The model reports facts, tools check each fact and each number against the product text, a tool compares the result with the labels of the source, and a person approves each listing.

**[Support resolution](https://github.com/Muizzkolapo/agent-actions/tree/main/examples/support_resolution)**: Triage help-desk tickets one field per step on a local model. Each model step returns one JSON field with a rule on it, the routing rules decide the team in code, and a person approves each triage.

## What Agent Actions does for you

**Build workflows from YAML:** You define your workflow in plain YAML. Agent Actions does the DAG (directed acyclic graph) orchestration, the parallelization and the dependency resolution.

**Validate every output:** Agent Actions validates the output of each action against its JSON Schema. An `expect:` block regenerates output that does not conform, up to `max_iterations` times.

**Use more than one provider:** Chain OpenAI, Anthropic, Gemini, Groq, Cohere and Ollama in the same workflow. Change the model for each action.

**Find errors before they cost money:** Pre-flight validation checks your configuration, your field references and the dependency wiring. These checks occur before Agent Actions makes any API calls.

## How it works

Write a YAML configuration:

```yaml
name: fact_summary
description: "Extract key facts and summarize them"

actions:
  - name: extract
    intent: "Extract key facts"
    prompt: "Extract key facts from: {{ source.content }}"
    schema: facts_schema
    context_scope:
      observe:
        - source.content

  - name: summarize
    intent: "Summarize the facts"
    dependencies: [extract]
    prompt: "Summarize: {{ extract.facts }}"
    context_scope:
      observe:
        - extract.facts
```

In this example, `facts_schema` is a schema file that defines a `facts` field. The workflow file is `fact_summary.yml`.

Run the workflow:

```bash
agac run -w fact_summary
```

## Next steps

- **[Installation](./installation.md)**: Configure your environment
- **[Tutorials](./tutorials/)**: Build your first workflow
- **[Guides](./guides/)**: How-to guides for specific tasks
- **[Reference](./reference/)**: Full documentation of the features
