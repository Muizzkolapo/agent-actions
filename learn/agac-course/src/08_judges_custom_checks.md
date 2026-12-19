# 08 · Judges and your own checks

**Time:** about 45 minutes. **You need:** notebook 07.

**Questions this notebook answers:**

1. How does a second model judge an answer's meaning, and what do `votes`, `model`, `context` and a
   budget change?
2. Why must an action never grade its own answer?
3. How do you add your own rule type in Python?
4. How do you pay for a fix only on the records that failed?
5. How do golden records turn quality into a number you can gate on?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb08 as here
work = fresh_workspace("08_judges_custom_checks")
project = running_example.stage("data_flow", work / "triage")
```

+++
## 🔁 Review first

1. A guard reads a field that a record does not have. Does the guard pass the record?
2. Why must a FILE tool give a `source_index` for each output?
3. Under `repair: auto`, what does the repair prompt add to the original prompt?

<details><summary>Answer</summary>

1. No: a missing field means the condition is not met, so the guard's `on_false` applies (a
   `G002` event is logged).
2. agac must know which input each output belongs to: a number keeps that record's id and
   lineage, `None` makes a new record. A plain new dict is refused.
3. The failed answer, each failed rule with its detail and hint, and the rules that passed.
</details>

+++
## 1. A judge reads the meaning

> **📌 Ask F3 · `llm_judge`: `votes`, `model`, `context`, budget, judge batches.** You can add a
> rule that a second model decides, give it the text it needs (`context`), choose its model and
> its number of votes, cap its cost (`judge_budget`), say what the mock's seeded verdicts prove,
> and explain how judge calls travel in a batch run.
>
> **Why this section:** a reply can be short, polite and promise-free, and still say nothing about
> the customer's problem. No word count or phrase list can see that; it needs a reader.

Two stand-in models answer this notebook's real runs, through `StubModel` (notebook 01):
`here.writer` drafts the replies, and `here.judge` judges them. The writer names the ticket in
its reply, except to free-plan tickets, which get one polite sentence that says nothing.
**Assumption:** the stand-ins make each failure easy to count; a real writer fails less neatly.
The vendor `llamafile` speaks the OpenAI API at any `base_url`, so it reaches the server:

```python cell
models = here.Models()                        # model "judge-model" → here.judge; every other → here.writer
server = StubModel(models).start()
here.use_local_models(project, server)
here.set_expect(project, "draft_reply", """
    expect:
      repair: none
      expectations:
        - {id: reply_short, type: word_count_between, field: reply, params: {max: 90}}
        - {id: no_date_promise, type: no_forbidden_phrases, field: reply, params: {phrases: ["by tomorrow"]}}
""")
```

+++
This failure is the result we want: the rules of notebook 07 pass replies that say nothing.

```python cell
agac("run", "-w", "triage", cwd=project, expect=0, tail=2)
replies = here.by_ticket(store.records(project, "draft_reply", sandbox=False))
generic = [t for t, r in replies.items() if r["content"]["draft_reply"]["reply"] == here.GENERIC]
print("Records that failed a rule:", store.dispositions(project, sandbox=False)["draft_reply"]["failed_checks"])
print(len(generic), "replies say only:", repr(here.GENERIC))
print("T-02 asked about:", running_example.tickets()[1]["subject"])
```

+++
An **llm_judge** rule asks a second model, the **judge**, whether a value meets a rule written in
plain words. Its `params`:

* `rule`: the sentence the judge applies.
* `context`: upstream fields sent to the judge as grounding text (here the summary of the ticket).
* `model`: the judge's model, by default the action's own; the judge uses the action's vendor.
* **votes**: how many times the judge is asked; the majority decides, and a tie fails.

#### 🧪 Experiment 8.1 · A judge finds the replies that say nothing
- **What we test:** whether a judge that reads the summary fails the generic replies, and only them.
- **What we do:** an `llm_judge` rule with `model: judge-model`, one vote, observe mode.
- **What to look at:** the failed records, two verdicts, and the judge calls in `agac usage`.

```python cell
JUDGE = """
    expect:
      repair: none
      expectations:
        - id: reply_on_topic
          type: llm_judge
          field: reply
          params:
            rule: "The reply speaks to the customer's problem, as the summary states it."
            context: [summarize.summary]
            model: judge-model
            votes: {votes}
"""
here.set_expect(project, "draft_reply", JUDGE.format(votes=1))
agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, tail=2)
```

+++
```python cell
replies = here.by_ticket(store.records(project, "draft_reply", sandbox=False))
failed = sorted(t for t, r in replies.items() if not here.outcome(r, "reply_on_topic")["passed"])
check("the judge failed exactly the generic replies", failed, sorted(generic))
table([[t, here.outcome(replies[t], "reply_on_topic")["detail"]] for t in ["T-01", "T-02"]],
      headers=["ticket", "the judge's reason"], title="Two verdicts", read="The reason is the judge's own sentence.")
