# 26 · Interview review

**Time:** about 45 minutes, plus practice. **You need:** as many notebooks as you took; each
answer names the notebook that shows it.

**Questions this notebook answers:**

1. How do I answer a "why did agac do this?" question in four parts, with a number from a run?
2. What are agac's 22 design decisions, and what would make each one change?
3. Which limits must I admit, and how do I say them?
4. Can I answer the common questions without notes?

**🔁 Review first:**

1. (Notebook 23) Name two gaps of `examples/release_notes` that the case study fixed.
2. (Notebook 24) A guard in `support_desk` filters every record. What exit code does the run give?
3. (Notebook 25) What does a passing `agac sandbox check` prove, and what does it not prove?

<details><summary>Answers</summary>

1. Any two of: no expectations file; no `retry:`, so the chaos preset loses a note; the sink
   writes the real notes file during a sandbox run; the file path follows the current folder.
2. 0: the run prints "Successfully completed" although no record reached the later actions.
   Only the expected counts of `sandbox check` show the problem.
3. It proves the wiring: the actions run in order, the counts and statuses match the file. It
   does not prove that a real model's answers are good: the mock's answers are fake.
</details>

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb26 as here
work = fresh_workspace("26_interview_review")
measured = here.checked_values()
print(len(measured), "checked numbers from the built notebooks")
```

+++
## 1. The four-part answer

> **📌 Ask 8 · Interview boxes: the problem, the cause, the solution, the limits, in your
> words.** You can answer a design question about agac in four parts, and back it with a number
> that a notebook measured.
>
> **Why this section:** an interviewer asks "why?" to see whether you understand the trade-off,
> not whether you remember the feature. Four parts keep the answer short and honest.

Every 🎤 box of this course has the same four parts. Use them for any "why" question:

| Part | What you say | Example: "Why does agac keep each answer in a checkpoint?" |
|---|---|---|
| **The problem** | What went wrong without the feature, with a number | A plain script stopped at ticket 13 and lost 12 paid answers |
| **Why it happened** | The cause, in one sentence | It kept the answers in memory and wrote them only at the end |
| **How agac solves it** | The mechanism, named exactly | Each answer goes to the store's checkpoint table when it arrives; the next run sends only the records with no answer |
| **The limits I must admit** | What it does not do, and when you would choose otherwise | It saves paid answers, not wrong ones; a retry cannot fix a wrong answer |

A number makes an answer believable. These are the numbers notebook 01 measured and checked when
it ran (each `✔` line of a notebook is in the table `measured`):

```python cell
example = {label: value for (nb, label), value in measured.items() if nb == "01"}
table([[label, value] for label, value in example.items()], headers=["notebook 01 measured", "value"],
      title="Numbers you can quote about notebook 01",
      read="Quote the pair: 'the plain script paid for 36 answers to keep 24; agac paid for 24'.")
check("the plain script paid", example["answers the plain script paid for"], "36")
check("agac paid", example["answers agac paid for"], "24")
```

+++
#### 🧪 Experiment 26.1 · Back a claim with one command
- **What we test:** the claim "one failed record does not stop the run" (decision D5), on the
  three-action ticket project.
- **What we do:** a sandbox run with the built-in `chaos` scenario (random-looking but seeded
  faults), then `agac retry`.
- **What to look at:** the disposition counts of each action, and what happens to the records
  after a failed one.

> **🤔 Predict first:** `summarize` fails some records. What happens to those records at
> `draft_reply`, which reads `summarize`?

This failure is the result we want: it is the evidence for the answer.

```python cell
triage = running_example.stage("data_flow", work / "triage")
agac("run", "-w", "triage", "--sandbox", "--scenario", "chaos", cwd=triage, expect=3, tail=2)
counts = store.dispositions(triage)
table([[a, c["success"], c["failed"], c["unprocessed"]] for a, c in counts.items()],
      headers=["action", "success", "failed", "unprocessed"], title="One chaos run, 24 tickets",
      read="A record that failed upstream is 'unprocessed' downstream: it is not sent, and not paid for.")
