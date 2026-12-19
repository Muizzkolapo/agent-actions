# 23 · The design method

**Time:** about 45 minutes. **You need:** notebooks 02–15 (the core, the reliability part and
the composition part).

**Questions this notebook answers:**

1. What are the nine steps of the skills' design method, and what does each step make you
   write down?
2. Which twelve anti-patterns does the skill name, and how do you find them in a workflow?
3. What does the ten-line review check, and what does it miss?
4. How do you grow a workflow in small versions, so that each version fixes one real gap?

**🔁 Review first** (notebooks 20–22):

1. `agac traces --diff A B --stats` compares two labelled runs. Why does it need at least 20
   pairs of records before it tests a change?
2. `agac tune` scores a new prompt on two sets of records. Which ones, and why does it need
   the second set?
3. How many skills ship with agac, and how do you give them to a coding assistant?

<details><summary>Answers</summary>

1. With fewer pairs, a difference can come from chance alone. Under 20 pairs the table shows
   the effects with no interval and no test, and says that the sample is too small.
2. The sample (records with failures of the last run), where the tuner rewrites the prompt, and
   the held-back records, which the tuner never sees. A prompt that only fits the sample would
   look better there; the held-back records show if the gain is real.
3. Four. `agac skills install --claude` (or `--codex`) copies them into the assistant's skills
   folder. This notebook teaches the design method of one of them, `agac-workflow-design`.
</details>

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb23 as here
work = fresh_workspace("23_design_method")
```

+++
## 1. The method on paper

> **📌 Ask 23a · The nine steps of the design method.** You can name the nine steps of the
> skill's design method, say what each step makes you write down, and apply them to a task.
>
> **Why this section:** a workflow that runs is not yet a good workflow. The YAML can be valid
> while one action does three jobs or nothing checks the result. The method makes you decide
> these things before you write YAML.

A **design method** is a fixed list of questions that you answer in order, before you write
any YAML. Each answer is a decision that a reviewer can read. agac ships one in its skill
`agac-workflow-design`. We read the table from the skill that the course's agac installed:

```python cell
steps = here.method_steps()
table(steps, headers=["step", "the question", "write down"],
      title="The design method of agac-workflow-design (read from the installed skill)",
      read="Answer the questions from top to bottom: each answer limits the next one.")
check("steps in the design method", len(steps), 9)
```

+++
Step 3 uses the skill's word **unit of outcome**: one decision or one artifact that one action
produces for one record. "Give the change a type" is one unit of outcome; "write the release
note" is another. One action should make one of them (notebook 02 showed the required `intent`,
which names it).

The skill applies the method to one task, its **worked example** `release_notes`: "For each
merged pull request, write a release note that a user who does not read code can follow. Leave
out internal changes. Publish the notes of a release as one Markdown file." Here is its answer
to each step, read from the skill's reference file. The same files are the example project
`examples/release_notes`. We copy it into the work folder (never run an example in place); this
copy is v0, the first version of our case study:

```python cell
table([[d[0], d[1]] for d in here.worked_decisions()], headers=["step", "decision"],
      title="The worked example, step by step (references/worked-example.md)",
      read="Each row is one written decision. Step 8 makes a claim about cost; Experiment 23.1 tests it.")