judge_calls = [k["calls"] for k in store.usage(project, sandbox=False)["actions"]["draft_reply"]["by_kind"] if k["kind"] == "judge"][0]
print("judge calls for 24 replies:", judge_calls)
```

+++
**What it means:** the judge failed the 9 generic replies and passed the 15 that name the
problem. It made fewer than 24 calls: agac caches a verdict by rule and value, and the 9 generic
replies are one value, so the judge read it once. (The cache key leaves out the context: two
records with the same value get the first record's verdict.)

**Consequence:** a judge catches what no deterministic rule can describe. It costs a model call
for each distinct value, and its verdict is one model's opinion.

⚠️ **Docs and code disagree.** `docs/guides/prompt-evaluation.md` advises putting the models behind
one OpenAI-compatible gateway declared in `endpoints:` and naming the grader with `model:`. In
v5.1.0 a judge cannot run through an `endpoints:` vendor: the judge call has no schema, and an
endpoint refuses such a call. This cell shows it, then moves back to `llamafile`:

```python cell
here.use_endpoint(project, server)
agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, show=False)
print(here.outcome(store.records(project, "draft_reply", sandbox=False)[0], "reply_on_topic")["detail"])
here.use_local_models(project, server)
```

+++
#### 🧪 Experiment 8.2 · Votes against a careless judge
- **What we test:** what `votes` does when the judge is sometimes wrong.
- **What we do:** `here.NoisyJudge` gives the wrong verdict on one vote in three for each value
  (which vote depends on the value). We run with `votes: 1`, then `votes: 3`.
- **What to look at:** how many verdicts disagree with the careful judge of Experiment 8.1.

> **🤔 Predict first:** with three votes, each value gets exactly one wrong vote. How many wrong
> verdicts are left?

```python cell
wrong = {}
for votes in (1, 3):
    models.judge = here.NoisyJudge()
    here.set_expect(project, "draft_reply", JUDGE.format(votes=votes))
    agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, show=False)
    replies = here.by_ticket(store.records(project, "draft_reply", sandbox=False))
    wrong[votes] = sorted(t for t, r in replies.items() if here.outcome(r, "reply_on_topic")["passed"] == (t in failed))
table([[v, len(w), ", ".join(w) or "—"] for v, w in wrong.items()], headers=["votes", "wrong verdicts", "tickets"],
      title="A judge that errs on one vote in three", read="With three votes, the majority outvotes the one careless vote of each value.")