```

+++
```python cell
agac("retry", "-w", "triage", "--sandbox", "--scenario", "happy", cwd=triage, expect=0, tail=2)
after = store.dispositions(triage)
check("every action has 24 successes after the retry", {a: c["success"] for a, c in after.items()},
      {a: 24 for a in after})
```

+++
**What it means:** the failed records of `summarize` did not stop the run; agac did not send
them to `draft_reply` (they are `unprocessed` there), and `agac retry` repaired both actions for
those records only.

**Consequence:** in an interview, say the claim, name the command that shows it, and give the
count: "one chaos run failed some records of `summarize`; the run went on; `draft_reply` did not
pay for them; `agac retry` repaired them."

+++
## 2. The 22 decisions

> **📌 Ask 4 · Each decision: the question, the options, the choice and why, the production
> change and its sign.** You can state each decision in one line, find the notebook that argues
> it, and say what would make you change it.
>
> **Why this section:** most design questions are one of these 22, asked in other words.

This table reads every `🧭 Decision` box of the course when the notebook runs:

```python cell
decisions = here.decisions()
table([[d.id, d.question, d.notebook] for d in decisions], headers=["#", "question", "NB"],
      title="The decision index", read="Each decision follows from the one before; the NB column names the full record.")
check("decision records in the course", [d.id for d in decisions], [f"D{i}" for i in range(1, 23)])
```

+++
Each choice in one line, with the sign that would change it. Read one, close the notebook, and
say it aloud:

```python cell
import re
for d in decisions:
    sign = re.sub(r"^\s*(it)?:\*\*\s*", "", d.production.split("sign that would make us change")[-1])
    md(f"**{d.id} · {d.question}** (notebook {d.notebook})  \n**Choice:** {d.choice}  \n"
       f"**Change it when:** {sign}")
```

+++
The decisions form a chain. Say the chain when an interviewer asks "what is the core idea?":

1. **D1, D2:** the job is files, cut into actions with one outcome each, in a graph fixed
   before the run. Everything else follows from this.
2. **D3, D4, D5:** because the graph is known, agac can check every reference before a call,
   name every record by its content, and keep an outcome per record and action.
3. **D6–D10:** on that base, control flow (guards, routes), code where code decides (tools), and
   quality checks (rules, repair, judges) are declared steps, not hidden code.
4. **D11–D14:** reliability: retry for transport errors, repair for broken answers, named reruns,
   the sandbox as a test harness, batch with recovery in phases.
5. **D15–D19:** composition and data: versions and votes, unrolled loops, local retrieval as a
   step, database snapshots, human review as a step.
6. **D20–D22:** improvement and reach: traces and statistics, tuning on held-back records,
   assistants (skills and MCP) and a stability policy.

<details><summary>❓ Check: an interviewer says "a static graph is too rigid". Which decisions answer, and what do you admit? (click)</summary>

D2 and D16. The graph is fixed so that agac can check it before a call, resume it, retry it per
record and test it in the sandbox; loops and branches are unrolled at load time, so they keep
these guarantees. Admit the limit from D16: at most 10 loop rounds, and a job whose next step
must be chosen by the model at run time (an agent) fits a static graph badly.
</details>

+++
## 3. The limits to admit

> **📌 Ask 9b · Assumptions and untested claims labelled; the limits stated.** You can name the
> limits of each feature without being asked, and say what you would do about each.
>
> **Why this section:** an answer that admits its limit is trusted; an answer that hides one is
> tested until it breaks.

This table reads "The limits I must admit" from every 🎤 box of the course:

```python cell
boxes = here.boxes()
rows = [[b.notebook, b.topic, b.parts.get("The limits I must admit", "")] for b in boxes]
table(rows, headers=["NB", "topic", "the limits I must admit"], title=f"{len(rows)} interview boxes",
      read="Read one row, then say the limit and what you would do about it.")
