# How to write a notebook of this course

Read `PLAN.md` first: it holds the feature catalog (section 4), the decisions (section 5),
the notebook list (section 6) and the known docs problems (section 9). Then read the model
notebooks `src/00_start_here.md`, `src/01_why_agac.md` and `src/02_project_and_first_action.md`.
Copy their shape.

## 1. Files

| Path | What goes there | Who may change it |
|---|---|---|
| `src/NN_name.md` | The source of notebook NN (format below) | Its author |
| `notebooks/NN_name.ipynb` | The built notebook with its outputs; never edit by hand | `tools/build.py` only |
| `course_helpers/*.py` | Shared helpers | The course lead only. Ask for a change in your report |
| `course_helpers/extra/nbNN.py` | Helpers of notebook NN: long setup code, a custom answer function, a figure | Its author |
| `glossary/NN.yml` | The terms that notebook NN defines first | Its author |
| `work/NN_name/` | Projects the notebook writes; made fresh on every run | The notebook, at run time |
| `course_data/` | The 24 tickets, their correct labels, the team policy | The course lead only |

Never change a file outside `learn/agac-course/`. Never commit or push.

## 2. The source format

```
# NN · Title

Markdown text.

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0)
```

+++
A new Markdown cell starts after a +++ line.

+++ notes
## ✍️ My notes
```

* A block opened with ```` ```python cell ```` is a code cell (```` ```python cell hidden ```` collapses
  its input). Any other fence (```` ```yaml ````, ```` ```text ````) stays Markdown.
* `+++` starts a new Markdown cell. Use it before each heading, so cells stay short.
* `+++ notes` starts the notes cell. There is exactly one, at the very end.

Build and run: `cd learn/agac-course && .venv/bin/python tools/build.py NN`. Check:
`.venv/bin/python tools/check_course.py NN`. The exported figures are in
`build/figures/NN_name/`: open each PNG and look at it.

## 3. The first code cell (every notebook)

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nbNN as here   # only when the notebook has its own helpers
project = fresh_workspace("NN_name")             # or running_example.stage("data_flow", WORK / "NN_name")
```

## 4. The order of every notebook

1. `# NN · Title`, then a line: **Time:** about N minutes. **You need:** notebooks NN, NN.
2. **Questions this notebook answers:** 3–5 questions.
3. **🔁 Review first:** 3 short questions on notebooks 1–3 back, each with a hidden answer
   (`<details><summary>Answer</summary> … </details>`). Notebooks 00–02 have no review.
4. The sections. Each section answers one or more feature asks (PLAN.md section 4).
5. **Key points:** one line for each question of part 2, as its answer.
6. **🧠 Test yourself:** 5–8 questions, answers hidden.
7. `+++ notes` and `## ✍️ My notes` with one line: "Write your notes here. A rebuild keeps this cell."

## 5. The parts of a section

Use these exact markers; `tools/check_course.py` and the interview notebook read them.

**The ask** (at the start of each section, the full text, so nobody scrolls back):

```
> **📌 Ask F1 · `expect:` rules and repair.** <the full feature text from PLAN.md section 4,
> written as a sentence: what the learner must be able to explain and do>
>
> **Why this section:** <one or two sentences: the problem it solves for the running example>
```

**An experiment:**

```
#### 🧪 Experiment 7.2 · <title>
- **What we test:** …
- **What we do:** …
- **What to look at:** …

> **🤔 Predict first:** <a question>. Write your guess before you run the next cell.
```

After the result: a table (`table(rows, headers, title=..., read="...")` always with `read=`),
then **What it means:** and **Consequence:** paragraphs. Number experiments NN.K.

**A failure** (show the problem before the repair, as the course promises):

* Say before the cell: **This failure is the result we want** (or: this failure is a problem).
* Show what failed: which values, how many, and one real record with the correct value,
  the wrong value and the cause. Read the numbers from the command's output, never type them.
* Then the repair, and a **before and after** on the same record or the same command.

**A design decision** (each decision of PLAN.md section 5 that the notebook owns):

```
#### 🧭 Decision D9 · <the question, one sentence>

| Option | What we gain | What it costs |
|---|---|---|
| … | … | … |

**Choice:** … because …
**In production:** what would change, and **the sign that would make us change it:** …
```

**An interview box** (after each important topic):

```
> **🎤 Say it in the interview**
> - **The problem:** <first person, plain words>
> - **Why it happened:** …
> - **How agac solves it:** …
> - **The limits I must admit:** …
```

**A check** (one in each section): a fill-in, a shuffled-lines ordering, or a multiple-choice
question that explains why each option is right or wrong. A code check uses
`check_answer(question, my_answer, correct, why)` with `my_answer = None` as the default, so the
notebook still runs from top to bottom. Put the solution in `<details>`.

## 6. Writing rules

* **Short sentences and common words.** One idea per sentence. Lists for steps.
* **Define each special word where it first appears**, in bold: "a **disposition** is the outcome
  of one record at one action: …". This also applies to words in diagrams, tables, code comments
  and program output: when an output line uses a new word, explain it right below the output.
  Add the term to `glossary/NN.yml`.
* **One name for one thing.** Use the glossary's names. A record is a "record", not an "item"
  or a "row" (unless it is a database row). An action is an "action", not a "step" or "node".
* **Always name the subject.** Not "this fails", but "the `draft_reply` action fails 3 records".
* **A real example first, then the rule.** Show T-04 (the spam ticket) going through, then say
  the general rule.
* **Compare with what the learner knows** (Python, SQL, make, pytest, a cron job) when it helps.
* **At most four new ideas per notebook**, 30–45 minutes of work, 20–40 cells.
* **Code cells: 15 lines or fewer** (20 is the hard limit). Move long code to
  `course_helpers/extra/nbNN.py`, and say in the text what that code does. Never hide the agac
  feature the notebook teaches: the YAML, the command and the output stay visible.

## 7. Truth rules

* **Every number comes from a cell that ran.** Print it, or assert it with
  `check(label, actual, expected)`, so a later agac change stops the build instead of leaving a
  wrong sentence. Every `agac(...)` call that the text depends on passes `expect=<exit code>`.
* Label an assumption as **Assumption:** and an estimate as **Estimate:**. Say what was not
  tested: **Not tested here:**.
* Before you finish, reread each "all", "never", "only", "always" and "because", and check it
  against the code or a run.
* Where the docs disagree with the code, say so in a **⚠️ Docs and code disagree** note, with the
  docs path and what the code really does (PLAN.md section 9 has the known cases).
* The sandbox mock: its answers are fake. They are the same for the same action, the same
  rendered prompt text and the same attempt. They change when the prompt text changes (not when
  its meaning changes), and a retry is a later attempt, so its answer can differ from the first
  one (`agent_actions/llm/providers/agac/client.py`, `seed_key` and `attempt`). Never say
  "random" or "does not depend on the prompt".

## 8. Running offline

* The default is `agac run ... --sandbox` (the mock vendor). Its output goes to
  `agent_io/sandbox/` and `store/<workflow>.sandbox.db`; read it with `--sandbox` on the read
  commands.
* A run **without** `--sandbox` on `model_vendor: agac-provider` is also offline. Use it where the
  lesson needs real output tables (`outputs:`), which a sandbox run never writes.
* Where an answer must follow the prompt's meaning (repair with a hint, evaluation, tuning,
  golden accuracy), use `StubModel` from `course_helpers.stub_model` and an `endpoints:` entry.
