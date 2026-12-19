# 00 · Start here

**Time:** about 20 minutes. **You need:** the course environment (see `README.md`). You know
Python, YAML and the shell.

**Questions this notebook answers:**

1. What is agac, in one picture?
2. What does the course teach, in which order, and how does each notebook work?
3. Does my setup run agac offline?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb00 as here
work = fresh_workspace("00_start_here")
```

+++
## 1. agac in one picture

**agac** (Agent Actions) runs workflows of model calls that you describe in files. You write
the job; agac does the plumbing: it checks the job before it runs, keeps every answer and its
outcome, and repairs only what failed.

```python cell hidden
here.system_diagram();
```

+++
How to read the diagram, left to right:

* **Grey: your files.** The project file `agent_actions.yml`, one YAML file per workflow, the
  prompts, the schemas (the allowed answers) and the input records.
* **Pink, first: the check before the run.** agac reads the whole workflow and refuses a wrong
  one before the first model call (notebook 02).
* **Blue, green, orange: the three kinds of action.** An **LLM action** calls a model; in the
  sandbox, the offline **mock** answers instead. A **tool action** runs your Python code
  (notebook 06). A **human review action** waits for a person's decision (notebook 19). The
  arrows from the check say that agac runs the actions in the order of their graph.
* **Pink, second: checks on each answer.** The schema, rules and judges (notebooks 01, 07, 08).
* **Purple: the store.** A SQLite database with every record, its outcome at each action, and
  a trace of each call (notebooks 03 and 20).
* **Teal: read and repair.** Commands that read the store, and `agac retry`, which sends only
  the failed records through the same path again (notebook 10).

+++
## 2. Your asks, and where the course answers them

You asked for a course with rules for its structure, its explanations and its truth. Each ask
has a number (`PLAN.md`, section 3) and a place in the course:

| # | Your ask | Where the course answers it |
|---|---|---|
| 1 | A folder of notebooks; all advanced features; end to end | `learn/agac-course/notebooks/`; the coverage table in section 6; the capstones 24 and 25 |
| 2 | Read the sources, number the asks, order the decisions, show the outline | `PLAN.md`: the sources, the 79 feature asks, the 22 decisions, the notebook list |
| 3 | A system diagram first; the problem first; small versions; the ask repeated in each section; final code, changes, limits and practice | Section 1 above; notebook 01; the running example grows by stages; each `📌 Ask` box; the Key points and 🧠 Test yourself of each notebook; notebooks 26 and 27 |
| 4 | Each decision: the question, the options, the choice, the production change and its sign | Each `🧭 Decision` box; notebook 26 lists them all |
| 5 | Short, simple explanations; each term defined at first use; one name for one thing | Each term is in **bold** where it first appears; the glossary in section 7 |
| 6 | Numbered experiments, with a prediction, a table with a reading line, failures in detail | Each `🧪 Experiment NN.K` box, its `🤔 Predict first` line and its table |
| 7 | Diagrams only where they help, each part explained, before and after on one example | The figures, each followed by "How to read" |
| 8 | Interview boxes: the problem, the cause, the solution, the limits | Each `🎤 Say it in the interview` box; notebook 26 |
| 9 | Real numbers only; assumptions and untested claims labelled; mistakes reported | `check(...)` lines (✔) stop the build if a number changes; **Assumption:**, **Estimate:**, **Not tested here:** labels; `⚠️ Docs and code disagree` notes; notebook 27 |
| 10 | Runs top to bottom in a new kernel, fixed seeds, sources unchanged, short cells, images inside, a notes cell | `tools/build.py` runs each notebook in a fresh kernel; every project is written under `work/`; a `✍️ My notes` cell at the end |
| 11 | Later questions: answer first, back up, never change your notes | The build backs up a notebook you changed (`notebooks/.backup/`) and keeps your notes cell |
| 12 | Before "done": run all, view the diagrams, check every ask and term | `tools/check_course.py` checks errors, cell lengths, asks, terms and notes cells |

+++
## 3. The plan: 28 notebooks

The notebooks build on each other, but each one starts from its own files, so you can repeat
one alone. Each names the notebooks it needs at the top.

```python cell
table([[nb, title, part, decisions] for part, nb, title, _teaches, decisions in here.notebooks()],
      headers=["NB", "title", "part", "decisions"], title="The notebooks",
      read="Read top to bottom. The decision numbers (D1–D22) point to the 🧭 Decision boxes.")