print("T-01 with 3 votes:", here.outcome(replies["T-01"], "reply_on_topic")["detail"])
check("wrong verdicts with 1 vote and with 3 votes", [len(wrong[1]), len(wrong[3])], [5, 0])
models.judge = here.judge
```

+++
**What it means:** with one vote, every careless vote became a verdict. With three votes, each
value had one careless vote and two careful ones, so the majority was right on all 24. The detail
shows the count (`2/3 judge votes passed`). Votes cost calls: three votes are three calls per value.

A **judge budget** (`judge_budget:` in the `expect:` block) caps the number of values the judge
may read in one run. A value past the budget is not judged: its outcome is `skipped`, and an
`error` rule that could not be checked fails the record.

```python cell
here.set_expect(project, "draft_reply", JUDGE.format(votes=1).replace("repair: none", "repair: none\n      judge_budget: 5"))
agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, tail=1)
replies = here.by_ticket(store.records(project, "draft_reply", sandbox=False))
skipped = sorted(t for t, r in replies.items() if here.outcome(r, "reply_on_topic").get("skipped"))
print(len(skipped), "records not judged:", here.outcome(replies[skipped[0]], "reply_on_topic")["detail"])
check("the 9 generic replies were judged", set(generic) & set(skipped), set())
```

+++
**What it means:** the judge read 5 values; the generic value was one of them and covered all 9
generic replies through the cache. The rest were not judged and failed as `skipped`. Size a budget
in values: about records × judge rules × `max_iterations`, plus a margin
(`docs/reference/validation/expectations.md`, "Before a judge rule blocks").

+++
#### 🧪 Experiment 8.3 · The mock's judge, in a batch run
- **What we test:** what the mock's verdicts are worth, and how judge calls travel in batch mode.
- **What we do:** a sandbox run with a scenario where the judge passes half of its votes
  (`judge: {pass_rate: 0.5}`), and `run_mode: batch` on `draft_reply`.
- **What to look at:** the judge batch in the output, and how the mock's verdicts compare with
  the stand-in judge's.

```python cell
write_yaml(project, "sandbox.yml", "seed: 7\ndefaults:\n  judge: {pass_rate: 0.5}   # each judge vote passes with probability 0.5\n")
here.set_expect(project, "draft_reply", JUDGE.format(votes=3))
here.add_to_action(project, "draft_reply", "    run_mode: batch")
batch = agac("run", "-w", "triage", "--sandbox", "--wait", cwd=project, expect=0, show=False)
print(*batch.lines("judge batch"), *batch.lines("Batch mock_batch"), sep="\n")
mock = here.by_ticket(store.records(project, "draft_reply"))
agree = sum(here.outcome(mock[t], "reply_on_topic")["passed"] == (t not in failed) for t in mock)
print("The mock's verdicts agree with the stand-in judge on", agree, "of 24 records")
here.remove_line(project, "    run_mode: batch")
```

+++
**What it means:** in a batch run, agac collects the main batch, then sends every judge call of
that file as a **judge batch** of its own (`judge batch 1` above), and waits for it before it
attaches the verdicts. The mock answered each vote with a seeded coin, so its verdicts do not
read the reply: they agree with a reader only by chance. A sandbox run proves that the judge rule
is wired, sized and recorded; it proves nothing about the rule.

<details><summary>❓ Check: you set <code>votes: 4</code>. Two votes pass, two fail. What is the verdict? (click)</summary>

Failed. A tie fails closed: the majority must pass (`docs/reference/validation/expectations.md`,
"`llm_judge`"). This is why an odd number of votes is the usual choice.
</details>

**Not tested here:** the tie rule; the check above comes from the docs page and the code
(`tally_votes` in `agent_actions/expectations/judge.py`).

+++
## 2. Never an action that grades itself

The writer could also say whether its reply follows the policy: one more field in its schema, no
extra call. We add `follows_policy: boolean` to the schema of `draft_reply`; the writer fills it.

#### 🧪 Experiment 8.4 · A self-grade and a judge on the same replies
- **What we test:** whether an answer's own grade can replace an independent judge.
- **What we do:** the writer adds `follows_policy`; the judge of Experiment 8.1 runs as before.
- **What to look at:** how many replies each grader passes.

> **🤔 Predict first:** how many of its own replies does the writer pass?

```python cell
write_yaml(project, "schema/triage/reply.yml", """
name: reply
fields:
  - {id: reply, type: string, required: true}
  - {id: follows_policy, type: boolean, required: true}
""")
agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, show=False)
replies = here.by_ticket(store.records(project, "draft_reply", sandbox=False))
self_pass = sum(r["content"]["draft_reply"]["follows_policy"] for r in replies.values())
judge_pass = sum(here.outcome(r, "reply_on_topic")["passed"] for r in replies.values())
table([["the writer, about itself", self_pass], ["the judge (another model)", judge_pass]],
      headers=["grader", "replies passed, of 24"], title="Two graders, the same 24 replies",
      read="The writer passed every reply it wrote, including the 9 that say nothing.")
