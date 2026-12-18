# CSV classify — an LLM over each row of a CSV file, with checks

An LLM reads each row of `messages.csv` (20 made-up support messages for a notes app). It
gives a category, an urgency and a one-sentence summary. Rules check each answer, and a
broken answer goes back to the model with the reason. Spam gets no reply. A tool writes
one CSV table of the results.

Copy this example when you want to run an LLM over the rows of your own CSV file.

## Run it

```bash
agac init example csv_classify && cd csv_classify
agac run -w csv_classify -u tools --sandbox --wait    # offline mock, no API key
agac run -w csv_classify -u tools --wait              # real run, on a local Ollama model
```

The sandbox run writes `output/sandbox/messages_classified.csv`. The real run writes
`output/messages_classified.csv`. Add `--scenario chaos --fresh` to the sandbox run to add
random faults (rate limits, timeouts, cut-off answers, broken rules) that retry and repair
heal.
`agac sandbox check -w csv_classify` runs the sandbox and compares the result with
`sandbox_expected.yml`.

The real run uses Gemma 4 E2B on [Ollama](https://ollama.com/download), with no key. Run
`ollama pull gemma4:e2b` once first. For OpenAI, change the model lines in `defaults:`
of the workflow as its comment says, and put `OPENAI_API_KEY` in `.env`.

## The steps

| Action | Kind | What it does |
|---|---|---|
| `classify_message` | LLM | `category`, `urgency` and `summary` of each row. Two `accepted_values` rules check the labels, and an `llm_judge` rule checks the summary. `repair: auto` sends a broken answer back with the reason, up to 3 tries |
| `draft_reply` | LLM | A reply of 20 to 120 words. The guard `classify_message.category != "spam"` skips spam (`on_false: skip`) |
| `write_table` | tool, one file | Writes one CSV row per message: every column of the input file, the labels, the reply, and the column `failed_checks` (the rules that an answer still fails after the last try). A row that fails `classify_message` (for example, a server error after the last retry) is not in the table until `agac retry -w csv_classify` repairs it |

## The files

| File | What it holds |
|---|---|
| `agent_workflow/csv_classify/agent_io/staging/messages.csv` | The input. The header row names the fields: `source.id`, `source.channel`, `source.message` |
| `agent_workflow/csv_classify/agent_config/csv_classify.yml` | The workflow. `data_source: {type: local, folder: ./staging, file_type: [csv]}` reads the CSV file |
| `prompt_store/csv_classify.md` | The two prompts |
| `schema/csv_classify/` | The output fields of the two LLM actions |
| `tools/csv_classify/write_table.py` | The tool that writes the table. In a sandbox run it writes to `output/sandbox/` |
| `sandbox.yml` | The faults and the labels of the sandbox run. A real run does not read it |
| `sandbox_expected.yml` | What `agac sandbox check` compares |

## Use your own CSV file

1. Put your file in `agent_workflow/csv_classify/agent_io/staging/`, and remove
   `messages.csv`.
2. Change the column names in the prompts and in the `observe:` lists of
   `classify_message` and `draft_reply` (`source.<column>`). `write_table` observes
   `source.*`, so the table gets every column of your file with no change to the tool.
3. Change the categories in the prompt and in the `known_category` rule.
4. Run `agac run -w csv_classify -u tools --sandbox --wait` after each change. Change the
   pins in `sandbox.yml` when the rows change, or remove the `records:` block. A `match`
   reads a column that `classify_message` observes: keep `source.id` in its `observe:`,
   or change the `match` entries to one of your columns.
