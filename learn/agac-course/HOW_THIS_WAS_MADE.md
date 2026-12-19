# How this course was made

This file records what was done to make the agac course, in order, with the checks and the
limits. The exact prompts are in `prompts/`:

| File | What it holds |
|---|---|
| `prompts/00_your_request.md` | Your three messages, word for word: the notebook template, "go over docs, skills and courses", "start all iteratively and swarm it" |
| `prompts/01_research_agents.md` | The prompts of the three research agents |
| `prompts/02_author_brief.md` | The brief that every author agent read first |
| `prompts/03_author_agents.md` | The prompts of the seven author agents |
| `PLAN.md` | The plan: sources, assumptions, your asks, the 79 feature asks, the 22 decisions, the notebook list, the mistakes found |
| `STYLE.md` | The rules every notebook follows, the helper API, and the facts checked on v5.1.0 |

## 1. The result

| Item | Count | How it was measured |
|---|---|---|
| Notebooks | 28 (00–27) | `tools/build.py`: each ran top to bottom in a fresh kernel |
| Build of the whole course | 31 minutes, 0 failed cells | The last full build, all 28 in order |
| Feature asks with a section | 79 of 79 | `tools/check_course.py` (each `📌 Ask` box against `PLAN.md` section 4) |
| Design decisions with a record | 22 of 22 (D1–D22) | Notebook 26 reads every `🧭 Decision` box |
| Interview boxes | 55 | Notebook 26 reads every `🎤` box |
| Glossary terms, in bold where first defined | 216, no duplicates | `tools/check_course.py` and a duplicate scan |
| Numbers checked by a run (`✔` lines) | 223 | Notebook 26 reads them from the built notebooks |
| Figures inside the notebooks | 28 | `build/figures/` |
| Places where docs, skills or messages disagree with the code | 55 checked, 54 still true | Notebook 27 |

## 2. The process, step by step

### Step 1 · Read, then plan (your asks 2a–2d)

1. I proposed an outline of 15 notebooks.
2. You asked for more: "go over docs, skills etc and look at courses".
3. Three research agents ran in parallel (`prompts/01_research_agents.md`):
   - **Docs:** all 89 pages of `docs.agent-actions/docs/`, with surprising claims tested against the
     code. Result: a catalog of about 90 features in 10 areas, a learning order, 19 docs mistakes.
   - **Skills and examples:** the four bundled skills, and the 12 example projects run offline from
     copies. Result: all 12 run; the `support_desk` starter passes 58 of 58 checks; features that no
     example uses; the `release_notes` case study.
   - **Courses:** 11 well-known technical courses and the teaching research behind them. Result:
     worked examples, predict-then-run, retrieval quizzes, 30–45 minute notebooks, one running
     example, a capstone in another domain.
4. I wrote `PLAN.md`: 28 notebooks, 79 numbered feature asks, 22 decisions in order. You said
   "start all iteratively and swarm it, don't ask me", so the plan was the approval.

### Step 2 · The foundation (your asks 10a–10e)

- **A separate environment:** `.venv` with `agent-actions==5.1.0` from PyPI, Jupyter and
  matplotlib. The course teaches the released agac, not the repository code.
- **Notebook sources in Markdown** (`src/NN_name.md`): easy to review and diff. `tools/build.py`
  turns each one into a notebook, runs it in a fresh kernel, saves the outputs and the figures
  inside it, keeps your notes cell, and backs up a notebook that you changed by hand.
- **The course check** (`tools/check_course.py`): error outputs, cell lengths, the coverage of the
  feature asks, the bold glossary terms and the notes cells.
- **Shared helpers** (`course_helpers/`): run `agac` and show the command, the output and the exit
  code; read the store as data; draw flow diagrams and timelines; a small local model server
  (`StubModel`) that answers like a provider, for lessons where an answer must follow the prompt;
  `check()`, which stops the build when a number in the text is no longer true.