```

+++
**What it means:** the writer graded its own replies with the same blind spot that wrote them:
it passed all 24. The judge, a second call with its own prompt, its own model and the summary as
context, failed the 9 generic ones. **Assumption:** the stand-in writer always grades itself
`true`; a real model can rate its own answers higher than another judge does
(`docs/guides/prompt-evaluation.md`).

<details><summary>❓ Check: the judge rule names no <code>model:</code>, so it uses the writer's model. Is the verdict still independent? (click)</summary>

Partly. It is a separate call with its own prompt and the summary as context, so it can disagree,
unlike a field in the writer's own answer. But it shares the writer model's blind spots and may
rate that model's answers higher. Name another model with `model:` when you can.
</details>

#### 🧭 Decision D10 · Why judges with votes and budgets, and never an action that grades itself?

| Option | What we gain | What it costs |
|---|---|---|
| The action grades itself (a field in its own answer) | No extra call | The grade shares the answer's blind spot: 24 of 24 passed, 9 wrongly (8.4) |
| Deterministic rules only | Free, exact, repeatable | Cannot see meaning: the 07 rules passed the 9 generic replies |
| A person reviews every answer | The best judgment | Slow and costly per record (human review, notebook 19) |
| **A separate `llm_judge` rule with its own `model`, `context`, `votes` and `judge_budget` (agac)** | Reads meaning (8.1); votes outvote a careless call (8.2); the budget caps the cost; the verdict is a stored, reportable outcome | One call per distinct value and vote; one model's opinion; the cache ignores context; the mock cannot test the rule (8.3) |

**Choice:** a separate judge, because a grade is worth something only if the grader can disagree
with the writer: a second call, with its own prompt, the grounding context, and ideally another
model. Votes make a noisy judge stable; a budget keeps its cost known before the run.

**In production:** calibrate the judge on answers a person labelled (notebook 07, Experiment 7.5),
then let it block. **The sign that would make us change:** the judge disagrees with people on the
labelled answers, or its votes split often (`2/3`, `3/5`). Then sharpen the rule text, give the
judge better context, or use a stronger judge model; if it still disagrees, send those records to
a person.

> **🎤 Say it in the interview**
> - **The problem:** short, polite replies passed every rule and said nothing; the writer's own
>   grade passed all of them too.
> - **Why it happened:** rules check form, not meaning, and a model grading itself shares the
>   blind spot of the answer it wrote.
> - **How agac solves it:** an `llm_judge` rule is a separate call with its own rule, `context` and
>   `model`; `votes` takes a majority, ties fail; `judge_budget` caps the values judged; verdicts
>   are cached by value and stored like any rule's outcome; in batch mode the judge calls go out
>   as their own batch.
> - **The limits I must admit:** a judge is still a model: it costs calls and can be wrong; the
>   cache ignores context; the mock's verdicts are coin flips, so only real or stand-in answers
>   test a judge rule.

+++
## 3. Your own rule type

> **📌 Ask F5 · `@expectation_check`: your own rule type.** You can write a Python function that
> becomes a rule type, declare its parameters, and use it in `expect:` like a built-in type.
>
> **Why this section:** the policy asks for plain words. "No sentence over 20 words" is a rule
> about one value, but no built-in type measures sentences.

The decorator **@expectation_check** registers a function as a rule type. The function gets the
value and the rule's `params`, and returns `(passed, detail)`. `params=` names the parameters it
takes, `required=` those it needs. agac finds the file in `tools/`, as it finds tools:

```python cell
show_file(here.write_text(project, "tools/triage/checks.py", here.CHECK_FILE), root=project)
here.set_expect(project, "draft_reply", JUDGE.format(votes=3) +
                "        - {id: plain_sentences, type: max_sentence_words, field: reply, params: {max: 20}, severity: warn}\n")