* Start servers on port 0 (a free port) and stop them at the end of the notebook.
* Fixed seeds: `setup.py` seeds Python's `random`; pass `seed:` in sandbox scenarios.

## 9. Diagrams

* Draw a diagram for each system, sequence, timeline or mechanism that is hard to follow in text.
  No decoration. Use `flow(nodes, edges, title=..., note=...)` and `timeline(events, ...)`.
* Below each diagram, explain each box kind, each arrow and each special word.
* A "before and after" shows the same example on both sides.
* Open every exported PNG in `build/figures/` and correct text that is cut off, too small or
  overlapping. A figure that is wider than about 12 inches is too wide; split it.

## 10. The running example

`running_example.stage(name, root)` writes the ticket project as an earlier notebook left it
(`first_action`, `data_flow`; see its docstring). The workflow is `triage`; the 24 tickets are
`T-01` to `T-24`; their correct labels are `running_example.gold()`. A notebook may add its own
stage to `course_helpers/extra/nbNN.py`, built from a shared stage, and must show its changes in
the text (the YAML it adds or edits).

## 11. The helpers (`course_helpers`, imported by `setup.py`)

| Name | What it does |
|---|---|
| `agac(*args, cwd=, expect=, tail=, show=)` | Runs `agac`, prints `$ agac ...`, the output and `[exit code N]`. `expect=` raises when the exit code differs. `tail=N` shows the last N lines. Returns a `Result` (`.code`, `.out`, `.text`, `.lines("word")`) |
| `run(*command, cwd=, expect=)` | The same for any other command |
| `fresh_workspace(name)` | Empties and returns `work/<name>` |
| `write_files(root, {path: text or list or dict})`, `write_yaml(root, path, text)` | Write project files (text is dedented; lists and dicts become JSON) |
| `show_file(path, root=)`, `show_json(value, title=)`, `tree(root)`, `md(text)` | Show a file, a value, a folder tree, Markdown |
| `table(rows, headers, title=, read=)` | A Markdown table with its "How to read it" line |
| `check(label, actual, expected)` | Stops the build when a number in the text is no longer true |
| `check_answer(question, my_answer, correct, why)` | A learner check; `my_answer = None` means "not answered yet" and never fails |
| `store.records(project, action, workflow="triage", sandbox=True)` | The stored records of an action, as a list (`agac records`) |
| `store.answers(project, action, field)` | `{ticket id: value}` of one output field (a failed record gives `None`) |
| `store.dispositions(project)` | `{action: {success: n, failed: n, ...}}` (`agac dispositions --json`) |
| `store.usage(project)`, `store.status(project)` | `agac usage --json` and `agac status --json` as dicts |
| `flow(nodes, edges, title=, note=, layers=)`, `timeline(events, title=)` | Diagrams; `Node(id, label, kind)` with kind llm, tool, hitl, data, check, store, gate, step, bad or good |
| `StubModel(answer)` | A local OpenAI-style model server; `answer(prompt_text, schema_properties, model)` returns a dict, or raises `StubError(status, message, code)` to send an HTTP error. Use `.start()`, `.endpoint_yaml()`, `.calls`, `.stop()` |
| `running_example.stage(name, root)`, `.tickets()`, `.gold()` | The ticket project at a stage, the 24 tickets, their correct labels |

