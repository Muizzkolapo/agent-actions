# product_listing_enrichment

Turns the title and the description of a product into a clean marketplace listing: a
category from the product taxonomy, a title and three bullets. A person approves each
listing. It runs on a local model with no API key, or on OpenAI.

The pattern: the model reports facts, and tools decide. The model writes the brand,
picks the category from the candidate list of the product by its number, and copies the
attributes from the text. A tool keeps each fact only when the text states it. The model
then writes the listing from the kept facts only, so it cannot copy a claim of the seller
such as "100% Authentic". Expect rules hold the rules of the marketplace, and a tool
checks that each number of the listing is in the product text. A tool sets the status,
a tool compares each result with the label of the source, and a person approves or
rejects each listing last.

```mermaid
flowchart LR
  S[product] --> E[extract_listing_facts] --> C[check_facts]
  C --> W[write_listing] --> L[check_listing] --> F[format_listing]
  F --> G[golden_check] --> H[approve_listing<br/>HITL]
```

## 1. Run it

Offline, with no model and no key (a mock answers each model call):

```bash
agac sandbox check -w product_listing_enrichment
```

On a local model: install [Ollama](https://ollama.com/download), then:

```bash
bash use_model.sh local                        # pulls gemma4:e2b (7.5 GB) once
agac run -w product_listing_enrichment --wait
python agent_workflow/product_listing_enrichment/report.py
```

The run stops at `approve_listing` and prints `HITL approval UI ready at:
http://localhost:3001`. Open it, approve or reject each listing, and submit. On a Mac
with an M2 Pro chip, the run of 12 products took about 1 minute.

`bash use_model.sh openai` switches to `gpt-6-luna` (put `OPENAI_API_KEY` in `.env`), and
`bash use_model.sh status` shows the current model. The script changes only the lines
marked `# use_model`. `AGAC_OLLAMA_MODEL` sets another model, and `OLLAMA_HOST` another
server. See the [Ollama docs](https://docs.ollama.com/) and [supported GPUs](https://docs.ollama.com/gpu).

## 2. The steps

| Step | Kind | What it does |
|---|---|---|
| `extract_listing_facts` | LLM | The brand, the number of one candidate category, and 2 to 6 attributes copied from the text. `expect`: the attribute count, and a judge |
| `check_facts` | tool | Keeps the brand and each attribute only when the text states them, and maps the category number to its category |
| `write_listing` | LLM | A title and three bullets from the kept facts only. `expect`: the title length (15 to 80 characters), three bullets, no claim phrase in the title (`no_forbidden_phrases`), and a judge |
| `check_listing` | tool | The title names the brand, and each number of the title and the bullets is in the product text |
| `format_listing` | tool | The status: `ready` when every check passed, else `needs_person` with the reasons |
| `golden_check` | tool | Compares the brand and the category with the labels of the source, and passes the golden values on |
| `approve_listing` | HITL | The catalog lead sees the result next to the golden values, and approves or rejects the listing |

The candidate categories differ for each product, so a schema `enum` cannot hold them.
The model gives the number of a category in place of its name, and a number cannot be
misspelled. The rules of the listing are in `seed_data/listing_policy.json`, and the
prompt reads them from there. The phrases that the title must not have are in the
`expect` block of `write_listing`.

## 3. Outputs

`output/product_listing_enrichment.db` gets two tables: `listings` (one row per product)
and `golden` (the match with the labels of the source, and each difference). `report.py`
writes `listings.csv` (with empty columns for the person who decides) and `eval.md`.

## 4. Data and results

The 12 products come from the Shopify product catalogue of NVIDIA (Apache-2.0): real
products from Shopify shops, each with 8 or 9 candidate categories of the Shopify product
taxonomy and a ground truth brand and category. They are a printer filter, a spa, a
faucet repair kit, a perfume, a facial hair bleach, jogger pants, a bench, a toy set, a
baby gate, a memory card, a laptop and a bicycle brake. Nobody labelled them for this
example. Only `golden_check` reads the golden records (`seed_data/golden_products.json`);
no prompt sees them. `data/README.md` gives the source.

Two runs on Gemma 4 E2B gave the same result:

1. 9 of 12 products match their golden record: the brand of 11, the category of 10.
2. P-1605 (title "FAUCET REPAIR KIT"): Gemma wrote the title as the brand. The text names
   Delta only in "single handle Delta faucets", so `check_facts` keeps the wrong brand,
   because it is in the text.
3. P-0690 and P-0055: Gemma picked a near category. It picked "Air Printer Filters" in
   place of "Printer Filters", and "Bicycle Brake Levers" in place of "Bicycle Brake
   Sets" for a set of a lever and a caliper.
4. P-1504 gets `needs_person`: Gemma wrote the maximum temperature as "40 °", and the
   text has "40 ºC", so `check_facts` drops the attribute and names it.

The checks catch a fact that is not in the text. They cannot catch a true fact in the
wrong place, such as a product name as the brand. So a person approves each listing.
Read the category, the title, the bullets and the reasons in `output/listings.csv`.

## 5. Use your own products

1. Put products in `agent_workflow/product_listing_enrichment/agent_io/staging/` (JSON
   with `product_id`, `title`, `description` and `candidate_categories`).
2. Set the rules of your marketplace in `seed_data/listing_policy.json`, and the phrases
   that a title must not have in the `expect` block of `write_listing`.
3. Write golden records for a sample in `seed_data/golden_products.json`.
4. Run `agac run -w product_listing_enrichment --wait --fresh`, then `report.py`, and read
   `eval.md`.