agac("expect", "list", "-w", "triage", "-A", "draft_reply", cwd=project, expect=0, tail=7)
```

+++
#### 🧪 Experiment 8.5 · A rule type of your own
- **What we test:** whether agac checks your type's parameters before the run, and runs it like a
  built-in type.
- **What we do:** a misspelled parameter first (this failure is the result we want), then a run.
- **What to look at:** the preflight message, then the failed outcomes and their detail.

```python cell
here.edit_workflow(project, "params: {max: 20}", "params: {maximum: 20}")
print(*agac("inspect", "-w", "triage", cwd=project, expect=1, show=False).lines("max_sentence_words"), sep="\n")
here.edit_workflow(project, "params: {maximum: 20}", "params: {max: 20}")
agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, show=False)
replies = here.by_ticket(store.records(project, "draft_reply", sandbox=False))
long_ones = sorted(t for t, r in replies.items() if not here.outcome(r, "plain_sentences")["passed"])
print(len(long_ones), "replies failed plain_sentences:", ", ".join(long_ones))
print("T-06:", here.outcome(replies["T-06"], "plain_sentences")["detail"])
```

+++
**What it means:** preflight knew the new type's parameters from the decorator: it refused
`maximum` and reported that `max` is required, before any call. At run time the check measured
each reply; the 6 replies to enterprise tickets, one long sentence each, failed as `warn`.

**Consequence:** use the tiers in order: a built-in type, then an `expression`, then `llm_judge`,
then your own check, which is code you own and test. A check that raises does not crash the
record: its outcome fails with `check raised ...` (`docs/reference/validation/expectations.md`).

<details><summary>❓ Check: should "no sentence over 20 words" be an <code>expression</code>, an <code>llm_judge</code> or your own check? (click)</summary>

Your own check. An `expression` has no functions, so it cannot split a text into sentences. A judge
would cost a call per value and could miscount. The rule is exact and cheap in Python, and it is
code you then test.
</details>

**Not tested here:** a check that raises; the line above comes from the docs page.

+++
## 4. Fix only the records that failed

> **📌 Ask D6 · Fix only the failed records: repair, a guarded fix action, or a loop.** You can
> choose among three ways to pay for a fix only on the records whose check failed, and build the
> guarded fix action.
>
> **Why this section:** the judge failed 9 replies. A second draft of all 24 would pay for 15
> replies that were fine.

| Form | Use it when |
|---|---|
| An `expect:` repair (notebook 07) | The rules belong to the action itself, and no other action must run again |
| A **fix action** with a guard on the verdict | One more try is enough, and the fix needs its own prompt |
| A `- loop:` (notebook 15) | A record may need several rounds, or several actions must run again |

The fix action `fix_reply` runs only where `draft_reply`'s verdict failed (a guard with
`on_false: skip`), and its prompt lists the failed outcomes from `draft_reply.expect`:

```python cell
here.add_fix_prompt(project)                     # the prompt Fix_Reply, shown below
here.add_action(project, """
  - name: fix_reply
    intent: "Write again only the replies whose checks failed"
    dependencies: [draft_reply, classify, summarize]
    prompt: $triage.Fix_Reply
    schema: {reply: string}
    guard: {condition: "draft_reply.expect.overall_pass == false", on_false: skip}
    context_scope:
      observe: [draft_reply.reply, draft_reply.expect, classify.category, classify.urgency, summarize.summary, source.tier]
""")
print(here.FIX_PROMPT.strip())
```

+++
#### 🧪 Experiment 8.6 · A fix that runs only where the judge said no
- **What we test:** how many records the fix action answers, and what it costs.
- **What we do:** a real run; only the new action `fix_reply` runs.
- **What to look at:** the guard line, the dispositions and the calls of `fix_reply`, and T-02.

```python cell
agac("run", "-w", "triage", cwd=project, expect=0, tail=3)
fix = store.dispositions(project, sandbox=False)["fix_reply"]
fix_calls = store.usage(project, sandbox=False)["actions"]["fix_reply"]["calls"]
fixed = here.by_ticket(store.records(project, "fix_reply", sandbox=False))
table([["T-02 before (draft_reply)", replies["T-02"]["content"]["draft_reply"]["reply"]],
       ["T-02 after (fix_reply)", fixed["T-02"]["content"]["fix_reply"]["reply"]]],
      headers=["", "reply"], title="Before and after the fix, the same ticket",
      read="The fix names the problem; the judge's reason was in its prompt.")
