# 24 · Capstone A: the starter project

**Time:** about 45 minutes. **You need:** notebooks 02–22. You can take it after notebook 13:
the table in section 1 names the later notebook for each feature you have not met yet.

**Questions this notebook answers:**

1. What does each action of `support_desk` do, and which notebook teaches its feature?
2. What do the 58 expectations of `agac sandbox check` prove, and how long do they take?
3. How does the check show what a broken change breaks, and what can it not see?
4. How does the design of the starter project compare with the ticket project of this course?

**🔁 Review first** (notebooks 21–23):

1. `agac tune` wrote a proposal with the verdict `better`. What has changed in
   `prompt_store/` so far?
2. An assistant must test workflows and never spend money. Which integration of notebook 22
   gives that limit, and why does the limit not depend on the prompt?
3. Why did the chaos preset fail version v1 of `release_notes` in notebook 23?

<details><summary>Answers</summary>

1. Nothing. `agac tune` writes a proposal; it changes the prompt block only when you run it again
   with `--accept`.
2. The MCP server `agac mcp`, started without `--allow-real-runs`: the server itself refuses a
   real run, whatever the assistant asks.
3. v1 had no `retry:` block, so the first rate limit failed the record `pr-102`. Every fault of
   chaos heals on the second attempt, and only `retry:` makes one.
</details>

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb24 as here
work = fresh_workspace("24_capstone_support_desk")
```

+++
## 1. The starter project, action by action

> **📌 Ask H4 · The sandbox starter project.** You can create the starter project with
> `agac init X --template sandbox`, say what each action of its workflow `support_desk` does and
> which feature it shows, run its 58 checks offline, and say what they prove.
>
> **Why this section:** the starter is the largest complete design that ships with agac, in the
> same domain as our ticket project, with its own tests. Reading it is a review of the whole
> course.

The **starter project** is the complete project that `agac init NAME --template sandbox` writes:
one workflow, `support_desk`, with its data, its tools, a help centre to search, a scenario and
its expected outcomes.

```python cell
agac("init", "desk", "--template", "sandbox", cwd=work, expect=0)
desk = work / "desk"
tree(desk, depth=1)
```

+++
The workflow answers support tickets from a help centre and says which tickets a person must
answer. Its own header says the pattern: "the model reads and writes, tools decide". Each row
below is one entry of the workflow file (and of the loop's branch file), with the notebook that
teaches its feature:

```python cell
table(here.action_table(desk), headers=["entry", "kind", "intent (from the file)", "feature", "notebook"],
      title="The entries of support_desk", read="Read the kind first: LLM boxes write, tools check and decide.")
count = here.kinds(desk)
print(dict(count))
check("LLM, tool and HITL entries", (count["llm"], count["tool"], count["hitl"]), (5, 10, 1))
```

+++
```python cell hidden
here.facts_diagram();
```

+++
```python cell hidden
here.decide_diagram();
```

+++
How to read the two diagrams:

* **Blue** boxes call a model: they write facts, ratings, a card of copied sentences, a reply,
  tags. **Green** boxes are tools: they check what the box before them wrote (against the ticket
  or the help article), combine the two ratings, and decide.
* **Yellow** is the router `by_desk` with its three desks and the join `assigned`. **Pink** is
  `golden_check`: a tool that compares each result with a record set by hand. **Orange** is the
  person (`kind: hitl`), the last step.
* An arrow means "reads". The label "guard: not spam" says that a guard filters the 2 spam
  tickets before `ticket_facts`.

`agac inspect` counts the actions of the graph; a run counts more, because the loop
`reply_round` becomes one copy of its two actions per round (`reply_round_iter1__draft_reply`,
and so on). The next cell shows both numbers.

#### 🧪 Experiment 24.1 · The 58 checks
- **What we test:** what `agac sandbox check` proves for the starter, and how long it takes.
- **What we do:** we run the check once, and read its scenario line and its verdict.
- **What to look at:** the counts of the scenario line, the PASS line, and the seconds.

```python cell
agac("inspect", "-w", "support_desk", cwd=desk, expect=0, head=1)
clean, seconds = here.timed_check(desk, expect=0, rows="none")
print("The run's own count:", clean.find(r"support_desk — \d+ actions")[0])
ok, total = here.held(clean)
check("expectations that hold", (ok, total), (58, 58))
print(f"The check took {seconds:.1f} s on this machine.")
```

+++
The 58 rows come from `sandbox_expected.yml`. Each row is one value: the exit code, a count of the
scenario line, or the status or a count of one action:

```python cell
show_file(desk / "sandbox_expected.yml", root=desk)
```

+++
The scenario `sandbox.yml` explains the two counts of the scenario line:

```python cell
show_file(desk / "sandbox.yml", root=desk, lines=(1, 31))
```

+++
* `score: errors: {rate: 1.0, ...}`: the first call of each rater gets a rate limit. 12 tickets
  pass the guard, and there are 2 raters, so 24 errors. `retry:` (2 attempts, in `defaults:`)
  heals each one, because the fault stops at attempt 2.
* `reply_round_iter1__draft_reply: break_rules`: the first reply of each of the 12 tickets breaks
  its `not_null` rule, and `repair: auto` heals it: 12 rules broken.
* The `records:` entries pin each ticket's category, quote and answer card to the value that a
  good model writes (the file shows the first one), so the tools' checks pass on the mock's
  answers. `T-00888` gets a reply with a time ("3 days") that no article gives, so `decide` must
  send it to a person.

**What it means:** the 58 checks prove that every action ran, that each guard, router, loop,
retry and repair moved the number of records it should, and that the run exited 0. They took
the seconds printed above, and no model call.

**Consequence:** the 58 values are a regression test for the wiring of all 24 actions: a test
that must still pass after each change. Section 2 tests how far that goes.

⚠️ **Docs and code disagree.** The starter's own `sandbox.yml` says "the mock writes random
text". The mock's answers are the same for the same action, prompt text and attempt; that is why
the file can state 58 exact values. Notebook 27 lists it.

+++
`decide` is the tool that matters most to the support team. Its statuses after the clean run are
our baseline for section 2:

```python cell
agac("records", "-w", "support_desk", "-A", "decide", "--sandbox", "--field", "content.decide.status",
     cwd=desk, expect=0, head=6)
