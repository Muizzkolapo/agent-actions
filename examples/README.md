# agent-actions Examples

Workflows that show agent-actions patterns — from single-vendor local models to multi-vendor parallel pipelines with human review.

## Examples

| Example | Actions | Vendors | Key Patterns |
|---------|---------|---------|--------------|
| [review_analyzer](./review_analyzer) | 7 | Ollama (local), OpenAI | Public reviews with golden records, problems with quotes that a tool checks, a schema `enum`, reply rules (`no_forbidden_phrases`, `llm_judge`), a FILE tool aggregate, `outputs:` tables, HITL last, `sandbox check` |
| [incident_triage](./incident_triage) | 14 | Ollama (local), OpenAI | Public incident data with golden records, 3 impact voters and a severity policy in seed data, retrieval from past incidents with a copy check, SEV1/SEV2 guard, `outputs:` tables, HITL last, `sandbox check` |
| [product_listing_enrichment](./product_listing_enrichment) | 7 | Ollama (Gemma 4 E2B), OpenAI | The model reports facts and tools decide: a fact stays only when the text states it, each number of the listing must be in the text, `expect` rules for the marketplace, golden records from the Shopify catalogue, HITL last |
| [support_resolution](./support_resolution) | 9 | Ollama | One JSON field per step, `expect:` in `defaults:`, the routing rules in a tool decide the team, guard as cost control, `golden_check`, HITL last |
| [contract_reviewer](./contract_reviewer) | 7 | Ollama (local), OpenAI | Public contracts with lawyer labels (CUAD) as golden records, map-reduce with `chunk_config: field:` and a FILE tool that keeps each contract's identity, a quote check and a confirmation step, a clause policy in seed data, `outputs:` tables, HITL last, `sandbox check` |
| [question_rounds](./question_rounds) | 6 (12 once unrolled) | agac-provider (offline mock) | `- loop:` (write → check up to 3 rounds, with the previous check as feedback), `- route:` on the loop's verdict, `- join:` |
| [ticket_triage_warehouse](./ticket_triage_warehouse) | 3 | agac-provider (offline mock) | Input read from a database table, results written back as tables (`connections:`, `data_source: {type: database}`, `outputs:`), `--refresh-input`, FILE granularity digest |
| [release_notes](./release_notes) | 7 | Offline mock (`agac-provider`) | The worked example of the `agac-workflow-design` skill: distil before writing, `- route:` and `- join:`, `expect:` rules with repair, a check tool across records (`agac.check_distinct`), a `terminal: true` sink |
| [book_catalog_enrichment](./book_catalog_enrichment) | 8 | Ollama (Gemma 4 E2B), OpenAI | Schema `enum` for the class, quote check, grounded recommendations (tool search → LLM picks by number), 2 parallel branches, guard skip, golden records from Open Library, HITL last |
| [mixed_vendors](./mixed_vendors) | 4 | OpenAI, Anthropic, Ollama | One model for each kind of work: the `vendors:` block, the usual key of each vendor with no `api_key` line, `seed`, `top_k` and `max_tokens` with one name for every vendor, `agac inspect action` to see where each setting comes from, `sandbox check` |
| [csv_classify](./csv_classify) | 3 | Ollama (Gemma 4 E2B), OpenAI | The starting point for CSV input: an LLM labels each row of a CSV file (`file_type: [csv]`), `expect:` with `accepted_values` and an `llm_judge` rule under `repair: auto`, a guard skip, a FILE tool that writes a CSV table, `sandbox check` |

## Quick Start

```bash
pip install agent-actions

# Pick any example and run it
cd examples/review_analyzer
agac run -w review_analyzer
```

All workflows default to `record_limit: 2` for quick testing. Remove or increase that setting in the workflow YAML to process full datasets.

## Requirements

- Python 3.10+
- The newest agent-actions (`pip install -U agent-actions`): `agac init example` downloads the examples from `main`, and they use the settings of the newest release
- API keys for the vendors each example uses (see the example's README)
- For Ollama examples: `ollama pull qwen3:8b`

## Pattern Index

| Pattern | Examples |
|---------|----------|
| Parallel voting + merge | incident_triage |
| Guards (conditional execution) | All except product_listing_enrichment |
| Several vendors in one workflow | mixed_vendors |
| Settings of one vendor (`vendors:`), change of the model by two lines | mixed_vendors, book_catalog_enrichment, contract_reviewer, csv_classify, incident_triage, product_listing_enrichment, review_analyzer, support_resolution |
| Retry + expectations | All (retry); review_analyzer, incident_triage, product_listing_enrichment, contract_reviewer, book_catalog_enrichment, species_id_cards, csv_classify (expect) |
| Seed data injection | review_analyzer, incident_triage, product_listing_enrichment, support_resolution, contract_reviewer, book_catalog_enrichment, species_id_cards |
| Progressive context (observe/drop/passthrough) | All |
| Map-Reduce + FILE granularity | contract_reviewer, review_analyzer |
| HITL (human-in-the-loop) review | book_catalog_enrichment, review_analyzer, product_listing_enrichment |
| Grounded retrieval (anti-hallucination) | book_catalog_enrichment |
| Loop, router and join | question_rounds |
| Router, join, check tool and sink, designed step by step | release_notes |
| CSV input and a CSV output table | csv_classify |
| Database input and output tables | ticket_triage_warehouse |
| Local model support (Ollama) | support_resolution, review_analyzer, incident_triage, book_catalog_enrichment, csv_classify |

## Project Structure

Every example follows the same layout:

```
<example>/
├── README.md                         # What it does, patterns taught, quick start
├── agent_actions.yml                 # Project-level config
├── docs/
│   └── flow.png                      # Pipeline diagram
├── agent_workflow/
│   └── <workflow>/
│       ├── agent_config/
│       │   └── <workflow>.yml        # Workflow definition (actions, deps, guards)
│       ├── agent_io/
│       │   ├── staging/              # Input data
│       │   └── target/               # Output per action
│       └── seed_data/                # Reference data injected into context
├── prompt_store/
│   └── <workflow>.md                 # LLM prompt templates
├── schema/
│   └── <workflow>/                   # Output schemas per action
└── tools/
    └── <workflow>/                   # Tool implementations (UDFs)
```
