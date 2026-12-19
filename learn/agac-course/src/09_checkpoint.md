# 09 · Checkpoint project

**Time:** about 45 minutes. **You need:** notebooks 02 to 08.

**Questions this notebook answers:**

1. Can you complete a small workflow in a new domain with the parts of notebooks 02 to 08?
2. How does `agac sandbox check` grade a workflow, and why are its counts the same on every run?
3. Which design decision of the course does each part of your workflow follow?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb09 as here
work = fresh_workspace("09_checkpoint")
project = here.scaffold(work / "reviews")
```

+++
## 🔁 Review first

1. Why does a value that follows from a written rule belong in a tool action and not in a prompt?
2. What is the difference between `repair: none` and `repair: auto`?
3. Why must the grader of an answer not be the action that wrote it?

<details><summary>Answer</summary>

1. A tool gives the exact value with no model call, and a sandbox run runs its real code, so the
   rule is tested offline (notebook 06).
2. `none` checks the rules and stores a verdict but asks nothing again; `auto` asks again for the
   failed records, with the failed rules and their hints (notebook 07).
3. A self-grade shares the blind spot of the answer; a separate judge can disagree (notebook 08).
</details>

+++
## 1. The brief

> **📌 Review · A new domain.** You complete a workflow that sorts product reviews, using only
> what notebooks 02 to 08 taught: actions, prompts, schemas, dependencies, seed data, a guard, a
> tool, a check tool and a rule. A test file grades it.
>
> **Why this section:** you can defend a design only if you can build one. A new domain shows
> whether you learned the ideas or only the ticket project.

A small online shop sells one kettle. Customers leave short reviews with 1 to 5 stars. The shop
wants, for each of the twelve reviews below:

1. a sentiment (positive, mixed or negative) and a topic (delivery, quality, price or support);
2. a sign when one sentiment holds more than 60% of the reviews (a broken prompt often looks like that);
3. the team that follows up, from the shop's policy, by topic;
4. a public reply to each review that is not positive, of at most 40 words.

```python cell
table([[i, "★" * s, t] for i, s, t in here.REVIEWS], headers=["id", "stars", "text"],
      title="The twelve reviews (agent_workflow/reviews/agent_io/staging/reviews.json)",
      read="Each review becomes one record; the stars and the text are its fields.")