```

+++
How to say a limit without losing the argument, in three steps:

1. **Admit it plainly:** "agac checks the shape of an answer, not its meaning."
2. **Bound it:** "That limit applies to the schema check; rules and judges check meaning."
3. **Say what you would do:** "So I add a judge with votes, calibrate it on golden records,
   and let it block only after it agrees with people."

Six limits come back in many boxes. Know them by heart:

| Limit | Where it shows | What you do about it |
|---|---|---|
| The mock tests the wiring, not the quality | 02, 09, 12, 24, 25 | Golden records, judges, evaluation on a real or stand-in model (08, 21) |
| Exit code 0 does not mean good answers | 05, 10, 24 | `failure_limit`, expected counts in `sandbox check`, value checks on `agac records` |
| An edit re-runs nothing until you name a rerun | 06, 11, 15 | `--dry-run` then `--rerun`; read the "edited since it completed" warning |
| Some typos are accepted without a word | 02, 05 | `agac inspect action`, sandbox runs before paid runs |
| A tool's side effects are the author's job | 06, 23 | `is_sandbox_run()`, `stub: true` in the scenario |
| Retry repeats the question | 01, 07, 10 | Repair with a hint, a better prompt, or a fix action |

+++
## 4. The question bank

> **📌 Ask 3e · Final code, a change table, limits and practice questions.** You can answer each
> common question in four parts, and name the notebook and the number behind it.
>
> **Why this section:** practice with the questions you will hear, before you hear them.

Read a question, answer it aloud in four parts, then open the model answer. Each answer is short
on purpose; the notebook it names has the details.

### Fundamentals

<details><summary>1. What is agac, in two sentences?</summary>

agac runs workflows of LLM calls that you describe in files: YAML for the actions and their
order, text for the prompts, YAML for the schemas. The runtime does the plumbing the same way for
every workflow: it checks the whole workflow before the first call, keeps each record's answer and
outcome in a SQLite store, and repairs only what failed (notebooks 00, 01).
</details>

<details><summary>2. Why YAML and not Python? (D1)</summary>

**Problem:** a plain script mixes the job with the plumbing; notebook 01's script paid for 36
answers to keep 24 after one stop. **Cause:** saving, ids, checks and retry were written by hand,
badly. **Solution:** the job is data, so agac reads all of it before a call, refuses a wrong
workflow, and gives every workflow the same plumbing. **Limit:** logic that YAML cannot express
goes into Python tool actions; when most actions are tools, a code-first library fits better.
</details>

<details><summary>3. What does agac check before the first call, and what does it miss? (D2, D3)</summary>

It refuses unknown workflow and action keys, a missing `intent` or `context_scope`, a reference
to a field an action does not produce, and an upstream action that is not in `dependencies:`
(notebooks 02, 04). It misses unknown keys in `agent_actions.yml`, a prompt that prints a
`source` field the action does not observe (every record then fails at run time, notebook 04),
and of course the meaning of answers.
</details>

<details><summary>4. Why must an action have an intent if the model never sees it? (D2)</summary>

The `intent` is for people and the generated documentation: it states the action's one job. An
action that needs two sentences is usually two actions, and two actions give two outcomes per
record, which makes retry and reruns exact (notebook 02).
</details>

### Records and reliability

<details><summary>5. How does agac know which answer belongs to which input? (D4)</summary>

Each record gets a `source_guid` computed from its content (its fields), not from its
position. Notebook 01 put a new ticket at the top of the file and all 24 ids stayed the same;
notebook 03 showed the same ids for the same tickets as CSV. **Limit:** an edited record is a new
record, so it is answered again.
</details>

<details><summary>6. The provider stops in the middle of a run. What happens? (D4, D5)</summary>

Each answer was written to the store's checkpoint table when it arrived. A quota stop (HTTP 402)
stops the run with exit code 5; the next `agac run` sends only the records with no answer: 12 of
24 after a stop at ticket 13 (notebooks 01, 03). **Limit:** one run per workflow at a time (the
run lock, notebook 10).
</details>

<details><summary>7. One record fails. Does the run stop? (D5)</summary>

No. The record gets the disposition `failed`, the others go on, and records downstream of it are
`unprocessed` (Experiment 26.1). The run exits 3. A failure that hits every record, such as a
quota, still stops the run. **Limit:** exit code 3 is easy to ignore; use `failure_limit` to stop
a run when too many records fail (notebook 10).
</details>

<details><summary>8. Retry or repair: what is the difference, and why is retry off by default? (D11)</summary>

`retry:` resends a request after a transport error (a rate limit, a timeout). `expect:` repair
asks the model again with the list of broken rules as a hint. They fix different failures, and
every attempt costs money, so agac makes the author choose: retry exists only when the `retry:`
block does (notebook 10). In notebook 07, a blind retry made 28 calls and fixed 0 of 14 replies;
repair with a hint made 14 calls and fixed all 14.
</details>

<details><summary>9. You changed a prompt. What runs again? (D12)</summary>

Nothing, until you name it: agac warns that the action was "edited since it completed" and keeps
the answers. `--rerun <action> --dry-run` counts what a rerun would send; `--rerun` sends it.
Only a person knows whether an edit must apply to records already answered (notebook 11).
</details>

<details><summary>10. How do you test a workflow without paying? (D13)</summary>

`agac run --sandbox` answers every LLM action with the mock; a scenario adds faults, broken rules,
pinned values and stubbed tools; `agac sandbox check` compares the run with
`sandbox_expected.yml`, like a test suite in CI (notebook 12). **Limit:** the mock's answers are
fake, so the sandbox proves the wiring, not the quality.
</details>

### Quality

<details><summary>11. How does agac keep bad answers out? (D9, D10)</summary>

Three layers, in order: the answer must parse, then fit the schema, then pass the `expect:` rules
(notebook 07). Rules can repair with a hint. An `llm_judge` rule asks another call with its own
prompt, with votes and a budget (notebook 08). Golden records compare answers with labels a
person wrote. **Limit:** each layer is only as good as what it checks; a rule should run in
`warn` mode until it agrees with people.
</details>

<details><summary>12. Why not let the writer grade its own answer? (D10)</summary>

A grade is worth something only if the grader can disagree with the writer. A separate judge has
its own prompt and context and, ideally, another model; votes make it stable, a budget caps its
cost (notebook 08). **Limit:** a judge is still a model: it costs calls and can be wrong.
</details>

<details><summary>13. When should code decide instead of the model? (D8)</summary>

When the value follows from a written rule: the team from the category, the deadline from the
tier (notebook 06). Code is exact, free and testable offline. A tool that guesses meaning with
keywords is a bad model, not a rule.
</details>

### Composition and data

<details><summary>14. Guards or a router? (D6, D7)</summary>

A guard decides whether one action runs for a record (`filter` removes the record below,
`skip` passes it on). For "one record, one path, then together again", use a router and a join:
the rule is stated once. Parallel opposite guards plus a fan-in stored 0 records at the fan-in
and the run still exited 0 (notebook 05).
</details>

<details><summary>15. Why versions and a vote in code? (D15)</summary>

Versions give N independent answers with names a tool can read; a vote is counting, which code
does exactly and for free (notebook 14). **Limit:** N times the calls, and a mistake all voters
share wins with full agreement.
</details>

<details><summary>16. Why unroll loops into a static graph? (D16)</summary>

Every guarantee (the check before the run, record outcomes, resume, retry) is built on a fixed
graph of named actions; a loop unrolled at load time keeps them (notebook 15). **Limit:** at most
10 rounds, and records that never pass leave the loop with `passed: false`.
</details>

<details><summary>17. Why local keyword indexes and retrieval as its own step? (D17)</summary>

They keep agac's promises: offline, repeatable, every intermediate result stored and inspectable,
and a repair that reruns only what changed (notebook 17). **Limit:** keyword search finds words,
not meanings; a tool action can call a vector service with the same output shape.
</details>

<details><summary>18. Why does a sandbox run write no output tables? (D18)</summary>

The store is the place of record; a table is a view of it that `agac export` can write again
without paying for answers. A test run must never change a production table (notebook 18).
</details>

<details><summary>19. Why is human review a step in the graph? (D19)</summary>

A decision that the next action needs must come before it, and a decision kept in the record can
be read, guarded, counted and audited like any answer (notebook 19). **Limit:** the review server
is local and single-user, and the last decision for a record wins.
</details>

### Operations and improvement

<details><summary>20. How do you know a prompt change made things better? (D20, D21)</summary>

Label the runs, then `agac traces --diff --stats` pairs the records of two runs and tests each
metric, with corrected p-values (notebook 20; it needs at least 20 pairs). `agac tune` rewrites a
prompt from failed records and decides on held-back records; only `--accept` changes the prompt
(notebook 21). **Limit:** significant is not better, and a metric is only as good as its labels.
</details>

<details><summary>21. Batch or online? (D14)</summary>

Batch is cheaper and slower; online is fast. agac recovers a batch in phases: first the records
the provider dropped (sent again unchanged), then the judge batches, then the repairs with their
failure lists, so it never resends what was fine (notebook 13: 5 passes for one action). **Limit:** each phase is another provider wait.
</details>

<details><summary>22. Why an MCP server, skills and a stability policy? (D22)</summary>

Skills give an assistant knowledge, the MCP server gives it safe actions, and the stability
policy says which names it can rely on across releases (notebook 22). **Limit:** a skill is text
that nothing tests against the code; this course found several skill claims that are wrong
(notebook 27).
</details>

### Critique

<details><summary>23. What are agac's biggest weaknesses?</summary>

Say three, with numbers where you have them: (1) the sandbox proves wiring, not quality; (2)
several silent cases: unknown keys in `agent_actions.yml`, a guard that filters everything still
exits 0, an edit that re-runs nothing until named; (3) the docs and skills disagree with the code
in places (notebook 27 lists them). Then say what you do about each (section 3).
</details>

<details><summary>24. When would you not use agac?</summary>

When the job is an agent that must choose its next step at run time; when most of the logic is
code with a few model calls (a plain library is simpler); or when one call answers the whole
problem and there are no records to track (D1, D2, D16).
</details>

+++
## 5. A mock interview

Ask a friend to read the first question of a chain and then follow up with the next ones. Answer
each in four parts. The hints name the decisions.

| Chain | Question 1 | Follow-up | Follow-up | Hints |
|---|---|---|---|---|
| A | Why not just a Python script? | So you lose flexibility? | What happens at scale? | D1, D2, D8; notebook 01's numbers; D14, D20 |
| B | How do you trust LLM output? | Who checks the checker? | How do you measure a change? | D9, D10; golden records; D20, D21 |
| C | Something failed at 3 a.m. What do you do? | How do you avoid paying twice? | How do you stop it happening again? | D5, D11; checkpoint and `agac retry`; D12, D13 (a `sandbox check` in CI) |

+++
## Key points

1. Answer in four parts: the problem with a number, the cause, the mechanism named exactly, and
   the limit. The `measured` table holds every checked number of the course.
2. The 22 decisions form a chain from "the job is files in a fixed graph" (D1, D2) to checks,
   records, reliability, composition and improvement; each has a sign that would change it.
3. Admit a limit plainly, bound it, and say what you would do; six limits come back across the
   course.
4. The question bank covers the common questions; each answer names its notebook.

+++
## 🧠 Test yourself

1. Say the four parts of the answer to "why does agac keep a checkpoint?"
2. Which two decisions answer "a static graph is too rigid"?
3. Name three things agac checks before the first call, and one it misses.
4. What does `unprocessed` mean at `draft_reply` in Experiment 26.1?
5. Give the sign that would make you drop the vote in code (D15).
6. How do you admit "the sandbox does not test quality" without losing the argument?

<details><summary>Answers</summary>

1. Problem: a plain script lost 12 paid answers at a stop. Cause: answers in memory. Solution: a
   checkpoint row per answer when it arrives; the next run sends only the rest. Limit: it keeps
   wrong answers too; a retry cannot fix them.
2. D2 (one outcome per action in a fixed graph) and D16 (loops and branches unrolled at load).
3. Any three of: unknown workflow keys, a missing `intent` or `context_scope`, wrong references,
   missing dependencies. It misses unknown keys in `agent_actions.yml` (or an unobserved `source`
   field printed by a prompt).
4. The record failed at `summarize`, which `draft_reply` reads, so agac did not send it.
5. The voters agree on almost every record (the extra calls buy nothing), or the mistakes people
   find are shared by all voters.
6. Admit it, bound it to the mock, and name golden records, judges and evaluation on a real or
   stand-in model as the test of quality.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
