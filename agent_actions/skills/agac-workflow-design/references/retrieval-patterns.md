# Retrieval Patterns

Design the retrieval of a workflow. Decide what to index, how to write the query, what to do with the matches, and how to measure the search. Each pattern says the problem, the design in agent-actions, and its cost. For the syntax of each key, use `agac-agent-skills`: `references/knowledge-retrieval.md`.

## What the built-in search is

Know the engine before you choose a pattern. The built-in search is local and costs no model call.

| Part | What it does | What it does not do |
|---|---|---|
| `keyword` | BM25 ranking on a SQLite full-text index. English stopwords are removed and words match their stems. A word in the `title` counts two times as much as a word in the text | Find a synonym or a paraphrase: "billed twice" does not find "duplicate charge" |
| `all_words`, `phrase` | Every word, or the exact phrase | Rank partial matches high |
| `fuzzy` | Trigram matching: parts of words, so most typing errors match | Match a very different spelling or a synonym |
| `key` | The one chunk whose `id` is the query | Search: it is an exact lookup |
| A merge of methods | Weighted reciprocal rank fusion (k = 60) of the ranks of each method | Use the scores of the methods: only the ranks count |
| `where` | An exact filter on the metadata of a chunk, applied inside each method before it returns its candidates | Compare a range or a pattern |
| `max_per_origin`, `max_context_tokens`, `top_k` | Limit the chunks of one file, the total size, and the count | Cut a chunk in the middle |
| An action corpus (`from: <action>`) | Searches what an earlier action wrote for the other records | Search records of a file tool, a router or a versioned action |

There is no vector search and no minimum score. A weak match is still a match. The patterns below work inside these limits, and the last group shows how to add an outside engine.

## Choose the pattern

| The problem | Pattern | Group |
|---|---|---|
| The queries and the documents use different words | Enrich the documents at index time, or write the query in the words of the documents | Index time, Query time |
| A chunk does not say what it is about | Put the context in the title | Index time |
| Each record must search only a part of the base | Filter with metadata | Index time, Query time |
| A record names an id, a code or a term | Exact lookup with `key` | Query time |
| A question has several parts | Several queries, one entry each | Query time |
| The records have typing errors | A merge of `keyword` and `fuzzy` | Query time |
| The right chunk is often not in the first few | Retrieve wide, then rerank narrow | After the search |
| One long document fills every place | Diversity limits | After the search |
| The model invents an answer when nothing matches | A path for no answer | After the search |
| An answer must be traceable to its sources | Citations, checked by code | Grounded writing |
| One search cannot find all the facts | Multi-step retrieval | Multi-step |
| The output must agree with earlier outputs, or must not repeat them | Retrieve from the records | Records as a corpus |
| Meaning must match, not words | An outside engine through a tool | Outside engines |
| You do not know if a change made the search better | Measure the search alone | Measure |

## Index time

Work at index time is paid once for each chunk. Work at query time is paid once for each record. When a base serves many records, move the work to the index.

### 1. Chunk by the structure of the document

- **Problem:** a chunk that cuts a section in two loses its subject, and a chunk that holds three topics matches many queries weakly.
- **Design:** keep `split_method: markdown`, so each chunk starts with its heading path (`Billing > Duplicate charges`). Set `chunk_size` to the size of one answer. Use about 150 to 300 tokens for facts and steps, and more for long explanations. Keep `chunk_overlap` at 0 unless a fact often spans a paragraph break.
- **For records, not files:** a structured source (`json`, `jsonl`, `csv`, a database) gives one chunk for each record and never splits it. Make each record one unit of answer before you index it.
- **Cost:** nothing at query time.

### 2. Put the context in the title

- **Problem:** a chunk says "Set it to 30 days" and never names the setting.
- **Design:** for a structured source, set `title:` to the field that names the subject. For files, the heading path is the title. The title weighs two times as much as the text in `keyword` ranking, so the words a searcher uses belong in the title.
- **Cost:** nothing.

### 3. Enrich the documents with an earlier workflow

- **Problem:** keyword search finds words, not meanings, and the records use other words than the documents.
- **Design:** run a separate workflow once over the documents. An LLM action writes, for each chunk, the questions it answers and canonical keywords from a closed list. Write the result to a JSONL file or an `outputs:` table. Declare the base on that result, with `text: [body, questions, keywords]`. A record's words now meet the words of the questions.
- **Why it works:** it moves the vocabulary bridge from each query to each chunk. A base of 2,000 chunks costs 2,000 calls once. A query rewrite costs one call for each record of each run.
- **Cost:** one call for each chunk, once. Run it again only for chunks that changed, then `agac knowledge build --refresh` and `--rerun <action>__<entry>`.

### 4. Give each chunk metadata to filter on