```

+++
**Estimate:** 30–45 minutes for a notebook, 15–20 hours for the course.

**The running example.** Most notebooks use one project: a support team sorts 24 customer
**tickets** (T-01 to T-24), drafts replies, and checks them. Each notebook adds one feature to
it and shows the problem that feature solves. Notebook 25 asks you to design a project in
another domain.

+++
## 4. How a notebook works

Every notebook has the same parts, in the same order: the questions, a short review of earlier
notebooks, the sections, the key points, a quiz, and your notes. Inside a section, these boxes
appear:

| Box | What it holds | What you do |
|---|---|---|
| `📌 Ask` and an id, such as A1 | The feature the section teaches, in full, and why the section exists | Read it first: it says what you must be able to explain |
| `🧪 Experiment 2.3 · …` | What we test, what we do, what to look at | Read the three lines, then run the cells |
| `🤔 Predict first` | A question about the next result | Write your guess before you run the cell |
| A table with "How to read it" | The result, and the one line that says how to read it | Compare the numbers the line points to |
| "This failure is the result we want" | A failure shown on purpose, before its repair | Read what failed, how many, and why |
| `🧭 Decision Dn · …` | A design question, the options with their gain and cost, the choice, and what would change in production | Be able to defend the choice and name its limit |
| `🎤 Say it in the interview` | The problem, its cause, agac's solution, the limits | Say it aloud in your own words |
| `⚠️ Docs and code disagree` | A place where the documentation says something the code does not do | Trust the code; notebook 27 collects these |
| `✔ label: value` | A number the text depends on, checked when the notebook ran | Nothing: if the number changes, the build stops |

How to work:

* Run the cells from top to bottom. Every notebook writes its projects in `work/NN_name/`,
  which it empties first, so you can run it again at any time.
* Write in the `✍️ My notes` cell at the end. `tools/build.py` keeps that cell when it rebuilds
  the notebook, and backs up a notebook you changed.
* No API key is needed. The course uses the offline mock, and a small local model server where
  an answer must follow the prompt's meaning.

+++
## 5. Check your setup

#### 🧪 Experiment 0.1 · agac runs a complete project offline
- **What we test:** whether the installed agac can create, run and test a project with no network.
- **What we do:** we create the `sandbox` starter project and run its own tests with `agac sandbox check`.
- **What to look at:** the last line and the exit code.

```python cell
agac("init", "starter", "--template", "sandbox", cwd=work, expect=0, show=False)
check_run = agac("sandbox", "check", "-w", "support_desk", cwd=work / "starter", expect=0, show=False)
print("$", check_run.command, "\n...\n" + check_run.find(r"PASS: all \d+ expectations hold")[0])
check("the starter's own tests", check_run.find(r"PASS: all \d+ expectations hold")[0],
      "PASS: all 58 expectations hold")
```

+++
**What it means:** `agac sandbox check` ran the starter's workflow `support_desk` on the mock and
compared 58 results with the file `sandbox_expected.yml`. All 58 held, so agac, its mock and
this environment work offline. Notebook 12 explains `sandbox check`, and notebook 24 studies this
project.

If this cell fails, read `README.md`, section "Set up".

+++
## 6. Every feature, and where it is taught

`PLAN.md` lists 79 feature asks in 10 areas (A to J). This table reads the notebooks' sources
when it runs: "taught in" lists every notebook with a `📌 Ask` box for the feature.

```python cell
done = here.answered()
rows = [[f["id"], f["feature"], f["level"], ", ".join(done.get(f["id"], [])) or "not yet written"]
        for f in here.catalog()]
table(rows, headers=["ask", "feature", "level", "taught in"], title="The feature asks",
      read="Level: B basic, I intermediate, A advanced. Each ask has at least one notebook.")
print(sum(f["id"] in done for f in here.catalog()), "of", len(rows), "feature asks have a notebook")
```

+++
## 7. Glossary

Each term below is defined in **bold** in the notebook named in its last column. This table reads
`glossary/*.yml` when it runs.

```python cell
terms = here.glossary()
table(terms, headers=["term", "meaning", "NB"], title=f"{len(terms)} terms",
      read="Use these names: the course uses one name for one thing.")
```

+++
## Key points

1. agac runs workflows you describe in files: it checks the whole workflow before the first
   call, keeps each record's answer and outcome in a SQLite store, and repairs only what failed.
2. 28 notebooks, about 15–20 hours (an estimate), one running example of 24 tickets. Each section
   repeats its ask, shows the problem first, and runs numbered experiments with checked numbers.
3. If the starter's 58 tests pass, your setup runs the whole course offline.

+++
## 🧠 Test yourself

1. Name the three kinds of action.
2. What happens to a workflow that agac refuses at the check?
3. What does a `✔` line in a notebook protect you from?
4. Where does a notebook write its projects, and what happens to them when you run it again?

<details><summary>Answers</summary>

1. An LLM action (a model call), a tool action (your Python code), a human review action (a person).
2. It stops before any model call, with exit code 1 and a message that names the mistake.
3. From text that is no longer true: if a later agac gives another number, the build stops.
4. In `work/NN_name/`. The notebook empties that folder first, so each run starts the same way.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