```

+++
`agac records --field` prints one value per record. We read the whole records once more, with the
ticket and the reasons:

```python cell
rows = [[r["content"]["decide"][k] for k in ("ticket_id", "status", "team")] + [r["content"]["decide"]["reasons"]]
        for r in store.records(desk, "decide", workflow="support_desk")]
table(rows, headers=["ticket", "status", "team", "reasons"], title="What decide said, clean run",
      read="ready_to_send needs every check to pass; each needs_person row says why.")
baseline = here.statuses(desk)
check("ready_to_send and needs_person", (baseline["ready_to_send"], baseline["needs_person"]), (9, 3))
```

+++
> **🎤 Say it in the interview**
> - **The problem:** a model that writes a reply can invent a time, a price or a step, and a
>   model that grades itself passes itself.
> - **Why it happened:** one model call did the reading, the writing and the deciding.
> - **How agac solves it:** `support_desk` splits the job. LLM actions write facts and copy
>   sentences; tools check each one against its source; a tool, not a model, sets the status;
>   a person approves last. The sandbox check pins 58 values of the whole graph in seconds.
> - **The limits I must admit:** the pins make the mock's answers good on purpose, so the check
>   proves the wiring and the tools, not the model. A real model can still pick a wrong category
>   (the README reports 10 of 12 golden records matched on a small local model; not tested here).

<details><summary>❓ Check: in a sandbox run of support_desk, which of these run for real? (a) the model calls, (b) the knowledge search <code>answer_card__help</code>, (c) the tools, (d) the review page of <code>approve_reply</code> (click)</summary>

**b** and **c**. The search reads the real index of `knowledge/help_center/`, and each tool runs
its own Python code, unless the scenario stubs it. **a** is answered by the mock, and **d** opens no
page: a sandbox run approves each record of a human review action. Source: `docs/guides/sandbox.md`,
"What Changes in a Sandbox Run"; the rows `answer_card__help success: 12` and
`approve_reply success: 12` of Experiment 24.1 agree.
</details>

+++
## 2. Break it, read the check, fix it

> **📌 Ask 6d · Failures in detail.** For each failure you can show what failed, how many values,
> one real example with the correct value, the wrong value and the cause, then the repair and a
> before and after on the same command.
>
> **Why this section:** a test suite is worth what it catches. We break the starter in four
> realistic ways, one at a time, and read what `agac sandbox check` says. Each break is the
> result we want; each fix must bring back 58 of 58.

Each break works on a fresh copy of the clean project. `here.edit` changes one text in one file
and prints the change. The check prints only the rows that do not hold.

### Break A: a wrong reference

```python cell
a = here.copy_clean(desk, work / "break_a")
here.edit(a, here.WORKFLOW, "observe: [decide.reply, decide.category]", "observe: [decide.reply, decide.categry]")
broken_a, sec_a = here.timed_check(a, expect=1)
print(broken_a.find(r"Field 'categry' not found in action 'decide' output schema")[0])
print(broken_a.find(r"Hint: Did you mean: category\?")[0])
```

+++
**What it means:** the check before the run read the reference `decide.categry` of `tag_reply`,
looked it up in the schema of `decide`, refused the workflow and suggested `category`. No record
was answered: the check says `run: wrote no result`, and its exit code is 1. The fix is the
right name:

```python cell
here.edit(a, here.WORKFLOW, "decide.categry", "decide.category")
fixed_a, _ = here.timed_check(a, expect=0, rows="none")
```

+++
### Break B: a dropped dependency

`decide` reads `merge_scores.*`. We delete `merge_scores` from its `dependencies`:

```python cell
b = here.copy_clean(desk, work / "break_b")
deps = "dependencies: [assigned, reply_round, merge_scores, check_facts, check_card]"
here.edit(b, here.WORKFLOW, deps, deps.replace(" merge_scores,", ""))
broken_b, sec_b = here.timed_check(b, expect=1)
print(broken_b.find(r"decide: names 'merge_scores' in its context_scope or prompt, but 'merge_scores' is not upstream of it through its dependencies")[0])
```

+++
**What it means:** an action reads only the actions upstream of it through `dependencies`
(notebook 04). `merge_scores` is upstream of nothing else that `decide` depends on, so the check
refuses the workflow, again before any call.

**🧩 Your turn:** delete `check_facts` from the same list instead. Is the workflow refused?
Set your answer, then run the cell.

```python cell
my_answer = None          # "refused" or "accepted"
check_answer("Break B with check_facts", my_answer, "accepted",
             "check_facts is still upstream of decide through assigned: each desk depends on check_facts.");
