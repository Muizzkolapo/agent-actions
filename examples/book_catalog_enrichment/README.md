# book_catalog_enrichment

Turns the title and the description of a book into a catalog entry: a Library of
Congress class, topics, a short catalog note, and similar books from the catalog. A
person approves each entry. It runs on a local model with no API key, or on OpenAI.

The pattern: the model reports facts, and tools decide. The model picks the class from a
fixed list, quotes the sentence that shows it, and copies topics from the description. A
tool keeps the class only when the quote is in the description. Two branches then run in
parallel. In one, the model writes the catalog note. In the other, a tool searches the
catalog for books on the same topics, and the model picks from those candidates by
number, so it cannot name a book that is not in the catalog. A tool joins the branches
and sets the status, a tool compares the class with the class that a library gave the
book, and a person approves or rejects each entry last.

```mermaid
flowchart LR
  S[book] --> C[classify_book] --> K[check_class]
  K --> W[write_note]
  K --> F[find_similar] --> P[pick_similar<br/>guard]
  W & P --> A[assemble_entry] --> G[golden_check] --> H[approve_entry<br/>HITL]
```

## 1. Run it

Offline, with no model and no key (a mock answers each model call):

```bash
agac sandbox check -w book_catalog_enrichment
```

On a local model: install [Ollama](https://ollama.com/download), then:

```bash
bash use_model.sh local                        # pulls gemma4:e2b (7.5 GB) once
agac run -w book_catalog_enrichment --wait
python agent_workflow/book_catalog_enrichment/report.py
```

The run stops at `approve_entry` and prints `HITL approval UI ready at:
http://localhost:3001`. Open it, approve or reject each entry, and submit. On a Mac with
an M2 Pro chip, the run of 12 books took about 1 minute.

`bash use_model.sh openai` switches to `gpt-6-luna` (put `OPENAI_API_KEY` in `.env`), and
`bash use_model.sh status` shows the current model. The script changes only the lines
marked `# use_model`. `AGAC_OLLAMA_MODEL` sets another model, and `OLLAMA_HOST` another
server. See the [Ollama docs](https://docs.ollama.com/) and [supported GPUs](https://docs.ollama.com/gpu).

## 2. The steps

| Step | Kind | What it does |
|---|---|---|
| `classify_book` | LLM | The class: one letter of the 21 main classes (a schema `enum`), a quote that shows it, and 2 to 5 topics copied from the description. `expect`: the topic count, and a judge on the quote |
| `check_class` | tool | Keeps the class name only for a letter of the list, checks that the quote is in the description, and keeps the topics that are |
| `write_note` | LLM | A catalog note of 30 to 80 words, from the description only. `expect`: the length, no praise words (`no_forbidden_phrases`), and a judge |
| `find_similar` | tool | Searches the catalog (`seed_data/catalog.json`) by the topic words. A candidate shares two words with the topics, or one word and the class. Up to 5 candidates |
| `pick_similar` | LLM, guard | Picks at most 2 candidates by number, with a reason. The guard skips a book with no candidate |
| `assemble_entry` | tool | Joins the two branches. Keeps a pick only when its number is a candidate. The status: `ready` when every check passed, else `needs_person` with the reasons |
| `golden_check` | tool | Compares the class with the class that a library gave the book |
| `approve_entry` | HITL | The cataloguer reads all of the above and approves or rejects the entry |

The classes and the rule of the note are in `seed_data/lcc_classes.json`, and the prompts
read them from there. The praise words that the note must not have are in the `expect`
block of `write_note`.

## 3. Outputs

`output/book_catalog_enrichment.db` gets two tables: `entries` (one row per book) and
`golden` (the class of the library and the match). `report.py` writes `entries.csv`
(with empty columns for the person who decides) and `eval.md`.

## 4. Data and results

The 12 books come from the Open Library data (CC0): a novel, poems, astronomy, pollution
and health, a singer, the Civil War on the Gulf coast, a judge, an etcher, two
photographers, a ship, book design and the history of underwear. Each record has the
Library of Congress number that a library gave the book. The golden record is its main
class: the first letter. Nobody labelled them for this example. Only `golden_check` reads
the golden records (`seed_data/golden_books.json`); no prompt sees them. The catalog
holds 46 other works of the same data. `data/README.md` gives the source.

Two runs on Gemma 4 E2B gave the same result:

1. 9 of 12 books get the class of the library.
2. Gemma filed the Civil War naval battles under V (naval science), and the library under
   E (history of the United States). It filed the history of underwear under T, and the
   library under G (customs). It filed the novel under E.
3. For 1 or 2 books in each run, Gemma copied the name of the class as the quote. The
   quote is not in the description, so the book gets `needs_person`.
4. The search found candidates for 4 or 5 books. Gemma picks a candidate even when the
   only candidate is weak: for the etcher, it picked a book on Roman portrait sculpture.

The checks catch a quote that is not in the description and a pick that is not in the
catalog. They cannot catch a real quote under the wrong class, or a weak pick. So a person
approves each entry. Read the class, the quote, the note and the similar books in
`output/entries.csv`.

## 5. Use your own books

1. Put books in `agent_workflow/book_catalog_enrichment/agent_io/staging/` (JSON with
   `book_id`, `title` and `description`).
2. Put your catalog in `seed_data/catalog.json` (`work_id`, `title`, `lcc_class`,
   `subjects`). To use another class list, change `seed_data/lcc_classes.json` and the
   `enum` of `schema/book_catalog_enrichment/book_class.yml`.
3. Write golden records for a sample in `seed_data/golden_books.json`.
4. Run `agac run -w book_catalog_enrichment --wait --fresh`, then `report.py`, and read
   `eval.md`.