show_file(project / "seed_data/shop_policy.yml", root=project)
```

+++
```python cell hidden
here.workflow_diagram();
```

+++
How to read the diagram: **grey** is data, **blue** an LLM action, **pink** a check tool, **green**
a record tool, and **yellow** the guard on `draft_reply`. An arrow says which action reads which.
The label `7 reviews` is the number of reviews that are not positive under this notebook's scenario.

<details><summary>❓ Check: which items of the brief are jobs for code, not for a model? (click)</summary>

Item 3 (the team follows from the policy by topic: a record tool) and item 2 (a share across all
reviews: a check tool, which needs every record at once). Items 1 and 4 need the meaning of the text.
</details>

The **rubric** is the list of what the grader looks at, and where it reads it: the result of
`agac sandbox check` and of `agac expect list`.

| Criterion | What shows it | Notebook |
|---|---|---|
| The workflow loads and runs | the row `exit code 0` | 02, 04 |
| Code decides the team | the row `route_review success 12` | 06 |
| The guard skips the positive reviews and keeps them | the row `draft_reply guard_skipped 5` | 05 |
| Every reply passes its rules | the row `draft_reply failed_checks 0` | 07 |
| The 40-word rule is declared on `draft_reply` | `agac expect list` | 07 |
| You can say why each part is built as it is | section 4, in your own words | 02–08 |

+++
## 2. The scaffold

A **scaffold** is a project with every file written except a few marked gaps. The course wrote
every file but five gaps. These files are complete; read them once:

* `tools/reviews/route.py`: the function `route_review`, which reads the team from the policy.
* `schema/reviews/*.yml`: the schemas `rating` (sentiment and topic, with their allowed values),
  `routing` and `reply`.
* `sandbox.yml`: the scenario. The mock answers both LLM actions; this file fixes the sentiment
  the mock gives from the stars, so the counts do not depend on the words of your prompt.
* `sandbox_expected.yml`: the expected outcomes that `agac sandbox check` compares.

```python cell
tree(project, skip=["staging"])
show_file(project / "sandbox_expected.yml", root=project)
```

+++
The workflow and the prompt file, with a line `GAP n` where your answer goes:

```python cell
md("**`agent_workflow/reviews/agent_config/reviews.yml`** (the scaffold)\n\n```yaml\n"
   + here.WORKFLOW_TEMPLATE + "```")
md("**`prompt_store/reviews.md`** (the scaffold)\n\n```text\n" + here.PROMPTS + "```")
```

+++
<details><summary>❓ Check: <code>sandbox_expected.yml</code> states <code>draft_reply: {guard_skipped: 5}</code>. Which reviews are these 5? (click)</summary>

The reviews with 4 or 5 stars: R-01, R-04, R-07, R-10 and R-11. `sandbox.yml` pins their
sentiment to `positive`, and the guard of `draft_reply` skips a positive review.
</details>

What each gap needs (the notebook that taught it is in brackets):

| Gap | Where | What to write |
|---|---|---|
| 1 | the prompt `Rate` | The line that gives the model the review's text (02) |
| 2 | `route_review` | The two lines that make it run the Python function `route_review` (06) |
| 3 | `draft_reply` | The line that names every action it reads (04) |
| 4 | `draft_reply` | A guard: run only for a review that is not positive; the others go on unchanged (05) |
| 5 | `draft_reply` | An `expect:` block: at most 40 words, a longer reply asked again with a hint (07) |

+++
## 3. Your answers, and the grade

Write each answer as text in the cell below, with the indentation of a key at the start of the
line (the notebook indents it into the file). Leave an answer as `None` to use the model
solution. The cell after it says which one ran for each gap.

```python cell
answers = {
    1: None,     # for example: "Stars again: {{ source.stars }}"  (one line of the prompt)
    2: None,     # two lines, such as "kind: ...\nimpl: ..."
    3: None,     # one line
    4: None,     # one line: guard: {condition: "...", on_false: ...}
    5: None,     # several lines, starting with "expect:"
}
```

+++
```python cell
used = here.build(project, answers)
table(used, headers=["gap", "what it needs", "which ran"], title="What the build used",
      read="'model solution' means your answer was None; set it in the cell above and run again.")
```

+++
#### 🧪 Experiment 9.1 · Grade the workflow
- **What we test:** whether the completed workflow gives every outcome of `sandbox_expected.yml`.
- **What we do:** `agac sandbox check -w reviews`, then the rubric.
- **What to look at:** the `PASS` or `FAIL` line, each `✗` row, and the rubric marks.

`agac sandbox check` runs the workflow in the sandbox from the start (as `--fresh`), reads the
outcomes, and prints one row for each value of the expected file (notebook 12 explains it fully).

```python cell
result = here.grade(project)
table(here.rubric(project, result), headers=["criterion", "what shows it", "mark"],
      title="Your rubric", read="✔ holds, ✘ does not. The last criterion of the rubric above is yours to say aloud.")
if all(a is None for a in answers.values()):
    check("the model solution passes", result.code, 0)
    check("expected values that hold", result.find(r"PASS: all (\d+) expectations hold")[0], "13")
```

+++
**What it means:** with the model solution, all 13 expected values hold and the check exits 0.
With your answers, each `✗` row names the value that differs and both numbers. A refused
workflow writes no result: then the check compares only the exit code of the run (1, not 0) and
fails, and the reason is the preflight message of the run (Experiment 9.2 shows one).

<details><summary>💡 The model solution (click only after you tried)</summary>

```text
GAP 1:  Review: {{ source.text }}
GAP 2:  kind: tool
        impl: route_review
GAP 3:  dependencies: [rate, route_review]
GAP 4:  guard: {condition: "rate.sentiment != 'positive'", on_false: skip}
GAP 5:  expect:
          repair: auto
          expectations:
            - {id: reply_short, type: word_count_between, field: reply, params: {max: 40},
               hint: "Cut the reply to at most 40 words."}
```

Why each one: the prompt must print a field the action observes (`source.text`); `kind: tool`
and `impl` name the function, which `@udf_tool` registered; `draft_reply` reads `rate` and
`route_review`, and agac does not infer a dependency; `skip` keeps the positive reviews for later
actions, `filter` would drop them; `repair: auto` sends the failed rule and its hint.
</details>

+++
#### 🧪 Experiment 9.2 · How the grader sees two common mistakes
- **What we test:** what the check reports for a missing dependency and for the wrong guard.
- **What we do:** we build with the model solution, except one gap at a time.
- **What to look at:** the exit code of the check, and which rubric rows fail.

> **🤔 Predict first:** `on_false: filter` instead of `skip`. The 5 positive reviews still get no
> reply. Which row fails?

These failures are the result we want.

```python cell
mistakes = {3: "dependencies: [rate]", 4: "guard: {condition: \"rate.sentiment != 'positive'\", on_false: filter}"}
rows = []
for gap, wrong in mistakes.items():
    here.build(project, {gap: wrong})
    graded = here.grade(project, show=False)
    failing = [r[1] for r in here.rubric(project, graded) if r[2] == "✘"]
    rows.append([f"GAP {gap}: {wrong}", graded.code, ", ".join(failing)])
    reason = graded.find(r"PreFlightValidationError: draft_reply: names 'route_review'[^,]+,")
    print(reason[0] if reason else graded.lines("guard_skipped")[0].strip())
table(rows, headers=["mistake", "exit code of the check", "rubric rows that fail"], title="Two mistakes, two signals",
      read="A refused workflow fails every row; a wrong guard shows only in the count it changes.")
```

+++
**What it means:** without `route_review` in `dependencies`, preflight refused the workflow,
because the prompt of `draft_reply` reads `route_review.queue`. The run exited 1 and wrote no
result, so the check compared only the exit code and failed, and every rubric row failed with it
(even `agac expect list`, which runs the same preflight). With `filter`, the workflow runs and every action completes; only the
count changes: the 5 positive reviews are `filtered`, not `guard_skipped`. The replies look the
same; a later action would not see those 5 records at all.

**Consequence:** an expected file catches a wiring mistake that the output alone hides. A test
that states counts is stricter than "the run exited 0".

+++
#### 🧪 Experiment 9.3 · Why the counts are the same on every run
- **What we test:** whether the grade depends on the run, and on the scenario.
- **What we do:** the check twice with the model solution, then once with the built-in `chaos`
  scenario.
- **What to look at:** the exit codes and the rows that change.

> **🤔 Predict first:** the `chaos` scenario adds faults and keeps only the stubs of `sandbox.yml`,
> not its pins. Which counts change?

```python cell
here.build(project, {}, quiet=True)
codes = [here.grade(project, show=False).code for _ in range(2)]
chaos = here.grade(project, scenario="chaos", show=False)
print("model solution, twice:", codes, "| with --scenario chaos:", chaos.code)
print(*[line.strip() for line in chaos.out.splitlines() if line.strip().startswith("✗")], sep="\n")
check("the same grade twice", codes, [0, 0])
```

+++
**What it means:** the same files gave the same grade twice: the mock decides the same way for the
same action, prompt text, attempt and seed. The `chaos` preset dropped the pins and added faults, so
the sentiments, the guard counts and the exit code changed, and the check failed. An expected file
belongs to one scenario; a second scenario needs its own file (`--expected`).

+++
## 4. Design recap

Each part of the workflow follows a decision of notebooks 02 to 08. Say each row aloud:

| Part of the workflow | Decision | Why it is built this way |
|---|---|---|
| `rate` has an `intent`, a schema with enums and a fixed place in the graph | D2 (02) | One job per action, checked before any call |
| `draft_reply` lists `rate` and `route_review` in `dependencies` and `observe` | D3 (04) | agac checks every reference before the run (Experiment 9.2) |
| Each review is a record with its own outcome; a failure stays with its record | D4, D5 (03) | One bad review costs only itself, and `agac retry` sends only it |
| The guard uses `skip`, not `filter` | D6 (05) | The positive reviews stay for later actions |
| `route_review` is a tool, `sentiment_mix` a shipped check tool | D8 (06) | A written rule is exact and free in code; a cross-record sign needs all records |
| `reply_short` is a rule with `repair: auto` and a hint | D9 (07) | A prompt line is a wish; a rule after the answer is a guarantee |
| No action grades its own reply; the sandbox tests wiring, not quality | D10 (08) | A grade must be able to disagree with the writer |

> **🎤 Say it in the interview**
> - **The problem:** a shop wanted reviews sorted, routed and answered, with replies short enough
>   and no reply to happy customers.
> - **Why it is hard:** a model's answers vary, a prompt cannot enforce a rule, and a test must not
>   depend on the model's words.
> - **How I built it with agac:** two LLM actions with enum schemas; a tool for the team, because
>   the policy decides it; a shipped check tool on the sentiment mix; a guard with `skip`; a length
>   rule with `repair: auto`. A scenario pins the mock's sentiment, and `agac sandbox check`
>   compares 13 outcomes with an expected file.
> - **The limits I must admit:** the sandbox proves the wiring and the counts, not the quality of
>   the replies; that needs real or stand-in answers, a judge and golden records (notebook 08).

+++
## Key points

1. A new workflow uses the same parts: LLM actions with schemas, `dependencies` and `observe`,
   seed data, a tool for what a rule decides, a check tool, a guard, and an `expect:` rule.
2. `agac sandbox check` runs the workflow fresh in the sandbox and compares each value of
   `sandbox_expected.yml`; it exits 0 only when all hold (13 here). Pins make the counts
   independent of the prompt's words, so the same files give the same grade every time.
3. Each part follows a decision: one job per action (D2), declared context (D3), outcomes per
   record (D4, D5), `skip` against `filter` (D6), code for rules (D8), rules after the answer
   (D9), and no self-grading (D10).

+++
## 🧠 Test yourself

1. Why does the prompt `Rate` need `{{ source.text }}` and not `{{ source.body }}`?
2. You forget `route_review` in `dependencies` of `draft_reply`. What does the check report, and why?
3. `on_false: filter` gives the same replies as `skip`. Why does the expected file fail?
4. Why does `sandbox.yml` pin the sentiment, but not the topic?
5. The check passes. Does that prove the replies are good? What would?
6. Why is `route_review` a tool and `rate` an LLM action?

<details><summary>Answers</summary>

1. The record's field is `text`, and the action observes `source.text`; a field the record does
   not have is refused before the run.
2. The run is refused (the prompt reads `route_review.queue`, which is not upstream), so it writes no
   result: the check compares only the run's exit code (1, not 0) and exits 1.
3. The count differs: the 5 positive reviews are `filtered`, not `guard_skipped`, and a later action
   would not see them.
4. The guard reads the sentiment, so its counts must not depend on the mock's answers. The topic
   decides only the team's name, and the expected file does not count teams.
5. No: the mock's replies are fake. Real or stand-in answers, a judge and golden records test the
   quality (notebook 08).
6. The team follows from a written rule (the policy) over a field the record has: code gives it
   exactly and for free. The sentiment needs the meaning of the text: only a model can read it.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