```

<details><summary>Answer</summary>

**accepted.** `decide` depends on `assigned`, the join of the three desks, and each desk depends
on `check_facts`. So `check_facts` is still upstream of `decide`, and the check accepts it. The
next cell shows it: 58 of 58 still hold.
</details>

```python cell
b2 = here.copy_clean(desk, work / "break_b2")
here.edit(b2, here.WORKFLOW, deps, deps.replace(" check_facts,", ""))
accepted_b2, _ = here.timed_check(b2, expect=0, rows="none")
```

+++
### Break C: a guard that filters everything

#### 🧪 Experiment 24.2 · A guard on a string
- **What we test:** what the run and the check say when a guard lets no record through.
- **What we do:** `read_ticket.is_spam` is a boolean. We write the guard of `ticket_facts` with
  quotes around `false`, as many YAML files do, then put the quotes back.
- **What to look at:** the run's exit code (the row `exit code`), the check's exit code, and the
  rows that hold.

> **🤔 Predict first:** which exit code does the run give, when no ticket passes the guard?

```python cell
c = here.copy_clean(desk, work / "break_c")
here.edit(c, here.WORKFLOW, "condition: 'read_ticket.is_spam == false'", "condition: 'read_ticket.is_spam == \"false\"'")
broken_c, sec_c = here.timed_check(c, expect=1)
```

+++
```python cell
print(broken_c.find(r"type mismatch in 'read_ticket\.is_spam == \"false\"' — 'read_ticket\.is_spam' is declared 'boolean'")[0])
print(broken_c.find(r"All 14 records filtered by guard \([^)]*\)\. None of them reaches downstream actions\.")[0])
print(broken_c.find(r"\d+ completed, \d+ skipped")[0], "|", broken_c.find(r"Successfully completed agent run")[0])
print(broken_c.find(r"✓ exit code\s+0")[0])
check("expectations that hold after break C", here.held(broken_c), (4, 58))
```

+++
```python cell
here.edit(c, here.WORKFLOW, "read_ticket.is_spam == \"false\"", "read_ticket.is_spam == false")
fixed_c, _ = here.timed_check(c, expect=0, rows="none")
table(here.before_after([("clean (24.1)", clean), ("break C", broken_c), ("after the fix", fixed_c)],
                        ["ticket_facts success", "decide success"]),
      headers=["run", "run exit code", "check exit code", "rows that hold", "ticket_facts success", "decide success"],
      title="The same check before and after the quotes", read="The run's exit code is 0 in all three rows; only the counts move.")