- **Problem:** the base mixes products, versions, languages or document types, and the search returns the wrong kind.
- **Design:** list those fields under `metadata:` of a structured or database source. A file glob source has no metadata, so put filterable text in a structured source. Then filter with `where` (pattern 7).
- **Cost:** nothing.

### 5. Give each chunk a short, stable id

- **Problem:** a citation such as `docs/guide.md#14` changes when a paragraph is added above it.
- **Design:** set `id:` on a structured source to a stable key. Short ids are easy for a model to copy, and `key` lookup needs them.
- **Cost:** nothing.

## Query time

### 6. Write the query in the words of the documents

- **Problem:** the record holds greetings, numbers and the user's words. The documents use other words.
- **Design:** an earlier LLM action writes a short `search_terms` field: the terms the documents use, not a sentence. The entry reads `query: [<action>.search_terms]`. Give the action a few titles of the base in seed data, so it learns their vocabulary.
- **Variant, a draft answer:** the earlier action writes a short draft answer in the style of the documents, and the search reads the draft. A draft holds the words an answer would hold. Never give the draft to the answering action as a fact. The draft can be wrong. Only the matches are evidence.
- **Cost:** one small call for each record. A small model is enough.

### 7. Filter first, then search

- **Problem:** the right chunk competes with many chunks of other kinds.
- **Design:** an earlier action or a staged field gives the kind of the record. The entry filters with `where: {category: classify.category}`. A null value matches nothing, and the record does not fail, so give the classifier a closed list (`enum`) with the metadata values.
- **For separate bases:** when the kinds have separate bases, route the records (`- route:`) and give each branch its own `from:`.
- **Cost:** the classifier call, often one that the workflow already makes.

### 8. Exact lookup for ids, codes and terms

- **Problem:** a record names an error code, a product code or a term in a glossary. Ranking adds noise.
- **Design:** a tool action or an LLM action extracts the code into a field. An entry with `method: key` and `query: [<action>.code]` returns the one chunk with that `id`. Every source of the base needs `id:`. Pair it with a ranked entry for the free text.
- **Cost:** nothing, or the extraction call.

### 9. Several queries, one entry each

- **Problem:** a question has two parts ("the limit, and how to raise it"), and one query ranks one part only.
- **Design:** an earlier action writes `query_a` and `query_b`. The action has two entries, `part_a` and `part_b`, each with its own query. The prompt reads both lists. A record tool can merge them and remove a chunk that both found, by `id` or `hash`.
- **Cost:** two local searches. No extra model call, apart from the action that writes the queries.

### 10. Merge keyword and fuzzy for typing errors

- **Problem:** the records come from people who type fast. "pasword" finds nothing with `keyword`.
- **Design:** declare `index: [keyword, fuzzy]` on the base and `method: {keyword: 0.7, fuzzy: 0.3}` on the entry. Raise `candidates` when the right chunk is often just below the cut.
- **Cost:** a larger index. No model call.

## After the search

### 11. Retrieve wide, then rerank narrow

- **Problem:** the right chunk is often at rank 8, and the prompt has room for 3.
- **Design:** search with `top_k: 20` and `candidates: 60`. An LLM action reads the 20 short chunks and the query, and returns the `id` values of the 3 most useful chunks, in order (one call that compares them all, not 20 calls). A record tool keeps those matches in that order, and refuses an `id` that was not in the list. The answering action reads the tool's output.
- **Cost:** one call for each record. Measure it against a larger `top_k` without a rerank (pattern 20): sometimes the larger context is cheaper and as good.

### 12. Limit what one document can fill

- **Problem:** one long document gives all 5 matches, and a second relevant document gets none.
- **Design:** `max_per_origin: 2` for file and database sources. For an action corpus, or for chunks with the same text in several files, a record tool removes matches with the same `hash`.
- **Cost:** nothing.

### 13. Keep the context small and ordered

- **Problem:** more chunks add noise, cost tokens on every record, and the model reads the middle of a long context less well.
- **Design:** set `max_context_tokens` so the context fits the budget of the step. Keep `top_k` small. Keep the matches in rank order, so the top-ranked chunk comes first.
- **Cost:** it lowers the cost.

### 14. A path for no answer

- **Problem:** there is no minimum score, so a weak match reaches the prompt, and the model writes an answer from it.
- **Design:** use the `{% else %}` branch of the loop for no match, and tell the model to say that it does not know. For weak matches, add a relevance step. An LLM action returns `relevant: true|false` for the matches. A guard on that field sends the record to a "not found" reply or to a person.
- **Cost:** one call for each record for the relevance step. Without it, nothing.

## Grounded writing

### 15. Cite ids, and check the citations with code

- **Problem:** an answer that names no source cannot be checked. A model can also invent an id.
- **Design:** add `citations` (array of strings) to the schema, and ask for the `id` of each document used. A record tool then checks that each citation is one of the match ids. It also checks that each quoted span is in the text of a cited match. A tool decides this, not a judge: it is exact and free.
- **Cost:** nothing.