v0 = here.copy_example(work / "v0")
show_file(v0 / here.WORKFLOW, root=v0)
```

+++
```python cell hidden
here.graph_diagram();
```

+++
How to read the diagram:

* **Blue** boxes are LLM actions; each pull request (one record) enters `summarize_change`.
* **Yellow** boxes decide the path: the router `by_type` sends each record to one writer; the
  join `notes` gathers the two writers under one name (notebook 05).
* **Pink** is a check across records: `agac.check_distinct` warns when the headlines all open
  the same way (notebook 06). **Green** is a tool action: the sink `publish`
  (`terminal: true`: a last step that writes outside agac and passes its records on).

`agac inspect` lists the same actions and runs the checks before the run:

```python cell
agac("inspect", "-w", "release_notes", cwd=v0, expect=0)
```

+++
Each step of the method is a place where an earlier notebook made a decision. This index is
the link between the method and the decisions D1–D22 of the course:

| Step | The decisions it uses | Where you met them |
|---|---|---|
| 1. Outcome, 2. Record | D4 (a stable record id, a durable store), D5 (each record keeps its outcome) | 03 |
| 3. Units of outcome | D2 (an action is one unit of outcome, with an `intent`) | 02 |
| 4. Kind of each step | D8 (let code decide what code can decide) | 06 |
| 5. Context | D3 (each action declares its context, checked before the run) | 04 |
| 6. Control flow | D6 (guards), D7 (router and join), D15 (versions), D16 (branches and loops) | 05, 14, 15 |
| 7. Checks | D9 (rules and repair), D10 (judges, never self-grading), D19 (human review) | 07, 08, 19 |
| 8. Cost and scale | D14 (batch and online), D11 (retry) | 10, 13 |
| 9. Test and compare | D13 (the mock and `sandbox check`), D20 (traces and statistics) | 12, 20 |

#### 🧪 Experiment 23.1 · Count the calls of one record
- **What we test:** the claim of step 8: "Three LLM calls at most per record (one classify,
  one write, plus repair rounds)".
- **What we do:** a scenario makes every rule of the three LLM actions fail. The rule of
  `summarize_change` heals on its second attempt; the writers' rules never heal. So every
  repair round runs. We read `agac usage`.
- **What to look at:** the calls of each action, divided by its records.

> **🤔 Predict first:** `summarize_change` has `max_iterations: 2`; the writers keep the
> default. How many calls can one published note cost?

`agac usage` counts the calls that returned an answer, by kind (`main` or `repair`); `agac
dispositions` counts the records of each action. The next cell shows both once; the cell after
it reads their numbers.

```python cell
write_yaml(v0, "scenarios/worst_case.yml", """
seed: 0
actions:
  summarize_change: {break_rules: {rules: all, rate: 1.0, heal_on_attempt: 2}}
  write_feature_note: {break_rules: {rules: all, rate: 1.0}}   # never heals
  write_fix_note: {break_rules: {rules: all, rate: 1.0}}       # never heals
""")
agac("run", "-w", "release_notes", "--sandbox", "--scenario", "scenarios/worst_case.yml",
     cwd=v0, expect=0, tail=4)
