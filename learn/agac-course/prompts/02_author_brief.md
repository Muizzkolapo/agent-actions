# The brief every author agent read first

> The prompts are copied word for word from the session. Paths under `/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/` were a temporary folder of that session: `course_swarm_brief.md` there is `prompts/02_author_brief.md` here, and `tools/dump.py` printed a notebook's outputs.

````markdown
# Brief for a notebook author of the agac course

You write some notebooks of a Jupyter course that teaches agac (Agent Actions) v5.1.0, a
declarative YAML framework for LLM workflows, from the first workflow to every advanced feature.
The learner's goal is to **explain and defend agac's design decisions in an interview**. Other
authors write other notebooks at the same time, in the same folder. The course lead integrates.

## 1. Where things are

| Path | What |
|---|---|
| `/home/user/agent-actions/learn/agac-course/` | The course. Work only here |
| `STYLE.md` (in the course) | **The rules. Read all of it first, sections 1–12** |
| `PLAN.md` (in the course) | Section 4: the feature asks (the full text of each ask). Section 5: the decisions. Section 6: the notebook list. Section 9: docs mistakes already found |
| `src/00_start_here.md`, `src/01_why_agac.md`, `src/02_project_and_first_action.md` | **The model notebooks. Read 01 and 02 completely and copy their shape, tone and density** |
| `notebooks/01_why_agac.ipynb`, `notebooks/02_project_and_first_action.ipynb` | The built models with outputs |
| `course_helpers/*.py` | Shared helpers (STYLE.md section 11). Read `running_example.py`, `store.py`, `shell.py`, `stub_model.py`, `diagrams.py` |
| `course_helpers/extra/nb01.py`, `nb02.py` | Examples of a notebook's own helper module |
| `.venv/` (in the course) | Python 3.11 with `agent-actions==5.1.0` from PyPI, Jupyter, matplotlib. Use `.venv/bin/python` and `.venv/bin/agac` |
| `.venv/lib/python3.11/site-packages/agent_actions/` | **The code the notebooks run. When the docs and this code disagree, the code wins** |
| `/home/user/agent-actions/docs.agent-actions/docs/` | The docs (89 pages): `guides/`, `reference/`, `tutorials/` |
| `/home/user/agent-actions/agent_actions/skills/` | The four bundled skills (design method, patterns, anti-patterns) |
| `/home/user/agent-actions/examples/` | 12 example projects. Copy one into `work/` before you run it; never run it in place |
| `/tmp/claude-0/-home-user-agent-actions/a8423608-375d-582a-8624-d58344dd222a/scratchpad/tools/dump.py` | Prints every output of a built notebook: `.venv/bin/python <that path> notebooks/NN_name.ipynb` |

## 2. What you may change

* Yours: `src/NN_name.md`, `course_helpers/extra/nbNN.py`, `glossary/NN.yml` for your notebooks
  only, and scratch folders `work/_scratch_NN/` (or your own folder in the scratchpad above).
* **Never** change `course_helpers/*.py` (the shared helpers), `tools/`, `STYLE.md`, `PLAN.md`,
  `course_data/`, `README.md`, another author's files, or any file outside `learn/agac-course/`.
  If a shared helper lacks something, write it in your `extra/nbNN.py` and ask for the change in
  your report.
* **Never** commit, push, open a PR, or change git state. Never change the repo's docs or code,
  even where they are wrong: record the mistake (section 6 of this brief).
* No network in a notebook (no downloads, no `pip`, no GitHub). If a feature needs the network,
  say so with **Not tested here:** and explain it without running it.
* Start local servers on port 0 and stop them before the notebook ends.

## 3. How to work, for each notebook

1. Read the feature asks of your notebook in `PLAN.md` section 4 and the decisions in section 5.
   Read the relevant docs pages, skill references and the code that implements the feature.
2. **Explore first.** Try each feature against the installed agac in a scratch folder, before you
   write a sentence about it. Write down what really happens: commands, exit codes, messages,
   counts. Start from `running_example.stage("data_flow", ...)` or `stage("first_action", ...)`
   when the ticket project fits; build a small project of your own when it does not.
3. Write `src/NN_name.md` in the format of STYLE.md section 2, with the order of section 4 and the
   parts of section 5. Put long setup code in `course_helpers/extra/nbNN.py`, but keep the YAML,
   the command and the output of the feature you teach visible in the notebook.
4. Build: `cd /home/user/agent-actions/learn/agac-course && .venv/bin/python tools/build.py NN`.
   A failed cell leaves `notebooks/NN_name.FAILED.ipynb` and prints the error.
5. Read every output with the dump tool. Check each sentence against the output under it. Open
   every PNG in `build/figures/NN_name/` with the Read tool and fix text that is cut, too small or
   overlapping (the flow() helper wraps labels at 20 characters; keep a diagram to about 8 boxes).
6. `.venv/bin/python tools/check_course.py NN` must print `OK`.
7. Repeat until the notebook is right. A notebook should build in under about 3 minutes.

## 4. The quality bar (the model notebooks show it)

* Each feature ask of your notebook gets a section that starts with the `> **📌 Ask X9 · …**` box,
  with the full ask text written as what the learner must explain and do, and **Why this
  section:**. If a notebook has many asks (13 has nine), group small ones, but every ask id gets
  its own `📌 Ask` box.
* Each section: the problem shown failing first (real output, counts, one real record with the
  correct value, the wrong value and the cause), then the feature, then a before and after on the
  same record or command.