print("fix_reply:", fix["success"], "answered,", fix["guard_skipped"], "skipped by its guard,", fix_calls, "model calls")
```

+++
```python cell hidden
here.fix_diagram();
```

+++
How to read the diagram: **blue** boxes are LLM actions, the **pink** box is the judge rule on
`draft_reply`, the **yellow** box is the guard of `fix_reply`, and the **grey** box is a record
that passes on unchanged. The guard reads the verdict: a failed verdict goes to the fix, a passed
one skips it.

**What it means:** the guard sent the 9 failed records to `fix_reply` and skipped the other 15, so
the fix cost 9 calls, not 24. The fix prompt read the judge's reason from `draft_reply.expect`.
A later action reads `fix_reply.reply` where the fix ran and `draft_reply.reply` elsewhere; it
observes the fix as optional (`fix_reply.reply?`, notebook 05), because a skipped record has no
`fix_reply` value. **Not tested here:** that later action, and the loop form (notebook 15 runs one).

<details><summary>❓ Check: why <code>on_false: skip</code> and not <code>filter</code> on the fix's guard? (click)</summary>

`filter` would remove the 15 good records from every later action. `skip` only skips the fix for
them: they go on with their `draft_reply` answer.
</details>

+++
## 5. Golden records

A **golden record** is an input with the answer a person wrote for it. The course has one for
each ticket (`running_example.gold()`). A record tool (notebook 06) compares `classify` with it,
and two `expression` rules on that tool turn the comparison into verdicts that `agac expect report`
counts:

```python cell
here.copy_gold(project)                                    # seed_data/tickets_gold.json
show_file(here.write_text(project, "tools/triage/golden.py", here.GOLDEN_TOOL), root=project)
here.add_action(project, """
  - name: golden_check
    kind: tool
    impl: golden_check
    intent: "Compare each category and urgency with the label a person wrote"
    dependencies: [classify]
    schema: {category_ok: boolean, urgency_ok: boolean}
    context_scope:
      seed: {gold: $file:tickets_gold.json}
      observe: [classify.category, classify.urgency, source.id, seed.gold]
    expect: {repair: none, expectations: [{id: category_matches_gold, type: expression, params: {condition: "category_ok == true"}}]}
""")
```

+++
#### 🧪 Experiment 8.7 · Golden accuracy as a gate
- **What we test:** whether golden records tell a good classifier from a bad one, as a number CI can check.
- **What we do:** a real run (the stand-in writer) and a sandbox run (the mock); each time
  `agac expect report --fail-under 90` on `golden_check`.
- **What to look at:** the pass rate and the exit code of the gate.

> **🤔 Predict first:** the mock picks among four categories. What pass rate do you expect?

```python cell
rows = []
for mode, flag in [("real run (stand-in writer)", []), ("sandbox run (mock)", ["--sandbox"])]:
    agac("run", "-w", "triage", *flag, cwd=project, expect=0, show=False)
    gate = agac("expect", "report", "-w", "triage", *flag, "-A", "golden_check", "--fail-under", "90", cwd=project, show=False)
    rows.append([mode, gate.find(r"golden_check +(\d+/24 records passed · \d+%)")[0], gate.code])
table(rows, headers=["run", "golden_check", "exit code of the gate"], title="The same gate on two classifiers",
      read="The gate fails (exit 1) under 90%: the mock's categories match the person's labels on 6 of 24.")