- **The running example:** 24 support tickets (T-01 to T-24), their correct labels, and a team
  policy (`course_data/`), written at named stages so each notebook can start on its own.

### Step 3 · The model notebooks 00–02

I wrote these myself, to set the shape, tone and density for the other authors. Writing them
found facts that changed the course:

- A schema mismatch fails only its record, not the action (`PLAN.md` said otherwise; corrected).
- agac writes each answer to a checkpoint table of the store when it arrives. A quota stop (HTTP
  402) gives exit code 5, and the next run sends only the records with no answer. Notebook 01 now
  stops agac at the same ticket as the plain script: the script paid for 36 answers to keep 24,
  agac paid for 24.
- The mock's answer depends on the action name, the prompt text and the attempt number.
- `agent_actions.yml` ignores an unknown key without a warning; the workflow file refuses one.

### Step 4 · The swarm: seven authors in parallel

Each author agent read `prompts/02_author_brief.md`, then `STYLE.md`, `PLAN.md` and the model
notebooks. Each owned only its own source, helper module and glossary file, and changed no shared
file and no git state. Each one explored the features against the installed agac first, then
wrote, built, read every output, viewed every figure, and ran the course check until it passed.

| Author | Notebooks | Time |
|---|---|---|
| 1 | 03 records and the store, 04 data flow, 05 guards, routes and joins | about 55 minutes |
| 2 | 06 tools, 07 expectations, 08 judges and custom checks, 09 checkpoint | about 64 minutes |
| 3 | 10 failures and retry, 11 edits and reruns, 12 sandbox testing, 13 run modes and cost | about 73 minutes |
| 4 | 14 versions and voting, 15 branches and loops, 16 dynamic prompts, 17 retrieval | about 68 minutes |
| 5 | 18 databases and outputs, 19 human review, 20 observability | about 55 minutes |
| 6 | 21 evaluation and tuning, 22 integrations, 27 appendix | about 68 minutes |
| 7 | 23 design method, 24 capstone A, 25 capstone B | about 62 minutes |

While they worked, I sent new facts to the authors who needed them (exit code 5, the checkpoint
table, a judge cannot run through an `endpoints:` vendor), and added them to `STYLE.md`.

### Step 5 · Integration (your asks 9d, 11, 12)

1. I read each report, ran the course check on each group, viewed figures, and committed each
   group after it passed.
2. I wrote notebook 26 (interview review). Its decision index, limits table and measured numbers
   are read from the other notebooks when it runs, so they cannot go out of date.
3. I added the 31 cases that the authors found to notebook 27. Each case has a cell that finds the
   claim's exact words in the docs, skill or code, so a later fix of the docs stops the build.
4. I checked the glossary for duplicates, checked repeated `check()` labels, removed model ids
   from a helper, and rebuilt all 28 notebooks in order in fresh kernels.

## 3. Decisions about the course itself

| Question | Choice | Why |
|---|---|---|
| Edit notebooks, or generate them? | Markdown sources and a build tool | Sources diff cleanly; every output is from a real run; a notes cell survives rebuilds |
| Which agac? | `agent-actions==5.1.0` from PyPI, pinned | The course and its numbers stay true while the repository changes |
| Offline answers | The sandbox mock for wiring; `StubModel` where an answer must follow the prompt | The mock's answers are fake; tuning, repair and judges need answers that react to the prompt |
| Numbers in the text | Printed by a cell, or asserted with `check()` | A later agac that behaves differently stops the build instead of leaving a false sentence |
| One example or many | One running example (24 tickets), plus a checkpoint and a capstone in other domains | Each notebook adds one feature to a project you already know; the other domains test transfer |
| Who writes 24 notebooks | Seven parallel authors with file ownership and one brief; the lead writes the model notebooks and integrates | Speed, with one style and no file conflicts |
| Tables that list the whole course (00, 26, 27) | Computed when the notebook runs | They cannot disagree with the notebooks they describe |