Show each `agac` read command once in plain view before you read the same values with `store.*`.

## 12. Facts checked on v5.1.0 (use them; do not re-derive)

* A record's `source_guid` comes from its content: inserting a new ticket at the top of the
  file leaves all 24 ids unchanged (notebook 01 shows it).
* A failed record stays in the store with `_state: failed`, its output namespace `null` and a
  reason (`_tombstone_reason`). `agac retry` answers only those records.
* An answer that breaks the schema (for example an enum) fails only that record: disposition
  `failed`, reason `parse_error`, exit code 3.
* Exit codes: 0 every record succeeded; 3 the run finished but some records failed; 1 the run
  was refused or crashed (check the message).
* `agac usage` counts calls that returned an answer; an injected rate-limit failure is not counted.
* `agac records --field` takes the full path inside a record: `content.classify.category`.
* An action reads an upstream action only through `dependencies:`; agac does not infer it
  from `context_scope`.
* An unknown key in `agent_actions.yml` is ignored silently; an unknown workflow key is refused.
* `agac traces` has no `--limit` (use `--list`). `agac schema` needs a `templates/` folder.
* Exit code 5: the provider stopped the run (HTTP 402 or `insufficient_quota`); the action's
  status is `interrupted`, and the message says "run again to resume". Show it with
  `StubModel` and `StubError(402, "...", code="insufficient_quota")` (notebook 01, Experiment 1.4).
* Each answer of an online LLM action goes to the store table `checkpoint_output` as soon as it
  arrives; the records table is written when the action's file is done. A stopped run (exit 5, or
  a killed process) resumes from the checkpoint: the next `agac run` sends only the records with
  no answer (12 of 24 after a stop at T-13). `agac records` shows only finished records.
* After a process is killed (SIGKILL), `agac usage` does not count the calls of the killed run
  (24 records answered, 13 calls counted in one test): check before you rely on usage there.
* `StubError(status, message, code=None)`: raise it in a `StubModel` answer function to send an
  HTTP error instead of an answer.