```

+++
**What it means:** the check before the run gave only a warning ("the comparison outcome is
decided by the types, not the data"). The guard compared the boolean `False` with the string
`"false"`, so it filtered all 14 tickets, and 23 actions were skipped. The run itself said
"Successfully completed" and **exited 0**. Only the counts caught it: 54 of 58 rows fail (the 4
that hold are the exit code, the two rows of `read_ticket`, and `tag_reply failed: 0`). One
ticket, `T-00121`: its correct path is `ticket_facts` and then `ready_to_send`; it got nothing;
the cause is the quotes.

**Consequence:** exit code 0 does not mean that any record reached the end. Pin the counts of the
last actions, not only the exit code.

<details><summary>❓ Check: a file with the single line <code>exit_code: 0</code>. Does it catch break C? (click)</summary>

No. The run of break C exits 0, so that one row holds. Any count after the guard catches it, for
example `ticket_facts: {success: 12}` (got 0) or `decide: {success: 12}` (got 0). This is why the
starter's file pins a count for every action.
</details>

+++
### Break D: a scenario fault with no retry

#### 🧪 Experiment 24.3 · A fault with no retry
- **What we test:** what happens to a fault of the scenario when nothing makes a second attempt.
- **What we do:** the scenario gives every first call of `score` a rate limit (`rate: 1.0`). We
  delete the `retry:` block of `defaults:`, as if it had never been written, then put it back.
- **What to look at:** the scenario line, the run's exit code, and the actions after `score`.

```python cell
d = here.copy_clean(desk, work / "break_d")
retry_block = "  # A rate limit or a timeout is sent again once.\n  retry:\n    enabled: true\n    max_attempts: 2\n"
here.edit(d, here.WORKFLOW, retry_block, "")
broken_d, sec_d = here.timed_check(d, expect=1)
```

+++
```python cell
seed_line = "      desk_policy: $file:desk_policy.json     # seed_data/desk_policy.json\n"
here.edit(d, here.WORKFLOW, seed_line, seed_line + retry_block)
fixed_d, _ = here.timed_check(d, expect=0, rows="none")
table(here.before_after([("clean (24.1)", clean), ("break D", broken_d), ("after the fix", fixed_d)],
                        ["score_1 success", "decide success"]),
      headers=["run", "run exit code", "check exit code", "rows that hold", "score_1 success", "decide success"],
      title="The same check before and after the retry block", read="Without retry:, score_1 keeps no answer and decide never runs.")
```

+++
**What it means:** with no `retry:`, each rate limit failed its record at the first attempt. Every
one of the 12 records of `score_1` and of `score_2` failed, so each action failed as a whole, and
the run exited 1, not 3. `merge_scores`, `decide`, `tag_reply`, `golden_check` and
`approve_reply` were skipped. One ticket, `T-00121`: its correct value at `score_1` is an urgency;
it got none; the cause is the rate limit with no second attempt. The scenario line still counts
24 errors: the faults were the same, only the recovery was missing. The fix put the block back
in `defaults:`.

+++
#### 🧪 Experiment 24.4 · What the 58 checks cannot see
- **What we test:** a bug that changes values but no count.
- **What we do:** in the tool `check_facts`, we read the key `quotes` instead of `quote`, a typo
  that Python does not catch (`dict.get` returns `None`).
- **What to look at:** the verdict of the check, then the statuses of `decide`.

> **🤔 Predict first:** every quote is now empty. How many of the 58 rows fail?

This result is a problem: the check passes while the workflow is broken.

```python cell
e = here.copy_clean(desk, work / "break_e")
here.edit(e, here.TOOLS, '.get("ticket_facts") or {}).get("quote")', '.get("ticket_facts") or {}).get("quotes")')
passed_e, sec_e = here.timed_check(e, expect=0, rows="none")
after_e = here.statuses(e)
table([["clean run", baseline["ready_to_send"], baseline["needs_person"]],
       ["break E", after_e["ready_to_send"], after_e["needs_person"]]],
      headers=["run", "ready_to_send", "needs_person"], title="The same 12 tickets, before and after break E",
      read="58 of 58 rows hold in both runs, yet no reply is ready to send after break E.")
```

+++
```python cell
reason = next(r["content"]["decide"]["reasons"] for r in store.records(e, "decide", workflow="support_desk")
              if r["content"]["decide"]["ticket_id"] == "T-00121")