check("the gate on the mock", rows[1][2], 1)
server.stop()
```

+++
**What it means:** the stand-in writer copies the people's labels, so it passes 24 of 24; the
mock matches 6 of 24 (25%), as in notebook 02, and the gate exits 1. Golden records are the
ground truth that a judge cannot give: use them to measure a prompt or a model, and to calibrate
a judge before it may block. The gold labels stay out of every prompt: only the tool reads them.

**Consequence:** a golden check turns "is the workflow good?" into a pass rate with a threshold,
the same number in every run, and a CI job can fail on it.

<details><summary>❓ Check: why does only the tool read the gold labels, and no prompt? (click)</summary>

If a prompt saw the label, the model would copy it, and the measure would say nothing about the
model. The labels are the answer key: the tool compares, the model never sees them.
</details>

> **🎤 Say it in the interview**
> - **The problem:** re-drafting all 24 replies to fix 9 wastes 15 calls, and "are the answers
>   good?" had no number.
> - **Why it happened:** a fix was not tied to the verdict, and nothing compared answers with what
>   a person would say.
> - **How agac solves it:** a fix action guarded on `draft_reply.expect.overall_pass == false` runs
>   only where the verdict failed and reads the failed outcomes in its prompt; golden records, a
>   record tool and an `expression` rule give a pass rate that `agac expect report --fail-under`
>   gates.
> - **The limits I must admit:** a fix action gives one more try (a loop gives more); golden
>   records cost a person's time and cover only the inputs someone labelled.

+++
## Key points

1. An `llm_judge` rule is a second model call that applies a plain-words `rule` to a value, with
   grounding `context`, its own `model`, a majority of `votes` (a tie fails) and a `judge_budget`.
   Verdicts are cached by value; in batch mode they go out as a judge batch. The mock's verdicts
   are seeded coin flips: they test the wiring only.
2. An answer's own grade shares its blind spot (24 of 24 self-passes, 9 wrongly); a separate
   judge, ideally another model, can disagree with the writer.
3. `@expectation_check("name", params=..., required=...)` makes a function a rule type; preflight
   checks its parameters, and it runs like a built-in type.
4. Pay for a fix only on failed records: an `expect:` repair, a fix action guarded on
   `<action>.expect.overall_pass == false` (9 calls, not 24), or a loop.
5. Golden records (answers a person wrote) measure accuracy; a tool and an `expression` rule make
   it a pass rate, and `agac expect report --fail-under` makes it a gate.

+++
## 🧠 Test yourself

1. Why could no rule of notebook 07 catch "Thank you for reaching out! We will look into it soon."?
2. What does `context: [summarize.summary]` give the judge, and why can it not name `source.body`?
3. A judge is wrong one time in three. What do `votes: 3` buy, and what do they cost?
4. `judge_budget: 5` and 16 distinct replies: what happens to the other values?
5. The sandbox judge passes 13 of 24 replies. What does that tell you about the rule?
6. Why is a `follows_policy` field in the writer's own answer a poor check?
7. Your custom check's rule says `params: {maximum: 20}` but the decorator says `params=("max",)`. When do you find out?
8. Why does a fix action use `on_false: skip` and observe `draft_reply.expect` whole?

<details><summary>Answers</summary>

1. It is short, has no forbidden phrase and fits the schema: it breaks no rule of form. Only a
   reader of its meaning sees that it says nothing.
2. The summary of the ticket, as grounding text. A `context` reference names an upstream action's
   output field; `source` is not an action, so preflight refuses it (an upstream tool can copy the
   field to its output).
3. A majority: each value's one careless vote is outvoted (0 wrong verdicts here, against 5 with
   one vote). Three calls per value instead of one.
4. They are not judged: their outcome is `skipped` with "judge budget exhausted", and as `error`
   rules they fail the records.
5. Nothing: the mock's verdicts are seeded coin flips (`pass_rate`), not a reading of the reply.
   It tests the wiring and the batch flow.
6. The writer grades with the same blind spot that wrote the reply (it passed all 24); a grader
   must be able to disagree.
7. At preflight (`agac inspect` or the start of `agac run`), before any call: "takes no parameter
   'maximum'" and "requires parameter 'max'".
8. `skip` lets the records that passed go on unchanged; `filter` would drop them. A prompt cannot
   read a nested path that `observe` names, so it observes the whole verdict and loops over its
   outcomes.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
