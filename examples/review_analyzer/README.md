# review_analyzer

Reads product reviews, finds the problems that each one states, and drafts a reply from
the shop to each unhappy customer. The shop posts a reply only after a person approves.
It runs on a local model with no API key, or on OpenAI.

The model reports facts; tools decide. The model writes the sentiment of a review and
its problems, and quotes the words that state each problem. A tool keeps a problem only
when its quote is in the review. The policy in `seed_data/review_policy.json` says which
reviews get a reply: no model decides it. The model drafts the reply, and `expect` rules
check it: the length, no promise that only a person can make, and a judge. A tool sets
the status, a tool compares each result with a golden record, and a person approves or
rejects each review last. A file tool also counts the problems of each category for the
product team.

```mermaid
flowchart LR
  E[extract_review_facts] --> C[check_facts]
  C --> N[count_problems<br/>one call per file]
  C --> R[draft_reply<br/>needs a reply]
  R --> F[format_review_output] --> G[golden_check] --> H[approve_reply<br/>HITL]
```

## 1. Run it

Offline, with no model and no key (a mock answers each model call):

```bash
agac sandbox check -w review_analyzer
```

On a local model: install [Ollama](https://ollama.com/download), then:

```bash
bash use_model.sh local                        # pulls gemma4:e2b (7.5 GB) once
agac run -w review_analyzer --wait
python agent_workflow/review_analyzer/report.py
```

The run stops at `approve_reply` and prints `HITL approval UI ready at:
http://localhost:3001`. Open it, approve or reject each review, and submit. On a Mac with
an M2 Pro chip, the run of 14 reviews took about 40 seconds.

`bash use_model.sh openai` switches to `gpt-6-luna` (put `OPENAI_API_KEY` in `.env`), and
`bash use_model.sh status` shows the current model. The script changes only the lines
marked `# use_model`. `AGAC_OLLAMA_MODEL` sets another model, and `OLLAMA_HOST` another
server. See the [Ollama docs](https://docs.ollama.com/) and [supported GPUs](https://docs.ollama.com/gpu).

## 2. The steps

| Step | Kind | What it does |
|---|---|---|
| `extract_review_facts` | LLM | The product, the sentiment, and each problem with its category and a quote. The schema limits the category to the names of the policy (`enum`). An `llm_judge` rule judges the problems |
| `check_facts` | tool | Keeps a problem only when its quote is in the review. The review needs a reply when it is negative and keeps a problem |
| `count_problems` | tool, one call per file | One row for each problem category: the count, the negative count, the review ids and an example quote. A file with no kept problem gives no row (`on_empty: skip`), and the action completes. A file where no review has a list of problems is an input error: the tool raises, and the run fails |
| `draft_reply` | LLM, guard | Drafts the reply for a review that needs one. The guard skips the others, and they go on. `expect` rules: 25 to 110 words, no promise of a refund, replacement, discount or voucher (`no_forbidden_phrases`), and a judge |
| `format_review_output` | tool | `reply_ready`, `no_reply`, or `needs_person` when a check failed, with the reasons |
| `golden_check` | tool | Compares the sentiment, the problems and "reply or not" with the golden record, and passes the golden values on |
| `approve_reply` | HITL | The support lead sees the result next to the golden values, and approves or rejects the reply |

The problem categories (`seed_data/review_policy.json`):

| Category | Meaning |
|---|---|
| `arrived_damaged` | The product arrived broken, dented or not working |
| `build_or_durability` | The product, or a part of it, is flimsy, broke, stopped working or came loose |
| `poor_performance` | The product works, but does its main job badly |
| `comfort_or_ease_of_use` | The product is hard to set up, hard to use or not comfortable |
| `not_as_described` | The product is not what the listing says |
| `compatibility` | The product does not work with another device, system or software |
| `customer_support` | The support of the maker or the shop did not help |

To change a category, change it in the policy and in the `enum` of
`schema/review_analyzer/review_facts.yml`. The two lists must be the same.

## 3. Outputs

`output/review_analyzer.db` gets three tables: `reviews` (one row per review), `problems`
(one row per category) and `golden` (the match with the golden record, and each
difference). Each run replaces the rows of `problems` (`mode: replace`), so the table
holds the counts of the last run only: a run with no kept problem leaves it empty.
`report.py` writes `reviews.csv` (with empty columns for the person who decides) and
`eval.md`.

## 4. Data and results

The 14 reviews come from Amazon Reviews Polarity (Apache-2.0), a public set of Amazon
product reviews. They are reviews of home electronics and appliances: 9 negative and 5
positive, and 3 of the positive reviews state a problem. A person labelled the problems of
each review. The sentiment is the label of the source. Only `golden_check` reads the
golden records (`seed_data/golden_reviews.json`); no prompt sees them. `data/README.md`
gives the source.

Gemma 4 E2B is small. Its JSON is always valid, because agac sends Ollama the schema. With
no `enum`, it wrote the meaning of a category in place of its name, and `check_facts`
dropped 11 of 14 reviews. With the `enum`, two runs matched 9 and 10 of the 14 golden
records. The misses in the last run:

1. R-054061 (a dented coffee maker that "still makes pretty good coffee"): Gemma calls it
   positive, so there is no reply. The source labels it negative.
2. R-378226 (a vacuum that "does not even turn on" after less than a month): Gemma files
   it as `arrived_damaged`, not `build_or_durability`.
3. R-386718 (a printer with no Vista driver): Gemma finds `compatibility`, and misses
   `customer_support` ("Online support is terrible").
4. R-171756 (a vacuum with no documentation): Gemma adds `customer_support`.

Each reply passed its rules and the judge. Read the replies and the reasons in
`output/reviews.csv`. This is why a person approves each reply.

## 5. Use your own reviews

1. Put reviews in `agent_workflow/review_analyzer/agent_io/staging/` (JSON with
   `review_id`, `title` and `text`). Put them in one file: `count_problems` counts the
   problems of each file, so with two files the table `problems` gets one row for each
   category of each file.
2. Set the problem categories and the reply length in `seed_data/review_policy.json`, and
   the same categories in the `enum` of `schema/review_analyzer/review_facts.yml`.
3. Write golden records for a sample in `seed_data/golden_reviews.json`.
4. Run `agac run -w review_analyzer --wait --fresh`, then `report.py`, and read `eval.md`.