print("T-00121, break E:", reason)
check("ready_to_send after break E", after_e["ready_to_send"], 0)
```

+++
**What it means:** `sandbox check` compares counts and statuses: how many records each action
stored and how they ended. Break E changed no count: `decide` still stored 12 records, all
`success`. It changed a value: every ticket is now `needs_person`, with the reason "the quote is
not in the ticket". `T-00121` should be `ready_to_send`; it got `needs_person`; the cause is the
typo `quotes`.

A **value check** is a test that reads stored field values and compares them, for the bugs that
change no count. **🧩 Your turn:** write a value check that would catch break E. Use
`here.statuses(project)`.

```python cell
def my_value_check(project):
    return None           # replace with your check: return True when the statuses are right
check_answer("my value check on break E", my_value_check(e), False, "It must fail on break E.")
check_answer("my value check on the clean run", my_value_check(desk), True, "It must hold on the clean run.");
```

<details><summary>Answer</summary>

```python
def my_value_check(project):
    return here.statuses(project)["ready_to_send"] == 9
```

It holds on the clean run (9 tickets are `ready_to_send`) and fails on break E (0). In a real
project, put such a check in your test suite next to `agac sandbox check`, and read the values
with `agac records -w support_desk -A decide --sandbox --field content.decide.status`.
</details>

+++
```python cell
def failing(result):
    ok, total = here.held(result)
    return f"{total - ok} of {total}"
table([["A: a wrong reference", "the check before the run", broken_a.code, failing(broken_a), f"{sec_a:.1f}"],
       ["B: a dropped dependency", "the check before the run", broken_b.code, failing(broken_b), f"{sec_b:.1f}"],
       ["C: a guard on a string", "the counts (the run exited 0)", broken_c.code, failing(broken_c), f"{sec_c:.1f}"],
       ["D: no retry", "the counts and the exit code", broken_d.code, failing(broken_d), f"{sec_d:.1f}"],
       ["E: a key typo in a tool", "nothing: a value check is needed", passed_e.code, failing(passed_e), f"{sec_e:.1f}"]],
      headers=["break", "caught by", "check exit code", "rows that fail", "seconds"],
      title="Five breaks, one command", read="A and B never reach a model call. C passes the run but not the counts. E passes both.")
```

+++
For A and B the run stopped before it wrote a result, so the check compared only the exit code
and printed the row `run: wrote no result`: 2 rows, both failing, and none of the 57 others.

> **🎤 Say it in the interview**
> - **The problem:** a one-line change (a typo, a dropped dependency, quotes in a guard, a deleted
>   retry block) can break a 24-action workflow, sometimes with exit code 0.
> - **Why it happened:** the run's exit code says if records failed, not if records arrived.
> - **How agac solves it:** the check before the run catches wrong references and missing
>   dependencies before any call; `agac sandbox check` runs the whole graph offline in seconds and
>   compares 58 counts, so a guard that filters everything or a missing retry fails the test.
> - **The limits I must admit:** the check compares counts and statuses, not values. A tool that
>   reads the wrong key passes 58 of 58; I add value checks on `agac records` for the fields that
>   matter.

+++
## 3. The starter and our ticket project

> **📌 Ask 3e · Final code, a change table, limits and practice questions.** You can compare two
> designs of the same domain with the review lines of notebook 23, and say what each one does
> better.
>
> **Why this section:** in an interview you are asked "how would you build it?". The starter is a
> second answer to the question our ticket project answers.

We write the ticket project at the stage that notebook 04 leaves (`data_flow`), and count the
same facts for both workflows with the reader of notebook 23:

```python cell
ticket = running_example.stage("data_flow", work / "triage")
ours, theirs = here.design_facts(ticket, "triage"), here.design_facts(desk, "support_desk")
rows = [[k, ours[k] if isinstance(ours[k], (int, bool)) else len(ours[k]),
         theirs[k] if isinstance(theirs[k], (int, bool)) else len(theirs[k])] for k in ours]
table(rows, headers=["fact (from the workflow file)", "triage at data_flow", "support_desk"],
      title="Two designs of a support desk",
      read="Counts of the main workflow file; the loop's two actions of support_desk are in its branch file.")
