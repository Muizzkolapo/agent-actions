# support_desk

Answers support tickets from a help centre, and says which tickets a person must answer.
It runs on a local model with no API key, or on OpenAI.

The model reads and writes; tools decide. The model writes the facts of a ticket and
copies the answer from a help article. Tools check each fact against its source. The
model then writes the reply from the checked facts only, and a tool sets the status:
`ready_to_send`, or `needs_person` with the reasons. A tool compares each result with a
golden record. The last step is a person, who approves or rejects each reply.

## 1. Run it

Offline, with no model and no key (a mock answers each model call):

```bash
agac sandbox check -w support_desk
```

On a local model: install [Ollama](https://ollama.com/download), then:

```bash
bash use_model.sh local                        # pulls gemma4:e2b (7.5 GB) once
agac run -w support_desk --wait
python agent_workflow/support_desk/report.py
```

The run stops at `approve_reply` and prints `HITL approval UI ready at:
http://localhost:3001`. Open it, approve or reject each reply, and submit. On a Mac with
an M2 Pro chip, the run of 14 tickets took 1 minute 28 seconds.

`bash use_model.sh openai` switches to `gpt-6-luna` (put `OPENAI_API_KEY` in `.env`), and
`bash use_model.sh status` shows the current model. The script changes only the lines
marked `# use_model`. `AGAC_OLLAMA_MODEL` sets another model, for example `gemma4:e4b`, and
`OLLAMA_HOST` another server.

Ollama runs on macOS, Windows and Linux, and uses your GPU when it can. On Windows, run
`use_model.sh` in Git Bash or WSL. If the script says that Ollama does not answer, start
the Ollama app or run `ollama serve`. See the [Ollama docs](https://docs.ollama.com/) and
[supported GPUs](https://docs.ollama.com/gpu).

## 2. The steps

| Step | Kind | What it does |
|---|---|---|
| `read_ticket` | tool | Masks emails and long numbers, marks spam, finds keywords |
| `ticket_facts` | LLM | Category, what the customer asks, a quote. Guard, `expect` rules, `llm_judge`, and a search of similar tickets |
| `check_facts` | tool | The quote must be in the ticket. The policy picks the desk |
| `score` → `merge_scores` | 2 LLM versions, tool | Two urgency raters, then the higher score and whether they agree |
| `answer_card` → `check_card` | LLM, tool | Copies the answer from a help article (`knowledge/help_center/`); each sentence must be in the article |
| `reply_round` | loop | Writes the reply from the checked sentences; a tool fails a number that no article gives. Up to 2 rounds |
| `by_desk` → `assigned` | router, join | Billing, engineering or support |
| `decide` | tool | `ready_to_send` only when every check passed, else `needs_person` with the reasons |
| `tag_reply` | LLM | Tags for each reply |
| `golden_check` | tool | Compares the result with the golden record |
| `approve_reply` | HITL | A person reads all of the above and approves or rejects the reply |

The rules of the tools are in `seed_data/desk_policy.json`.

## 3. Outputs

`output/support_desk.db` gets two tables: `decisions` (one row per ticket) and `golden`
(the match with the golden record, and each difference). `report.py` writes
`decisions.csv` (with empty columns for the person who decides), `summary.md` and
`eval.md`.

## 4. Data and results

12 tickets come from a public dataset (Apache-2.0); 2 spam tickets are invented. A person
set the golden record of each ticket: category, team and the article that answers it.
Two tickets have no article on purpose, so a good run sends them to a person. Only
`golden_check` reads the golden records (`seed_data/golden_tickets.json`); no prompt sees
them. `data/README.md` gives the sources.

Gemma 4 E2B is small. Its JSON is always valid, because agac sends Ollama the schema,
but its facts can be wrong, and they can change from run to run. On the 12 tickets it
matched 10 golden records: T-05230 got billing (golden: cancellation) and T-10822 got
technical (golden: api), both with the right team. Read the reasons in
`output/decisions.csv`.

## 5. Use your own tickets

1. Put tickets in `agent_workflow/support_desk/agent_io/staging/` (JSON with `ticket_id`,
   `priority` and `text`).
2. Put help articles in `knowledge/help_center/` (Markdown, one `##` section per answer).
3. Set the desks and limits in `seed_data/desk_policy.json`.
4. Write golden records for a sample in `seed_data/golden_tickets.json`.
5. Run `agac run -w support_desk --wait --fresh`, then `report.py`, and read `eval.md`.