agac("usage", "-w", "release_notes", "--sandbox", cwd=v0, expect=0, head=11)
agac("dispositions", "-w", "release_notes", "--sandbox", cwd=v0, expect=0, head=12)
```

+++
```python cell
use = store.usage(v0, workflow="release_notes")["actions"]
done = store.dispositions(v0, workflow="release_notes")
rows = [[a, use[a]["calls"], done[a]["total"], use[a]["calls"] // done[a]["total"]]
        for a in ["summarize_change", "write_feature_note", "write_fix_note"]]
table(rows, headers=["action", "calls", "records", "calls per record"], title="Every repair round used",
      read="A published note passes summarize_change once and one writer once: add those two numbers.")
worst = rows[0][3] + rows[2][3]
check("calls for one published note, at most", worst, 5)
```

+++
**What it means:** `summarize_change` can cost 2 calls per record (`max_iterations: 2`), and a
writer 3 (the default `max_iterations` is 3). One published note can cost 5 calls, not 3. The
run still ends with exit code 0: the notes that failed their length rule after the last round
are kept (`failed_checks`) and published.

**Consequence:** count the calls from the settings (`max_iterations`, versions, judge votes,
and later `retry:`), not from the happy path. Step 8 is where a wrong count becomes a wrong
budget.

⚠️ **Docs and code disagree.** `agac-workflow-design/references/worked-example.md`, step 8,
says "Three LLM calls at most per record". With the example's own settings, the code makes up
to 5 (this experiment). Notebook 27 lists it.

> **🎤 Say it in the interview**
> - **The problem:** a workflow can be valid YAML and still be a bad design: one action does
>   three jobs, every action reads the whole input, nothing checks the result.
> - **Why it happened:** the YAML is written first, and each choice is made where it is typed,
>   so nobody sees the whole design.
> - **How agac solves it:** the skill's method asks nine questions in order (outcome, record,
>   units of outcome, kind, context, control flow, checks, cost, test) and each answer maps to
>   a building block that agac checks before the run.
> - **The limits I must admit:** the method is a checklist for people. agac checks the wiring,
>   not the split into actions or the cost; even the skill's own example counts its calls wrong.

<details><summary>❓ Check: a teammate writes the YAML first and fills in the nine steps afterwards. What do they lose? (click)</summary>

The order. Each answer limits the next one: the record (step 2) decides what a file tool can count
(step 4); the units of outcome (step 3) decide which actions exist before you choose their kind
and context; the checks (step 7) decide the repair calls that step 8 must count. Written after
the YAML, the steps describe choices that were already made, often by accident.
</details>

+++
## 2. The anti-patterns and the review

> **📌 Ask 23b · The twelve anti-patterns and the ten-line review.** You can name the
> anti-patterns of the skill, find them in a workflow, and review a design line by line with
> evidence from commands.
>
> **Why this section:** a reviewer does not have time to answer nine questions again. A short
> list of known mistakes and a ten-line checklist make a review fast and repeatable.

An **anti-pattern** is a design that looks reasonable and is known to fail, with the repair
that the skill gives for it. The skill lists them:

```python cell
bad = here.anti_patterns()
table([[i, row[0], row[2]] for i, row in enumerate(bad, 1)], headers=["#", "you see", "do this instead"],
      title="The anti-patterns of agac-workflow-design (read from the installed skill)",
      read="Columns 2 and 3 are the skill's words. The skill also gives the reason for each one.")
check("anti-patterns", len(bad), 12)
```

+++
Some anti-patterns can be found by reading the workflow file. `here.design_facts` reads it and
counts what the review needs: the kinds of action, the guards and routes, and the actions that
observe a field of the input (`source.*`):

```python cell
facts = here.design_facts(v0)
table([[k, v] for k, v in facts.items()], headers=["fact", "value in v0"],
      title="What the workflow file of v0 says",
      read="Only summarize_change reads source.*; the router replaces guards; two tools do the code work.")
```

+++
<details><summary>❓ Check: which anti-patterns does this design show? (click for the answer)</summary>

```yaml
- name: handle_ticket
  prompt: "Classify the ticket, write the reply, then rate your reply from 1 to 5."
  context_scope: {observe: [source.*]}
- name: count_by_category
  prompt: "Count how many tickets of each category you saw today."
  guard: {condition: 'handle_ticket.rating >= 3', on_false: filter}
```

**1** (one prompt classifies, writes and grades: the rating passes its own reply), **2**
(`source.*` on an action that needs two fields), and **4** (a model counts; a file tool does it
for free and gives the same answer each time). Worse, an LLM action sees one record at a time,
so `count_by_category` cannot see the other tickets at all. The guard is
also a trap: a filtered record never reaches a later count, so the count misses the tickets
that were rated low (gotcha 4 of the skill). It is not anti-pattern 3, because there is only one
guard and one path.
</details>

A **design review** checks a design line by line, each line with evidence. The skill gives ten
lines:

```python cell
lines = here.review_lines()
for i, line in enumerate(lines, 1):
    print(f"{i:2}. {line}")
check("lines in the review", len(lines), 10)
```

+++
We review v0. Lines 1–9 read the files and the runs above. Line 10 needs two commands. The
second one fails: **this failure is the result we want**, because it is the first gap.

```python cell
agac("run", "-w", "release_notes", "--sandbox", "--fresh", cwd=v0, expect=0, tail=3)
no_file = agac("sandbox", "check", "-w", "release_notes", cwd=v0, expect=2)
```

+++
```python cell
review = [
    [1, "pass", f"{facts['named actions']} actions with an intent (plus the router and the join)"],
    [2, "pass", "agac inspect: validated (exit 0)"],
    [3, "pass", f"fields that are required: true, per schema: {here.required_fields(v0)}"],
    [4, "pass", f"only {facts['actions that observe source.*']} reads source.*; the writers read the summary"],
    [5, "pass", f"tools: {facts['tool actions']}"], [6, "pass", "rules live in expect:, not in a writer's prompt"],
    [7, "partly", "the headline has no check; Experiment 23.2 finds a fault with no recovery"],
    [8, "pass", f"routes {facts['routers']}, joins {facts['joins']}, guards {facts['guards']}"],
    [9, "pass", f"at most {worst} calls per note (Experiment 23.1); an estimate, no prices"],
    [10, "gap", f"run exit 0; sandbox check exit {no_file.code}: no sandbox_expected.yml"]]
table(review, headers=["line", "verdict", "evidence"], title="The ten-line review of v0",
      read="Each verdict cites a file or a command of this notebook. Line 10 is the first gap.")
```

+++
**What it means:** the shipped example passes most lines. Line 10 asks that `agac sandbox
check` pins the counts you expect, and v0 has nothing to pin them: the check stops with exit
code 2 before any run. Line 7 is only "partly": the review asks for checks where faults start,
but it does not name the faults of the transport (rate limits, timeouts). The next section shows
that gap failing.

> **🎤 Say it in the interview**
> - **The problem:** reviews of workflows were slow and depended on the reviewer.
> - **Why it happened:** there was no shared list of what a good design has and what a bad one
>   looks like.
> - **How agac solves it:** the skill names twelve anti-patterns with their repairs, and a
>   ten-line review; each line can be answered from the files or from one command.
> - **The limits I must admit:** the review checks the design, not every fault of a run. It
>   does not ask for `retry:`, and it passed an example whose sink writes into the project
>   during a test run (section 3).

+++
## 3. Grow it in small versions

> **📌 Ask 3c · Small versions.** You can grow a workflow one version at a time, where each
> version fixes one gap that the version before it showed, with the failure first and a before
> and after on the same command.
>
> **Why this section:** a big rewrite hides which change fixed what. One gap per version keeps
> each repair small, tested and explainable.

```python cell hidden
here.versions_timeline([[0, "v0: the shipped example; nothing pins its counts"],
                        [1, "v1: an expectations file; the chaos preset fails"],
                        [2, "v2: retry; a test run overwrites the real notes"],
                        [3, "v3: is_sandbox_run(); the path follows the current folder"],
                        [4, "v4: a path from the project root"]]);
```

+++
How to read the timeline: each point is one version, from left to right. The text says what
the version adds, then the gap that it shows. The grey point is the shipped example; the green
points are our repairs.

### v1: pin the counts

An expectations file, `sandbox_expected.yml`, states what a sandbox run must produce: its
exit code and the counts of each action (notebook 12). `agac sandbox check` runs the workflow
in the sandbox and compares. We read the counts once with `agac dispositions`:

```python cell
v1 = here.copy_project(v0, work / "v1")
agac("run", "-w", "release_notes", "--sandbox", cwd=v1, expect=0, show=False)
agac("dispositions", "-w", "release_notes", "--sandbox", cwd=v1, expect=0, head=14)
agac("records", "-w", "release_notes", "-A", "summarize_change", "--sandbox", "--field",
     "content.summarize_change.change_type", cwd=v1, expect=0)
types = store.answers(v1, "summarize_change", "change_type", workflow="release_notes")
print(types)
check("the types of pr-103 and pr-101", (types["pr-103"], types["pr-101"]), ("internal", "fix"))
```

+++
The mock gave `pr-103` (the cache refactor) the type `internal`, so the router filtered it. It
gave the CSV export `pr-101`, a feature, the type `fix`: its answers fit the rule
`accepted_values`, not the meaning. The counts below test the wiring, not the labels.

We write the counts that matter. A key that is not in the file is not checked.

```python cell
write_yaml(v1, "sandbox_expected.yml", """
exit_code: 0
actions:
  summarize_change: {status: completed, success: 4}
  by_type: {success: 3, filtered: 1}        # pr-103, the internal refactor, gets no note
  write_fix_note: {success: 3}
  write_feature_note: {sent_elsewhere: 3}
  publish: {status: completed, success: 3}
""")
here.sandbox_check(v1, "release_notes", expect=0)
```

+++
v1 passes line 10. Now we rehearse a bad day with the chaos preset (`--scenario chaos`,
notebook 12). Here it is, as agac's code defines it:

```python cell
from agent_actions.llm.providers.agac.scenario import PRESETS
show_json(PRESETS["chaos"], title="The chaos preset (agent_actions/llm/providers/agac/scenario.py)")
```

+++
About one call in ten fails (a rate limit, a timeout, a cut-off or an empty answer), and about
one answer in five breaks a rule. Each fault heals on the second attempt of its record
(`heal_on_attempt: 2`). A repair or a retry is a later attempt, and a later attempt gets another
mock answer, so a chaos run can end with other counts than a happy run. It gets its own small
expectations file.

#### 🧪 Experiment 23.2 · The chaos preset on v1
- **What we test:** whether v1 survives the faults of a real provider.
- **What we do:** `agac sandbox check --scenario chaos` against `chaos_expected.yml`, which says
  only "exit code 0, no failed record at `summarize_change`".
- **What to look at:** the exit code of the run, and which pull request lost its note.

> **🤔 Predict first:** every fault of `chaos` heals on the second attempt. Does v1 make a
> second attempt?

This failure is the result we want: it shows the second gap.

```python cell
write_yaml(v1, "chaos_expected.yml", """
exit_code: 0
actions:
  summarize_change: {failed: 0}
""")
chaos_v1 = here.sandbox_check(v1, "release_notes", "--scenario", "chaos",
                              "--expected", "chaos_expected.yml", expect=1)
```

+++
```python cell
failed = [r for r in store.records(v1, "summarize_change", workflow="release_notes") if r["_state"] == "failed"]
before_chaos = here.chaos_counts(v1)
lost = failed[0]
table([[lost["content"]["source"]["id"], lost["content"]["source"]["title"], "a fix note",
        "no note (summarize_change: null)", lost["_tombstone_reason"][:60]]],
      headers=["record", "title", "correct", "got", "cause"], title="The pull request that lost its note",
      read="A real fix that users saw is missing from RELEASE_NOTES.md, and publish still says completed.")
check("records that failed under chaos", len(failed), 1)
check("notes in release/RELEASE_NOTES.md after the chaos run", here.note_count(v1 / here.NOTES), 2)
```

+++
**What it means:** one rate limit on the first call of `pr-102` failed the record, because v1
has no `retry:` block, and retry is off until such a block exists (notebook 10). The run exits
3, the rest of the workflow goes on, and the published file has 2 notes instead of the 3 of a
happy run.

**Consequence:** a real run would publish release notes without the Safari login fix, and only
the exit code would say so.

### v2: retry the transport faults

```python cell
v2 = here.copy_project(v1, work / "v2")
here.edit(v2, here.WORKFLOW, "    file_type: [json]\n",
          "    file_type: [json]\n  retry: {max_attempts: 3}      # a rate limit or a timeout is sent again\n")
chaos_v2 = here.sandbox_check(v2, "release_notes", "--scenario", "chaos",
                              "--expected", "chaos_expected.yml", expect=0)
after_chaos = here.chaos_counts(v2)
happy_v2 = here.sandbox_check(v2, "release_notes", expect=0, rows="none")
after_happy = here.chaos_counts(v2)
```

+++
```python cell
table([["v1, chaos", chaos_v1.code, *before_chaos], ["v2, chaos", chaos_v2.code, *after_chaos],
       ["v2, happy (no faults)", happy_v2.code, *after_happy]],
      headers=["version, scenario", "check exit code", "failed at summarize_change", "feature notes written"],
      title="The same check before and after retry",
      read="Row 1 to row 2: one block of YAML turns exit 1 into 0, and pr-102 keeps its note. Rows 2 and 3: chaos and happy differ.")
```

+++
The skill's building-block table says `retry` is for "Always, for a real run"
(`references/building-blocks.md`), but neither the nine steps nor the ten review lines ask for
it, and the worked example has none. Add a line to your own review: "`--scenario chaos`
completes".

#### 🧪 Experiment 23.3 · A test run and the real notes
- **What we test:** what a sandbox run does to a file that a tool writes itself.
- **What we do:** we put last release's notes, written by a person, at `release/RELEASE_NOTES.md`.
  Then we run the check, as a CI job would.
- **What to look at:** the first line of the file before and after.

> **🤔 Predict first:** a sandbox run writes its output to `agent_io/sandbox/` and its own store.
> Is `release/` safe?

This failure is a problem, not a wanted result: a test destroys real data.

```python cell
write_files(v2, {here.NOTES: "## Reports export to CSV\n\nOpen a report and choose Export, then CSV.\n"})
before = (v2 / here.NOTES).read_text().splitlines()[0]
here.sandbox_check(v2, "release_notes", expect=0, rows="none")
after = (v2 / here.NOTES).read_text().splitlines()[0]
table([["before the check", before], ["after the check", after]], headers=["when", "first line of release/RELEASE_NOTES.md"],
      title="The real notes after a test run", read="The person's notes are gone; the mock's words replaced them.")
check("the test run replaced the real notes", before != after, True)
```

+++
**What it means:** agac keeps its own output apart in a sandbox run, but it does not move a file
that a tool writes itself. The tool `publish` writes the same path in both kinds of run, so the
mock's text replaced the real notes. A **side effect** is a change that an action makes outside
agac's own output, here a file in the project.

### v3: let the tool know it is a test

Two repairs exist. We try both on the same check.

```python cell
v3 = here.copy_project(v2, work / "v3")
here.edit(v3, here.TOOL, "from agent_actions import udf_tool", "from agent_actions import is_sandbox_run, udf_tool")
here.edit(v3, here.TOOL, "    folder = Path(output_dir)\n",
          '    folder = Path(output_dir) / "sandbox" if is_sandbox_run() else Path(output_dir)\n')
write_files(v3, {here.NOTES: "## Reports export to CSV\n\nOpen a report and choose Export, then CSV.\n"})
here.sandbox_check(v3, "release_notes", expect=0, rows="none")
```

+++
```python cell
stub = here.copy_project(v2, work / "v3_stub")
write_yaml(stub, "sandbox.yml", "actions:\n  publish: {stub: true}   # a stubbed terminal tool runs nothing\n")
write_files(stub, {here.NOTES: "## Reports export to CSV\n\nOpen a report and choose Export, then CSV.\n"})
here.sandbox_check(stub, "release_notes", expect=0, rows="none")
rows = [[name, (p / here.NOTES).read_text().splitlines()[0], (p / "release/sandbox/RELEASE_NOTES.md").exists()]
        for name, p in [("v2 (before)", v2), ("v3: is_sandbox_run()", v3), ("v3_stub: stub: true", stub)]]
table(rows, headers=["version", "first line of the real notes after the check", "a test copy written"],
      title="The same check, three versions", read="Both repairs keep the real notes; only is_sandbox_run() still runs the tool's code.")
```

+++
| Repair | What we gain | What it costs |
|---|---|---|
| `is_sandbox_run()` in the tool (v3) | The tool's code runs in every test, and its output can be read in `release/sandbox/` | You change the tool's code, and each tool with a side effect needs the same care |
| `stub: true` in `sandbox.yml` | No code change; a stubbed terminal tool runs nothing | The tool's code is never tested offline: a bug in `publish` shows only in a real run |

We keep v3, because the sink's code is part of what the test must prove.

#### 🧪 Experiment 23.4 · Run v3 from a subfolder
- **What we test:** where `publish` writes when you start agac from another folder of the project.
- **What we do:** we run v3 from `prompt_store/`, as notebook 02 showed that agac allows.
- **What to look at:** the path of each `RELEASE_NOTES.md`.

This result is a problem: the file lands in the wrong folder.

```python cell
agac("run", "-w", "release_notes", "--sandbox", "--fresh", cwd=v3 / "prompt_store", expect=0, tail=1)
found = sorted(str(p.relative_to(v3)) for p in v3.rglob("RELEASE_NOTES.md"))
table([[f, "the real notes" if f == here.NOTES else "a test copy"] for f in found], headers=["file in v3", "what it is"],
      title="Every RELEASE_NOTES.md in v3 after a run from prompt_store/",
      read="The newest test copy is under prompt_store/, not under the project's release/sandbox/.")
check("a file under prompt_store/", (v3 / "prompt_store/release/sandbox/RELEASE_NOTES.md").exists(), True)
```

+++
**What it means:** agac finds the project from any subfolder, but `Path("release")` in the tool
is relative to the folder where the command started. The tool wrote
`prompt_store/release/sandbox/RELEASE_NOTES.md`.

**🧩 Your turn:** change the line of `publish.py` that builds `folder`, so that the file always
lands under the project root, from any folder. Write your version before you open the answer.

<details><summary>Answer</summary>

The tool file is `tools/release_notes/publish.py`, so the project root is two folders above its
folder: `Path(__file__).resolve().parents[2]`. Build the path from there:
`root = Path(__file__).resolve().parents[2] / output_dir`, then add `/ "sandbox"` in a test.
The next cell applies it as v4.
</details>

### v4: a path from the project root

```python cell
v4 = here.copy_project(v3, work / "v4")
here.edit(v4, here.TOOL, '    folder = Path(output_dir) / "sandbox" if is_sandbox_run() else Path(output_dir)\n',
          "    root = Path(__file__).resolve().parents[2] / output_dir   # tools/release_notes/ -> project root\n"
          '    folder = root / "sandbox" if is_sandbox_run() else root\n')
agac("run", "-w", "release_notes", "--sandbox", "--fresh", cwd=v4 / "prompt_store", expect=0, tail=1)
print(sorted(str(p.relative_to(v4)) for p in v4.rglob("RELEASE_NOTES.md")))
check("a file under prompt_store/", (v4 / "prompt_store/release").exists(), False)
```

+++
**What it means:** the same command from the same subfolder now writes
`release/sandbox/RELEASE_NOTES.md` at the project root. v4 still has two gaps that we leave
open: the headline has no check (anti-pattern 5: its quality is only in the prompt), and the
notes that fail their length rule are still published (Experiment 23.1). **Not tested here:**
step 9 also asks for a labelled baseline run and `agac traces --diff --stats` on real answers;
that needs a real model (notebook 20).

+++
## 4. Two mistakes in the skills

> **📌 Ask 9d · Report mistakes.** You can check a claim of the skills against the code with one
> run, and report where they disagree.
>
> **Why this section:** an assistant that follows a skill repeats its mistakes. You must know
> which claims the code does not support.

The design skill says three times that the mock "answers at random":

```python cell
table(here.skill_lines(r"(?i)at random"), headers=["file", "line", "text"],
      title="Where the installed skills say 'at random'", read="Three places, all in agac-workflow-design.")
```

+++
#### 🧪 Experiment 23.5 · Does the mock answer at random?
- **What we test:** whether two runs of the same workflow get the same answers.
- **What we do:** two `--fresh` sandbox runs of v4, then one more after we change one word of the
  prompt `Summarize_Change`.
- **What to look at:** the router's split and a fingerprint (an MD5 hash) of the published notes.

```python cell
def split_and_hash():
    out = agac("run", "-w", "release_notes", "--sandbox", "--fresh", cwd=v4, expect=0, show=False)
    return out.find(r"feature \d+, fix \d+")[0], here.fingerprint(v4 / "release/sandbox/RELEASE_NOTES.md")
runs = [["run 1", *split_and_hash()], ["run 2, the same files", *split_and_hash()]]
here.edit(v4, "prompt_store/release_notes.md", "Read this merged pull request.", "Read the merged pull request.")
runs.append(["run 3, one word changed", *split_and_hash()])
table(runs, headers=["run", "by_type", "MD5 of the notes"], title="Three sandbox runs of v4",
      read="Runs 1 and 2 are equal. One word of prompt text changes the answers.")
check("two runs give the same notes", runs[0][2] == runs[1][2], True)
```

+++
**What it means:** the mock's answers are the same for the same action, the same rendered prompt
text and the same attempt. They change when the prompt text changes, even by one word that does
not change its meaning. That is not "at random": a test can pin the counts, which is why
`sandbox check` works at all.

⚠️ **Docs and code disagree.** `agac-workflow-design/SKILL.md` (gotcha 5),
`references/building-blocks.md` and `references/worked-example.md` say the mock answers at random
and that "which case each record takes changes from run to run". Two runs of the same files give
the same split and the same notes (this experiment). Notebook 27 lists it.

Rule 1 of the skill `agac-agent-skills` says: "Every dependency needs at least one field in
observe." The field that ties a dependency to the action is its anchor.

#### 🧪 Experiment 23.6 · Must the anchor be in observe?
- **What we test:** whether the check before the run accepts an anchor in `passthrough`.
- **What we do:** we make `headlines_vary` depend on `summarize_change` too, and carry
  `summarize_change.change_type` in `passthrough` only. Then we remove that line.
- **What to look at:** the exit code of `agac inspect`, and the words of the refusal.

The second `agac inspect` fails, and this failure is the result we want: with no anchor at all,
the check refuses the workflow.

```python cell
anchor = here.copy_project(v4, work / "anchor")
here.edit(anchor, here.WORKFLOW, "    dependencies: [notes]\n", "    dependencies: [notes, summarize_change]\n")
here.edit(anchor, here.WORKFLOW, "      observe: [notes.headline]\n",
          "      observe: [notes.headline]\n      passthrough: [summarize_change.change_type]\n")
accepted = agac("inspect", "-w", "release_notes", cwd=anchor, expect=0, head=1)
here.edit(anchor, here.WORKFLOW, "      passthrough: [summarize_change.change_type]\n", "")
refused = agac("inspect", "-w", "release_notes", cwd=anchor, expect=1, show=False)
print(refused.find(r"dependency 'summarize_change' declared but not referenced in context_scope\. .*? from dependencies\.")[0])
table([["passthrough only", accepted.code], ["neither observe nor passthrough", refused.code]],
      headers=["where the anchor of summarize_change is", "agac inspect exit code"],
      title="The anchor rule, as the check applies it", read="0 is accepted, 1 is refused.")
```

+++
**What it means:** the check accepts an anchor in `observe` or in `passthrough`; its own message
says "observe or passthrough". With neither, it refuses the workflow before any call.

⚠️ **Docs and code disagree.** `agac-agent-skills/SKILL.md`, rule 1, and
`references/context-scoping.md` ("Dependency anchor rule") say the anchor must be in `observe`.
The check (`validation/dep_observe_validator.py`) reads `observe` and `passthrough`. An anchor in
`passthrough` is cheaper: it is not sent to the model. Notebook 27 lists it.

<details><summary>❓ Check: an assistant follows rule 1 and adds a field to <code>observe</code> only to anchor a dependency that the prompt never reads. What does it cost? (click)</summary>

The field goes to the model on every record, as part of the context block (notebook 02), and it
costs tokens and attention for nothing. Rule 3 of the same skill says to remove an observed field
that the prompt does not use. `passthrough` satisfies the check and sends nothing to the model.
</details>

+++
## 5. The changes, version by version

> **📌 Ask 3e · Final code, a change table, limits and practice questions.** You can say what
> each version changed, which gap it fixed, and how you know.
>
> **Why this section:** in an interview you defend a change with its evidence, not with "it
> looked better".

```python cell
changes = [["v1", "sandbox_expected.yml", "nothing pinned the counts", f"check exit {no_file.code} -> 0"],
           ["v2", "retry: {max_attempts: 3}", "chaos failed pr-102", f"chaos check exit {chaos_v1.code} -> {chaos_v2.code}"],
           ["v3", "is_sandbox_run() in publish", "a test replaced the real notes", "real notes kept"],
           ["v4", "path from the project root", "the file followed the current folder", "no file in prompt_store/"]]
table(changes, headers=["version", "change", "gap it fixed", "evidence (this notebook)"],
      title="release_notes, grown one gap at a time", read="Read each row left to right: change, gap, proof.")
show_file(v4 / here.TOOL, root=v4)   # the final tool, with the repairs of v3 and v4
```

+++
> **🎤 Say it in the interview**
> - **The problem:** the skill's own worked example passed its review, yet lost a note under
>   faults and overwrote real notes during a test.
> - **Why it happened:** the review checks the design on paper; transport faults and side
>   effects show only when you run the workflow under a bad scenario.
> - **How agac solves it:** `sandbox check` pins the counts, the chaos preset rehearses faults,
>   `retry:` heals them, and `is_sandbox_run()` lets a tool keep a test away from real files.
> - **The limits I must admit:** the sandbox proves the wiring, not the quality of a note; a
>   tool's side effects are my job, not agac's; and the method itself forgets `retry:`.

+++
## Key points

1. The nine steps: outcome, record, units of outcome, kind of each step, context, control flow,
   checks, cost and scale, test and compare. Each one is a written decision, tied to a decision
   of the course (D2–D20).
2. The skill names twelve anti-patterns, each with a repair; some can be read from the workflow
   file (who reads `source.*`, guards versus a router, a model that counts).
3. The ten-line review checks the design with evidence. It missed two real gaps of the worked
   example: no `retry:` (the chaos preset failed `pr-102`) and a sink with a side effect.
4. Grow a workflow one gap per version: show the failure, make one change, run the same command
   again (here v0 to v4).

+++
## 🧠 Test yourself

1. Which step of the method decides between a tool and an LLM action, and which decision of the
   course backs it?
2. What is a unit of outcome? Give one from `release_notes`.
3. A workflow has three guards on three parallel actions, by type. Which anti-pattern is it,
   and what is the repair?
4. Why did the chaos preset fail v1, while a happy run passed?
5. Why does a chaos check get its own expectations file?
6. Name two ways to keep a sink from writing real files in a sandbox run, and the cost of each.
7. The skill says the mock answers at random. What does the code do instead?
8. Must a dependency's anchor be in `observe`?

<details><summary>Answers</summary>

1. Step 4, kind of each step; D8 (let code decide what code can decide).
2. One decision or one artifact that one action produces for one record: the change type of
   `summarize_change`, or the note of `write_fix_note`.
3. Anti-pattern 3 (records take different paths through a chain of guards). Use `- route:` with
   cases and a `default:`, then `- join:`.
4. v1 had no `retry:`, so the first rate limit failed `pr-102`. Every fault of chaos heals on the
   second attempt, and only retry made one.
5. A fault and its repair are extra attempts, and a later attempt gets another mock answer, so the
   counts differ from a happy run.
6. `is_sandbox_run()` in the tool (the code still runs and is tested; you change code), or
   `stub: true` in `sandbox.yml` (no code change; the tool is never tested offline).
7. The same answer for the same action, rendered prompt text and attempt; a new prompt text or a
   later attempt gives another answer.
8. No. The check accepts `observe` or `passthrough`; rule 1 of `agac-agent-skills` is too strict.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