```

+++
| Design question | Our ticket project (stage `data_flow`, notebook 04) | `support_desk` | Decision |
|---|---|---|---|
| Who sets the final outcome? | The model: `classify` gives the category, `draft_reply` the reply | The tool `decide`, from every check | D8 |
| Are the model's facts checked against a source? | No | Yes: the quote in the ticket, each card fact in its article, each number of the reply | D9 |
| What does the reply writer see? | The category, the urgency, the summary, the plan | The ticket and only the checked facts, never the articles | D3 |
| Does any action grade itself? | No grading yet (notebooks 07–08 add rules and judges) | No: rules, a judge with `severity: warn`, tools | D10 |
| Transport faults | No `retry:` yet (notebook 10 adds it) | `retry: {max_attempts: 2}` in `defaults:` | D11 |
| Tests | None at this stage | `sandbox.yml` with pins, `sandbox_expected.yml` with 58 values | D13 |
| A person | Not yet (notebook 19) | `approve_reply`, the last step | D19 |
| Reference answers | `running_example.gold()`, read by the course, never by a prompt | `golden_check`, the only reader of the golden records | D10 |

**What it means:** at the stage we compared, our project is a short chain where the model's words
are the result. The starter is a "write, then check" design: each LLM action whose output decides
the status is followed by a tool that checks or combines it (only the tags of `tag_reply` have no
tool check), and a tool decides. It costs more actions (14 named entries plus a loop of 2, against
3) and more files, and it pays back where a wrong reply is expensive.

**Not tested here:** the later stages of the ticket project (notebooks 05–19) add guards, a router,
tools, rules, judges, retry and human review; this notebook compares only with the `data_flow`
stage that the shared helpers write.

<details><summary>❓ Check: you may add one idea of the starter to the ticket project. Which one gives the most for the least work, and which decision backs it? (click)</summary>

There is no single answer; defend yours with a cost. A strong one: a tool that checks a model
fact against its source, as `check_facts` checks the quote (D8, D9). It is one small tool and one
dependency, and it turns a silent wrong answer into a reason that a person can read. `retry:` is
even cheaper (one block, D11), but it fixes the transport, not the content.
</details>

+++
## Key points

1. `support_desk` has 5 LLM entries (`score` runs as 2 versions), 10 tool entries and 1 human
   review, plus a router, a join and a loop. LLM actions write; tools check the facts against the
   ticket or the help article; the tool `decide` sets the status; a person approves last. The
   table of section 1 maps each feature to the notebook that teaches it.
2. `agac sandbox check` runs the whole workflow offline and compares 58 values (exit code, scenario
   counts, each action's status and counts) in seconds, with no model call.
3. A wrong reference and a dropped dependency stop at the check before the run; a guard that
   filters everything exits 0 but fails 54 rows; a missing `retry:` fails 15 rows. A wrong value
   that changes no count (break E) passes: add value checks.
4. Our ticket project at `data_flow` lets the model's words be the result; the starter checks the
   model's facts that decide the outcome with code and lets a tool decide, at the cost of more
   actions.

+++
## 🧠 Test yourself

1. Which action of `support_desk` sets `ready_to_send`, and why is it not an LLM action?
2. Where do the 24 errors and the 12 broken rules of the scenario line come from?
3. Why does `agac inspect` count 20 actions and the run 24?
4. Break C exited 0. What did the check compare to catch it?
5. Why did break D give exit code 1 and not 3?
6. You drop `check_facts` from the dependencies of `decide`. What happens, and why?
7. Name one bug that passes the 58 checks, and the check that would catch it.
8. Give two design choices of the starter that our ticket project does not have at `data_flow`.

<details><summary>Answers</summary>

1. The tool `decide`. The status follows rules (every check passed, the raters agree, the urgency
   is not too high); code decides that the same way each time, for free (D8).
2. The scenario gives each rater's first call a rate limit: 12 tickets × 2 raters = 24, healed by
   `retry:`. It breaks the `not_null` rule of each first reply: 12, healed by repair.
3. The loop `reply_round` becomes one copy of its two actions per round: two rounds, four actions,
   in place of the one loop entry and the branch.
4. The counts of each action: `ticket_facts` and every later action stored 0 records, not 12.
5. Every record of `score_1` and `score_2` failed, so the two actions failed as a whole and the
   actions after them were skipped. Exit code 3 is for a run that finished with some failed records.
6. The check accepts it and 58 of 58 hold: `check_facts` is still upstream through `assigned` and
   the three desks.
7. A tool that reads a wrong key (`quotes`): no count changes. A value check on
   `agac records ... --field content.decide.status` (9 tickets `ready_to_send`) catches it.
8. Any two: a tool sets the status; the model's facts are checked against their source; `retry:`; a
   scenario and 58 expectations; a person approves last; golden records that only a tool reads.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
