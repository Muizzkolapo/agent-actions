<p align="center">
  <a href="https://docs.runagac.com">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset=".github/images/logo-text-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset=".github/images/logo-text-light.svg">
      <img alt="Agent Actions" src="https://raw.githubusercontent.com/Muizzkolapo/agent-actions/main/.github/images/logo-text-light.svg" height="80">
    </picture>
  </a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <a href="https://pypi.org/project/agent-actions/"><img src="https://img.shields.io/pypi/v/agent-actions" alt="PyPI"></a>
  <a href="https://pypistats.org/packages/agent-actions"><img src="https://img.shields.io/pypi/dm/agent-actions" alt="Downloads"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.11+-blue.svg" alt="Python"></a>
</p>

Declarative LLM orchestration. Define workflows in YAML — each action gets its own model, context window, schema, and pre-check gate. The framework handles DAG resolution, parallel execution, batch processing, and output validation.

> **Beta.** Stable within a major version; see the [stability policy](https://docs.runagac.com/docs/reference/stability).

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/images/lifecycle-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset=".github/images/lifecycle-light.svg">
    <img alt="Agent Actions lifecycle: Define → Validate → Execute" src="https://raw.githubusercontent.com/Muizzkolapo/agent-actions/main/.github/images/lifecycle-light.svg" width="680">
  </picture>
</p>

```yaml
actions:
  - name: extract_features
    intent: "Extract key product features from listing"
    model_vendor: anthropic              # Each action picks its own model
    model_name: claude-sonnet-5-5

  - name: generate_description
    dependencies: [extract_features]
    model_vendor: openai                 # Mix vendors in one pipeline
    model_name: gpt-6-luna
    context_scope:
      observe:
        - extract_features.features      # See only what it needs
      drop:
        - source.raw_html                # Don't waste tokens on noise
```

## Install

```bash
pip install agent-actions
```

## Quick start

```bash
agac init my_project && cd my_project                # scaffold a project
agac init example contract_reviewer my_project       # or start from an example
agac run -w my_workflow                              # execute
```

## Why not just write Python?

You will, until you have 15 steps, 3 models, batch retry, and a teammate asks what your pipeline does.

| Capability | Agent Actions | Python script | n8n / Make |
|---|---|---|---|
| Per-step model selection | YAML field | Manual wiring | Per-node config |
| Context isolation per step | `observe` / `drop` | You build it | Not available |
| Pre-check guards (skip before LLM call) | `guard:` | If-statements | Post-hoc branching |
| Parallel consensus (3 voters + merge) | 2 lines of YAML | Custom code | Many nodes + JS |
| Schema validation + auto-repair | Built in | DIY | Not available |
| Batch processing (1000s of records) | Built in | For-loops | Loop nodes |
| The YAML *is* the documentation | Yes | No | Visual graph |

To compare Agent Actions with LangChain, LangGraph, DSPy and Pydantic AI job by job, see [Compared with Code-First Frameworks](docs.agent-actions/docs/guides/compare-code-first.md).

## Examples

| Example | Pattern | Key Features |
|---|---|---|
| [CSV Classify](examples/csv_classify) | CSV in, checks, CSV out | An LLM labels each row of a CSV file, `expect:` rules (`accepted_values`, `llm_judge`) repair broken answers, a guard skips spam, a tool writes a CSV table; the start for CSV work |
| [Mixed Vendors](examples/mixed_vendors) | One model per kind of work | OpenAI reads, Claude decides, a local model writes; a `vendors:` block and the usual key variables give each vendor its own settings |
| [Review Analyzer](examples/review_analyzer) | Facts, then a policy | Problems with quotes that a tool checks, a reply checked by expect rules, a per-category count, a person approves each reply |
| [Contract Reviewer](examples/contract_reviewer) | Map-reduce | `chunk_config` splits real contracts into parts, quoted clauses are checked and confirmed, a file tool joins each contract, a person approves each review |
| [Product Listing Enrichment](examples/product_listing_enrichment) | Tool + LLM hybrid | LLM reports facts, tools check them against the text, LLM writes the listing, a person approves |
| [Book Catalog Enrichment](examples/book_catalog_enrichment) | Grounded enrichment | Library of Congress class with a quote check, a catalog note, similar books from a catalog search, a person approves |
| [Incident Triage](examples/incident_triage) | Facts, then a policy | Three voters report the impact, a policy sets the severity, steps come from past incidents, a person approves each page |
| [Support Resolution](examples/support_resolution) | One field per step | Six one-field model steps, the routing rules decide the team in code, a person approves each triage |
| [Ticket Triage Warehouse](examples/ticket_triage_warehouse) | Database in, tables out | Reads tickets from a database query, writes the results back as tables; runs offline on SQLite |

## Providers

| Provider | Batch | Provider | Batch |
|----------|-------|----------|-------|
| OpenAI | Yes | Groq | Yes |
| Anthropic | Yes | Cohere | Online only |
| Google Gemini | Yes | Ollama (local) | Yes |

Switch providers per-action by changing `model_vendor`.

## Key capabilities

- **Pre-flight validation** — schemas, dependencies, templates, and credentials checked before any LLM call
- **Batch processing** — route thousands of records through provider batch APIs
- **Selective rerun** — after a full run, answer only the records that need it again (`--rerun ACTION --where '...'`); the rest keep their paid answers ([docs](docs.agent-actions/docs/reference/cli/run.md#rerun-selected-records))
- **User-defined functions** — Python tools for pre/post-processing and custom logic
- **Knowledge bases and retrieval** — `context_scope.retrieve` gives each record the parts of a large reference that match it. The reference is files, JSON/CSV records, database rows, or the records of an earlier action. The search is local (keyword or fuzzy) and makes no model call ([docs](docs.agent-actions/docs/guides/knowledge.md))
- **Databases** — read input rows from a query and write results to tables on SQLite, DuckDB, Postgres, MySQL, Redshift, Snowflake, BigQuery or Databricks ([docs](docs.agent-actions/docs/reference/data-io/databases.md))
- **Expectations** — declare rules the output must satisfy; failures are regenerated with the rule's feedback
- **Observability** — per-action timing, token counts, and structured event logs
- **MCP tools in a workflow** — `kind: mcp` calls a tool of an MCP server (dbt, a database, any stdio server) for each record, with no Python tool ([docs](docs.agent-actions/docs/reference/configuration/mcp-servers.md))
- **MCP server** — `agac mcp` lets an AI assistant (Claude Code, Claude Desktop, Cursor) validate, run, retry and inspect workflows; every run is an offline sandbox run unless you start it with `--allow-real-runs` ([docs](docs.agent-actions/docs/reference/cli/mcp.md))
- **AI coding tools** — install the skills and the MCP server in Claude Code with one command: `claude plugin install agac --marketplace Muizzkolapo/agent-actions --scope project`. Codex and Cursor steps are in the [docs](docs.agent-actions/docs/guides/ai-coding-tools.md)
- **Interactive docs** — `agac docs` builds and serves a visual workflow dashboard

## Documentation

- [Full docs](https://docs.runagac.com) — guides, tutorials, reference
- [Configuration](https://docs.runagac.com/docs/reference/configuration/) — YAML schema reference
- [CLI](https://docs.runagac.com/docs/reference/cli/) — all commands and options

## Contributing

```bash
git clone https://github.com/Muizzkolapo/agent-actions.git && cd agent-actions
uv sync
pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Report bugs via [Issues](https://github.com/Muizzkolapo/agent-actions/issues).

## License

[Apache License 2.0](LICENSE)

<!-- mcp-name: io.github.Muizzkolapo/agent-actions -->