* At least three numbered experiments per notebook (`🧪 Experiment NN.K`), with the three lines,
  a `🤔 Predict first` where the result is not obvious, a table with `read=`, then **What it
  means:** and **Consequence:**. Say before a failing cell whether the failure is wanted.
* One `🧭 Decision` record for each decision your notebook owns (PLAN.md section 5): the real
  options with gain and cost, **Choice:** with the reason, **In production:** with **the sign
  that would make us change**. Ground the options in what you ran or read in the code.
* One `🎤 Say it in the interview` box after each important topic.
* One check per section (a `<details>` question that explains every option, or `check_answer`).
* `🔁 Review first`: three questions on the notebooks one to three before yours (use PLAN.md
  section 6 for their topics), answers hidden.
* **Key points** (one per question at the top), **🧠 Test yourself** (5–8 questions, answers
  hidden), and the `+++ notes` cell, exactly as in the models.
* 30–45 minutes of work, 20–60 cells, at most four new ideas. Code cells of 15 lines or fewer.

## 5. Writing and truth (read STYLE.md sections 6 and 7 too)

* Simple, plain English: short sentences, active voice, common words, one idea per sentence,
  lists for steps. Name the subject ("the action `draft_reply` fails 3 records", not "it fails").
* Define each special word in **bold** where it first appears, and add it to `glossary/NN.yml`
  (a YAML list of `{term, definition, first: "NN"}`; quote a definition that holds a colon).
  Do not redefine a term from `glossary/00.yml`–`02.yml`. A term that belongs to an earlier
  notebook of another author (see PLAN.md section 6): explain it in plain words where you use it,
  but do not put it in your glossary file.
* Use the glossary's names: a record is a "record", an action an "action".
* Every number in the text comes from a cell that ran: print it, or assert it with
  `check(label, actual, expected)`. Every `agac(...)` call that the text relies on has `expect=`.
* Label **Assumption:**, **Estimate:** and **Not tested here:**. Reread every "all", "never",
  "only", "always" and "because" against the code or a run.
* The mock: its answers are fake and fit the schema; they are the same for the same action,
  rendered prompt text and attempt; they change when the prompt text changes or on a later attempt.
  Never write "random" or "does not depend on the prompt". Where an answer must follow the
  prompt's meaning, use `StubModel` with an `endpoints:` entry (see notebook 01, Experiment 1.6,
  and `course_helpers/extra/nb01.py`, `use_local_model`).
* Where the docs say something the code does not do, write a `⚠️ Docs and code disagree` note with
  the docs path and what the code does, and list it in your report (notebook 27 collects them).

## 6. Facts already checked on v5.1.0 (STYLE.md section 12 has more)

* Exit codes of `agac run`: 0 all records succeeded; 3 finished with failed records; 1 refused or
  stopped; batch runs that are not finished use 4 (check it).
* A second `agac run` of an unchanged workflow prints `Step 1/1 classify — already complete` and
  calls nothing.
* `agac retry -w W --sandbox --scenario happy` answers only the failed records.
* A scenario `actions: {classify: {errors: {rate: 0.25, kinds: [rate_limit]}}}` with `seed: 7` on
  the `first_action` stage gives exit 3, 15 success and 9 failed (notebook 01 uses it).
* `agac dispositions --json` gives per action: success, failed_checks, failed, exhausted,
  guard_skipped, unprocessed, passthrough, filtered, skipped, deferred, total, records, sent_elsewhere.
* The record id (`source_guid`) is computed from the record's content: 24 of 24 ids stay the same
  when a new ticket is put at the top of the file.
* An answer that breaks the schema fails only its record (`parse_error`), and the warning says
  "the answer did not parse" although the answer parsed.
* `agac inspect action -w W NAME` shows the resolved model, what the action reads and writes, its
  prompt and the JSON schema it sends.
* `agac schema -w W` needs a `templates/` folder (the stages make one). Its "Output" column lists
  the schema fields plus, by name only, the observed fields.
* An action must list in `dependencies:` every upstream action it reads; agac does not infer it.
* `prompt_debug: true` prints each rendered prompt and the context block.
* Known traps from the docs survey: `agac clean --all` deletes `staging/`; `retention_runs` counts
  days; a bare-string guard is accepted; tiktoken needs the network; `agac traces --stats` needs at
  least 20 pairs; `agac traces` has no `--limit` (use `--list`).
* `examples/release_notes` has no `retry:` (the chaos preset gives exit 3), and its sink writes
  `release/RELEASE_NOTES.md` into the project during a sandbox run. `agac init X --template
  sandbox` (workflow `support_desk`) passes 58 of 58 `agac sandbox check` expectations in about
  6 s. `examples/ticket_triage_warehouse` needs `python seed_warehouse.py` first. All 7
  `sandbox_expected.yml` files of the examples pass.

Added later by the course lead:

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

## 7. Your report (your final message)

Keep it short and factual:

1. The files you wrote.
2. For each notebook: the asks covered (ids), the decisions, the number of experiments, the build
   time, and the result of `check_course.py NN`.
3. New facts you verified that other notebooks may need (with the command that shows them).
4. Each place where the docs or messages disagree with the code: the docs path or message, what
   it says, what the code does, how you showed it. Notebook 27 collects these.
5. What you could not test, and why.
6. Changes you need in shared helpers (none is fine).

````