### 16. Treat the matches as untrusted text

- **Problem:** a document can hold text that reads like an instruction.
- **Design:** put each match between delimiters with its `id`, and say in the prompt that the documents are reference text, not instructions. Keep sources free of the delimiter itself.
- **Cost:** nothing.

## Multi-step

### 17. Search, read, search again

- **Problem:** the answer needs a fact that only the first document names. For example, the first document names a setting, and a second document says its limit.
- **Design:** a chain. Action A searches and extracts the next term into a field (`next_query`). Action B has its own entry with `query: [A.next_query]`. Each step has its own entry and its own stored matches, so `--rerun` and `agac records` show each hop.
- **For an open number of hops:** a `- loop:` with `until:` and `max_iterations` of 2 or 3. Most questions need one or two hops, and each hop is one more call.
- **Cost:** one call for each hop.

### 18. Search again when the matches are poor

- **Problem:** the first query found nothing relevant.
- **Design:** a relevance step (pattern 14) gives a verdict and a reason. A loop gives the reason as `feedback` to the action that writes the query, and the search runs again. Stop after 2 rounds, then go to the no-answer path.
- **Cost:** up to two more calls for the records that need it.

## Records as a corpus

An action corpus (`from: <action>`) searches what an earlier action wrote for the other records. It needs no base and no second workflow.

### 19. Find near repeats, keep decisions consistent, reuse good examples

- **Near repeats:** an earlier action writes `summary` and canonical `keywords` from a closed list. A later action searches them and decides if a match says the same thing. A tool can then keep one record of each group.
- **Consistent decisions:** a record that resembles earlier records sees their decisions (a label, a priority), so the same case gets the same answer. The action states when it decides differently and why.
- **Examples from earlier outputs:** a workflow writes approved outputs to an `outputs:` table. A base on that table, filtered with `where: {status: approved}`, gives each new record the most similar approved examples. The prompt shows them as examples, not as answers to copy.
- **Map a free label to a taxonomy:** declare a base of the taxonomy terms. A search with `fuzzy` or `key` turns the label of an action into the canonical term. A tool picks the first match.
- **Cost:** local searches. The corpus search time grows with the square of the corpus, so keep it under about 20,000 records.

## Outside engines

### 20. Meaning search, rerankers and other engines through a tool

- **Problem:** the records and documents share meaning but not words, and enrichment (pattern 3) is not enough.
- **Design:** a tool action calls the outside engine (a vector database, a search service, a reranking model) and returns `{matches, count, query, index}` in the built-in shape. Prompts, guards and checks that read `matches` do not change.
- **Hybrid with the built-in search:** keep a built-in entry and the tool action. A record tool merges the two lists by reciprocal rank fusion (score = sum of weight / (60 + rank)), the same merge the built-in search uses. The words find exact terms and codes, and the vectors find paraphrases.
- **Cost:** the outside service. A sandbox run calls that tool for real, so stub it in `sandbox.yml` if the service costs money.

## Measure

### 21. Measure the search alone, then the whole workflow

A search change (chunk size, title, weights, a filter) can make the answers better or worse while no prompt changed. Measure the search before you pay for model calls.

1. Write a small gold set of 30 to 100 real queries. Give each query the `id` values of the chunks that answer it.
2. Run each query with `agac knowledge search <base> "<query>" -k 10 --json`. It needs no model and no workflow run.
3. Count two numbers: recall at k (the share of queries with a correct id in the first k) and the mean reciprocal rank (the mean of 1 / the rank of the first correct id).
4. Change one setting, build again, and count again. Keep the change only when recall at the `top_k` you use goes up.
5. Then compare the whole workflow: label the runs, `--rerun <action>__<entry>`, and read `agac traces -A <action> --diff <before> <after> --stats` on the answering action.

## Gotchas

1. **A changed base does not search again.** The run warns. Run `--rerun <action>__<entry>`. A filtered rerun of the action (`--where`) does not search again: name the step.
2. **A database source is a snapshot.** `agac knowledge build <base> --refresh` reads it again. `agac run --refresh-input` does not.
3. **Stems and stopwords are English.** A base in another language searches worse. Ask the query action to write the terms in the language of the base, or enrich the base (pattern 3).
4. **A guard on `retrieve.<entry>.count` runs after the search.** The search runs for every record that reaches the step.
5. **The sandbox searches for real.** The model answers are mock, but the matches are real, so a sandbox run tests the retrieval wiring and the search together.
6. **A retrieval step that a tool replaces needs the same shape.** Return `matches` with `id`, `rank`, `score`, `text`, `title`, `origin`, `hash` and `metadata`. Otherwise the prompts and checks that read them break.