## 4. What the course found in agac

- **Docs, skills and messages that disagree with the code:** 55 cases, in notebook 27. 54 still
  hold in v5.1.0. Examples: several pages and skills say the mock answers "at random" or "does not
  depend on the prompt"; the skills' anchor rule is stricter than the code; the design skill
  counts three calls where the code can make five.
- **Possible bugs** (each shown in its notebook):
  - one failed version record with no `retry:` makes the merge fail for every ticket (notebook 14);
  - a guard that filters every record still exits 0 (notebooks 05 and 24);
  - after a killed process, `agac usage` did not count that run's calls (one test, noted in 13);
  - raising `max_iterations` on a finished loop leaves the loop's final action with its old result
    (notebook 15);
  - the preflight warning "no if-guard protects the ref" ignores `{% if field %}` (notebook 19).
- None of these is fixed in the repository. Each can be a separate fix.

## 5. How it was verified

| Check | Command | Result |
|---|---|---|
| Every notebook runs top to bottom in a fresh kernel | `.venv/bin/python tools/build.py` | 28 of 28, 0 failed cells, 31 minutes |
| Asks, terms, notes cells, cell lengths, error outputs | `.venv/bin/python tools/check_course.py` | `Feature asks answered: 79 of 79`, `OK` |
| The setup works offline | Notebook 00, Experiment 0.1 (`agac sandbox check` on the starter) | `PASS: all 58 expectations hold` |
| Figures | Each author viewed its own; I viewed 19 of the 28 | Text fixed where it was cut or overlapping |
| No personal data or model ids in the course | A search of `src/`, `course_helpers/`, `notebooks/` and `prompts/` | None found |

## 6. What was not checked, and the limits

- I spot-checked the 24 notebooks the authors wrote; I did not read every sentence.
- Some features are explained without a run, and labelled **Not tested here**: the VS Code
  extension, `claude plugin install`, real Postgres or MySQL, a paid provider's batch API, Ctrl+C
  (exit code 130), and real model accuracy.
- `StubModel` answers follow rules I chose; they show how a feature works, not how good a real
  model is.
- Notebooks 10–13, 16 and 17 have no diagram. Notebook 27 has 86 cells, above the 20–60 target.
- The course has not been taken by a learner yet, so the time estimates (30–45 minutes per
  notebook, 15–20 hours in total) are estimates.

## 7. How to use and rebuild it

```bash
cd agac-course                       # the folder in this zip, or learn/agac-course in the repo
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/jupyter lab notebooks/     # start with 00_start_here.ipynb
.venv/bin/python tools/build.py      # rebuild every notebook (about 30 minutes)
.venv/bin/python tools/check_course.py
```

Notebooks 02, 18, 22, 23 and 27 read the agent-actions repository (its docs, examples or plugin files) when they run. You can open and read every notebook from this folder alone. To rebuild those five, keep this folder at `learn/agac-course/` inside a checkout of the repository.

To make a course like this for another project, start from `prompts/00_your_request.md` (the
template), and reuse `STYLE.md`, `tools/` and `course_helpers/` with your own running example.

## 8. The commits (branch `docs/agac-course`)

| Commit | What |
|---|---|
| `eb34df248` | The plan |
| `5df0a20f8` | The foundation and notebooks 00–02 |
| `dee57667f` | Notebook 01 shows a quota stop and its resume |
| `9a545f532` | Notebooks 03–05 |
| `6ce4fa425` | Notebooks 18–20 |
| `706e41dd2` | Notebooks 23–25 |
| `61d29019f` | Notebooks 06–09 |
| `60ebab4d8` | Notebooks 14–17, 21, 22, 26 and 27 |
| `b4696f696` | Notebooks 10–13 |
| `f2234571f` | Neutral model names, numbered repeat labels, plan note |
| `aa5f4aa7d` | All 28 notebooks rebuilt in a fresh kernel |
