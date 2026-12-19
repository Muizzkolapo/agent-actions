# 05 · Guards, routes and joins

**Time:** about 45 minutes. **You need:** notebook 04.

**Questions this notebook answers:**

1. How do you stop an action for some records, and what happens to those records after it?
2. Why does agac have two ways to say no, `filter` and `skip`, with different defaults?
3. How does a later action read a field that some records do not have?
4. How do you send each record down one of two paths, and bring the paths together again?

**🔁 Review first:**

1. (Notebook 02) Which two fields can an action not leave out, although agac never sends one of them
   to the model?
2. (Notebook 03) `classify` failed 9 records. What disposition do they get at `draft_reply`, and why?
3. (Notebook 04) `draft_reply` prints `{{ classify.category }}` but has no `dependencies:`. What does
   agac do?

<details><summary>Answers</summary>

1. `intent` and `context_scope`. The `intent` is for people and the documentation; it is not sent.
2. `unprocessed`, with the reason `upstream_unprocessed`: `draft_reply` reads `classify`, so it does
   not send a record whose `classify` answer is missing. Its tombstone names `classify` as the cause.
3. The preflight refuses the workflow (exit code 1): `classify` is not upstream of `draft_reply`.
</details>

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb05 as here
work = fresh_workspace("05_guards_routes_joins")
triage = running_example.stage("data_flow", work / "triage")
```

+++
## 1. Categories we can count on

The rule of this notebook is "spam gets no reply". But the mock's categories are fake: in notebook 02
only 6 of 24 matched the correct label. A count of "spam tickets that got a reply" would mean nothing.
So we fix the answers of `classify`: a scenario can **pin** a field, that is, set it to a fixed value
in the mock's answer. We pin each ticket's category and urgency to its correct label
(`running_example.gold()`). A `match` reads the fields the action observes, so each entry matches
the ticket's subject:

```python cell
here.pin_gold(triage)
agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=0, tail=3)
categories = store.answers(triage, "classify", "category")
gold = running_example.gold()
check("categories equal to the correct label", sum(categories[t] == gold[t]["category"] for t in gold), 24)
print("spam tickets:", sorted(t for t, c in categories.items() if c == "spam"))
```

+++
The problem, first: the workflow has no rule for spam. `draft_reply` wrote a reply to every ticket:

```python cell
replies = store.answers(triage, "draft_reply", "reply")
spam = sorted(t for t, c in categories.items() if c == "spam")
table([[t, categories[t], replies[t]] for t in spam], headers=["ticket", "category", "draft_reply.reply (mock)"],
      title="Replies written to spam tickets", read="Each line is a paid call, and a reply that must never be sent.")
check("spam tickets with a reply", sum(replies[t] is not None for t in spam), 3)
```

+++
## 2. Guards: filter, skip, warn

> **📌 Ask D1 · Guards: `skip`, `filter`, `warn`, UDF guards, timeouts.** You can stop an action for
> the records that do not meet a condition, choose what happens to them (`filter`, `skip` or `warn`),
> write the condition in Python when the expression language is not enough, and say what a guard's
> time limit does.
>
> **Why this section:** spam tickets must not get a reply, and should not cost a call.

A **guard** is a condition on an action, checked for each record before the action runs:
`classify.category != "spam"`. **on_false** says what happens to a record when the condition is false:

* `filter`: the action does not run, and the record is removed from this action and from every action
  below it.
* `skip`: the action does not run, and the record goes on to the actions below it, with this action's
  output empty (`null`).
* `warn`: the action runs anyway, and agac logs a warning.

#### 🧪 Experiment 5.1 · Four guards, one condition
- **What we test:** what each `on_false` does to the 3 spam tickets, and what a guard written as a
  plain string does.
- **What we do:** on a fresh copy each time, we put the guard on `draft_reply` and run with `--fresh`
  (a copy keeps the answers of section 1, and an edit re-runs nothing by itself; notebook 11).
- **What to look at:** the dispositions of `draft_reply` and the records it stored.

> **🤔 Predict first:** the docs describe `guard:` as a mapping with `condition:` and `on_false:`. What
> does agac do with a guard written as one string?

```python cell
rows = []
for label, guard in here.GUARDS.items():
    project = here.copy(triage, work / "guard")
    here.set_guard(project, guard, show=False)
    print(f"--- {label}:\n{guard.rstrip()}")
    result = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=project, expect=0, show=False)
    rows.append([label, *here.counts(store.dispositions(project), "draft_reply"), len(result.lines("Record failed guard condition"))])
table(rows, headers=["guard on draft_reply", "success", "filtered", "guard_skipped", "failed", "sent_elsewhere", "records stored", "warnings"],
      title="The same condition, four guards", read="Read the filtered, guard_skipped and records columns.")
check("a bare string acts like filter", rows[3][1:], rows[0][1:])
```

+++
**What it means:** `filter` and `skip` both saved the 3 calls: `draft_reply` answered 21 records.
`filter` stored 21 records: the 3 spam records are gone from `draft_reply` and from every action that
reads it. `skip` stored all 24: the 3 spam records go on, marked `guard_skipped`, with no reply.
`warn` answered all 24 and only logged a warning for each spam ticket (the last column). The plain string was accepted and
acted exactly like `filter`, the default of a condition (`agent_actions/guards/consolidated_guard.py`,
`GuardConfig.from_string`).

⚠️ **Docs and code disagree.** `docs/reference/configuration/index.md` gives the type of `guard` as
`object`. agac also accepts a string and treats it as `{condition: <string>}` with the default
`on_false`; the string form is not documented.

When the expression language is not enough, a **UDF guard** asks a Python function: `condition:
"udf:<name>"` names a function registered with `@udf_tool` in `tools/` (notebook 06 explains tools). It
returns true or false, and it gets a read-only copy of the record.

#### 🧪 Experiment 5.2 · A guard in Python, and what agac refuses
- **What we test:** a UDF guard, its default, and the limits that agac checks before the run.
- **What we do:** we write `tools/reply_guards.py`, use it as the guard of `draft_reply`, then try
  `on_false: filter` and a `timeout` on it, and `timeout: 0` on a condition guard.
- **What to look at:** the dispositions, and each refusal.

```python cell
udf = here.copy(triage, work / "udf")
write_files(udf, {"tools/reply_guards.py": here.UDF_FILE})
show_file(udf / "tools/reply_guards.py", root=udf)
here.set_guard(udf, '    guard:\n      condition: "udf:worth_a_reply"\n')
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=udf, expect=0, show=False)
check("guard_skipped by the UDF guard", store.dispositions(udf)["draft_reply"]["guard_skipped"], 3)
```

+++
This failure is the result we want: each line below is refused before the run.

```python cell
refusals = []
for old, new in [('"udf:worth_a_reply"\n', '"udf:worth_a_reply"\n      on_false: filter\n'),
                 ("      on_false: filter\n", "      timeout: 2\n"),
                 ('      condition: "udf:worth_a_reply"\n      timeout: 2\n', f"      condition: '{here.SPAM}'\n      timeout: 0\n")]:
    here.edit(udf, old, new, show=False)
    result = agac("inspect", "-w", "triage", cwd=udf, expect=1, show=False)
    refusals.append([" · ".join(line.strip() for line in new.splitlines()), result.find(r"Problem: (.+?)(?= Agent:| Fix:)")[0]])
table(refusals, headers=["guard of draft_reply", "what agac says"], title="Three refused guards",
      read="Each refusal comes from agac inspect, before any record is staged.")
```

+++
**What it means:** the UDF guard skipped the 3 spam tickets: a UDF guard's default is `skip`, and
`skip` is the only behavior it allows. A **guard timeout** (`timeout:`, default 5 seconds, or
`guard_timeout` in `defaults:`) limits the time one record's condition may take; it must be a positive
number, and a UDF guard takes none (it runs with no time limit). A record whose condition runs out of
time is not passed or filtered: it fails, and `agac retry` can send it again
(`docs/reference/execution/guards.md`, Timeouts).

**Not tested here:** a condition that runs out of time. The expression language has no slow operation:
the conditions above take milliseconds for 24 records.

#### 🧭 Decision D6 · Why guards, and why `filter` and `skip` as two different defaults?

| Option | What we gain | What it costs |
|---|---|---|
| No guard; the prompt tells the model to answer "no reply" for spam | Nothing new to learn | Every spam ticket costs a call, and the model may still write a reply (here 3 of 3) |
| A tool action that removes spam records before `draft_reply` | Full control in Python | An extra action and its code for a one-line condition; the removal is hidden in code |
| **A guard on the action, with `filter`, `skip` or `warn` (agac)** | The condition is one line in YAML, checked before the run; no call for a record that fails it; each outcome is counted (`filtered`, `guard_skipped`) | One more concept; a record's path below the action depends on `on_false`, so you must choose it |
| One default for every guard | Simpler to remember | Either a UDF error silently removes records (if `filter`), or a condition lets unwanted records reach every action below (if `skip`) |

**Choice:** a guard, with `filter` as the default of a condition and `skip` as the only behavior of a
UDF guard. A condition usually says "this record does not belong here or below" (spam): `filter` removes
it from everything below. A UDF guard is code that can raise an error; agac then passes the record
(`passthrough_on_error`), and `skip` keeps a judged record alive too, so no record disappears because
of a bug in your Python.

**In production:** the default decides what reaches the actions below. **The sign that would make us
change it:** records that should reach a later action (a queue note, an export) are missing there.
Then the guard needs `on_false: skip`, or the paths need a router (section 4).

> **🎤 Say it in the interview**
> - **The problem:** spam tickets got paid replies that must never be sent.
> - **Why it happened:** an action runs on every record it receives; a prompt instruction cannot stop
>   the call.
> - **How agac solves it:** a guard checks a condition before the call. `filter` removes the record from
>   the action and everything below it; `skip` leaves the action out and lets the record go on; `warn`
>   only logs. A UDF guard asks Python, with `skip` as its only behavior.
> - **The limits I must admit:** the expression language is small; the default differs by guard type; a
>   guard written as a plain string is accepted without a word.

<details><summary>❓ Check: a guard on <code>draft_reply</code> filters T-04. Does an action <code>archive</code> with <code>dependencies: [classify]</code> see T-04? (click)</summary>

Yes. A filter removes the record from `draft_reply` and from the actions that read `draft_reply`,
directly or through others. `archive` reads only `classify`, so it is not below the filter and sees all
24 records.
</details>

+++
## 3. A field that some records do not have

> **📌 Ask B5 · Optional observe (`a.f?`, `optional` with `default`).** You can let an action read a
> field that some records lack, with `?` or with `optional` and a `default`, and say what the action
> gets for those records.
>
> **Why this section:** with `on_false: skip`, the 3 spam tickets reach the actions below
> `draft_reply` with no reply. An action that reads the reply must not fail on them.

We keep `on_false: skip` and add `queue_note`, which writes one line per ticket for the team queue and
reads `draft_reply.reply`:

```python cell
notes = here.copy(triage, work / "notes")
here.set_guard(notes, here.GUARDS["on_false: skip"], show=False)
here.append(notes, here.QUEUE_NOTE)
checked = agac("inspect", "-w", "triage", cwd=notes, expect=0, show=False)
print(checked.find(r"'draft_reply\.reply' may be null at runtime\. .*? the action's namespace is null\.")[0])
```

+++
The preflight warns, but it does not refuse. **This failure is the result we want:**

```python cell
run_skip = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=notes, expect=3, show=False)
print(run_skip.find(r"Namespace 'draft_reply' is null on this record: [^.]+\.")[0])
check("records failed at queue_note", store.dispositions(notes)["queue_note"]["failed"], 3)
```

+++
An **optional field** is an `observe` entry that may be missing: the record does not fail, and the
action gets `null` or a `default` you give. There are two forms: `draft_reply.reply?`, or a mapping
`{field: draft_reply.reply, default: ...}`.

#### 🧪 Experiment 5.3 · Mark the reply optional
- **What we test:** the two forms of an optional field, and a YAML trap.
- **What we do:** we write `draft_reply.reply?` in the inline list, then quote it, then use the mapping
  form with a default.
- **What to look at:** the exit code, the dispositions of `queue_note`, and what its prompt printed for
  T-04.

This failure is the result we want: YAML does not accept a bare `?` inside `[ ]`.

```python cell
here.edit(notes, "observe: [classify.category, draft_reply.reply]", "observe: [classify.category, draft_reply.reply?]")
bad_yaml = agac("inspect", "-w", "triage", cwd=notes, expect=1, show=False)
print(bad_yaml.find(r"Fix: [^.]+\.")[0])
here.edit(notes, "draft_reply.reply?]", '"draft_reply.reply?"]')
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=notes, expect=0, show=False)
t04 = here.record_of(store.records(notes, "queue_note"), "T-04")
print("queue_note:", store.dispositions(notes)["queue_note"]["success"], "successes; T-04 holds draft_reply =", t04["content"]["draft_reply"])
```

+++
```python cell
here.edit(notes, '"draft_reply.reply?"]', '{field: draft_reply.reply, default: "(no reply: spam)"}]')
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=notes, expect=0, show=False)
t04 = here.record_of(store.records(notes, "queue_note"), "T-04")
trace = agac("traces", "-w", "triage", "--sandbox", "-A", "queue_note", "--record", t04["source_guid"], cwd=notes, expect=0, show=False)
print(trace.lines("One line for the queue")[0])
```

+++
**What it means:** with `?`, the 3 spam records succeeded at `queue_note`; their `draft_reply`
namespace stays `null` (the docs say a prompt prints a `null` as an empty string). With the mapping
form, the prompt printed the default. The preflight still checks an optional field's name: `?` says
"this record may not have it", not "this name may be wrong" (`docs/reference/context/context-scope.md`,
Optional Fields).

**Consequence:** after a `skip` guard, mark every field of the skipped action as optional in the actions
below, and give a `default` that the model can read.

<details><summary>❓ Check: you write <code>observe: [review.text?]</code> under <code>passthrough:</code> instead. What happens? (click)</summary>

agac refuses it when it loads the workflow: only an `observe` entry can be optional
(`docs/reference/context/context-scope.md`, Load errors). A passthrough does not read the field for the
prompt, so "optional" means nothing there.
</details>

+++
## 4. Two paths, one join

> **📌 Ask D3 · `- route:` and `- join:`; `sent_elsewhere`.** You can send each record down exactly one
> path with a router, bring the paths together with a join, and read the `sent_elsewhere` count in
> `agac dispositions`.
>
> **Why this section:** spam tickets need a short note of why they are spam; the others need a reply.
> The team wants one queue line for every ticket, whichever path it took.

The first idea is two guarded actions: `draft_reply` for the tickets that are not spam, a new action
`mark_spam` for the spam, and `queue_note` that reads both (a fan-in, notebook 04).

#### 🧪 Experiment 5.4 · Two guards and a fan-in
- **What we test:** whether two actions with opposite `filter` guards can be joined.
- **What we do:** `draft_reply` keeps its guard; `mark_spam` gets the opposite guard; `queue_note`
  depends on both.
- **What to look at:** the exit code, and the records of `queue_note`.

> **🤔 Predict first:** each ticket passes exactly one of the two guards. How many records reach
> `queue_note`?

This failure is the result we want.

```python cell
pair = here.copy(triage, work / "pair")
here.set_guard(pair, here.GUARDS["on_false: filter (the default)"], show=False)
here.append(pair, here.MARK_SPAM.replace("      observe: [source.subject, classify.category]\n",
            "      observe: [source.subject, classify.category]\n    guard:\n      condition: 'classify.category == \"spam\"'\n"))
here.append(pair, here.QUEUE_NOTE_AFTER_BOTH)
lost = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=pair, expect=0, tail=5)
print(lost.find(r"queue_note: dropped \d+ record\(s\) filtered by an upstream guard")[0])
check("records stored by queue_note", store.dispositions(pair)["queue_note"]["records"], 0)
```

+++
```python cell hidden
here.parallel_guards_diagram();
```

+++
**What it means:** the run ended with exit code 0 and a warning, `No records reached the final output`.
`queue_note` got 0 records: each ticket was filtered by one of the two guards, and a filtered record is
removed from every action below its filter, so no ticket was complete where the two sides meet (the log
says `dropped 24 record(s) filtered by an upstream guard`).

A **router** sends each record to one **branch** (the actions that start one path), chosen by the value
of one field. A **join** brings the branches back together under one name. The load turns both into
ordinary actions: the router writes the case of each record, and each first action of a branch gets the
guard `<router>.case == "<case>"` (`docs/reference/configuration/routes.md`).

#### 🧪 Experiment 5.5 · A router and a join
- **What we test:** whether every ticket reaches `queue_note` when a router chooses the path.
- **What we do:** a router `by_spam` on `classify.category` (spam → `mark_spam`, every other value →
  `draft_reply`), a join `outcome` of the two, and `queue_note` that reads `outcome`.
- **What to look at:** the router's line in the run output, the records of `queue_note`, and the
  `sent_elsewhere` counts.

```python cell
routed = here.copy(triage, work / "routed")
here.add_router(routed)
here.append(routed, here.MARK_SPAM)
here.append(routed, here.JOIN_AND_NOTE)
agac("inspect", "-w", "triage", cwd=routed, expect=0, tail=8)
```

+++
```python cell
routed_run = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=routed, expect=0, tail=9)
print(routed_run.find(r"✓ by_spam .*? — spam \d+, default \d+")[0])
agac("dispositions", "-w", "triage", "--sandbox", "-A", "draft_reply", cwd=routed, expect=0, head=6)
after = store.dispositions(routed)
table([[a, *here.counts(after, a)] for a in ["by_spam", "draft_reply", "mark_spam", "outcome", "queue_note"]],
      headers=["action", "success", "filtered", "guard_skipped", "failed", "sent_elsewhere", "records stored"],
      title="Dispositions with a router and a join", read="sent_elsewhere counts the records the router gave to the other branch.")
check("records stored by queue_note", after["queue_note"]["records"], 24)
```

+++
```python cell hidden
here.router_diagram();
```

+++
How to read the two diagrams: blue boxes are LLM actions; yellow boxes are decisions (a guard, the
router, the join); the red box is the problem, the green box the repair. Each arrow is a dependency.

**What it means:** the router's line counts the cases: `spam 3, default 21`. `draft_reply` answered 21
records and shows 3 **sent_elsewhere**: records that the router gave to another branch. They are
stored as `filtered` with the reason `sent_elsewhere` (`docs/reference/configuration/routes.md`), but
`agac dispositions` counts them apart, outside `Filtered` and `Total`, because they are not this action's
records. At the join, every record came back
through the branch that took it: `outcome` and `queue_note` hold 24 records. Each record holds the
output of its own branch under the join's name:

```python cell
records = store.records(routed, "queue_note")
table([[t, here.record_of(records, t)["content"]["by_spam"]["case"], here.record_of(records, t)["content"]["outcome"]]
       for t in ["T-01", "T-04"]], headers=["ticket", "by_spam.case", "outcome (the join)"],
      title="Two records at queue_note", read="A spam ticket holds outcome.reason; the others hold outcome.reply.")
```

+++
`queue_note` reads `"outcome.reply?"` and `"outcome.reason?"`: the join's schema holds the fields of both
branches, none of them required, so each record lacks one of them (section 3).

#### 🧭 Decision D7 · Why a router and a join instead of parallel guards?

| Option | What we gain | What it costs |
|---|---|---|
| Parallel actions with opposite `filter` guards, then a fan-in | No new concept | The fan-in gets no record (Experiment 5.4), and the run still ends with exit code 0 |
| Parallel actions with `skip` guards, then a fan-in | Every record reaches the fan-in | Each record goes through every branch's guard; a mistake in the conditions sends a record to two branches or to none, and nothing checks it |
| **A router on one field, branches, and a join (agac)** | Each record enters exactly one branch, chosen by one value; the load checks the cases against the field's `enum`, requires a `default`, and every record returns at the join (24 of 24); `sent_elsewhere` keeps the counts honest | Two more entries in the workflow; the router matches strings only, exactly; an action that starts a branch cannot have its own guard |

**Choice:** a router and a join, because "one record, one path, then together again" is a rule that
should be stated once and checked by the load, not rebuilt from conditions that must agree.

**In production:** the routing field must be reliable: the router follows the category, so a wrong
category sends a ticket down the wrong path. **The sign that would make us change it:** the decision
needs more than one field or a score, so a single `on:` field cannot express it. Then a tool action
computes the case first, and the router reads that tool's output.

> **🎤 Say it in the interview**
> - **The problem:** spam needs a note, the others a reply, and every ticket needs one queue line.
> - **Why it happened:** two `filter` guards remove each record from one side, so a step that reads both
>   sides gets nothing, and the run still reports success.
> - **How agac solves it:** a router sends each record into exactly one branch by one field; a join
>   brings every record back under one name; records given to another branch are counted as
>   `sent_elsewhere`, apart from `filtered`.
> - **The limits I must admit:** one string field decides; matching is exact; the join's fields are all
>   optional, so the actions after it must read them as optional.

<details><summary>❓ Check: the field's schema has <code>enum: [billing, technical, account, spam]</code>. You write cases for <code>spam</code> only, and <code>default: filter</code>. What happens? (click)</summary>

The load refuses it: with `default: filter`, every value of the `enum` needs a case
(`docs/reference/configuration/routes.md`, What the Load Refuses). With `default: [draft_reply]`, as in
Experiment 5.5, the other three values go to the default branch.
</details>

**Not tested here:** the refusal in the check above; it is read from the docs page, not run.

+++
## Key points

1. A guard checks a condition before an action runs, so a record that fails it costs no call. `filter`
   removes the record from the action and everything below it; `skip` leaves the action out and lets the
   record go on with a `null` output; `warn` only logs.
2. A condition guard defaults to `filter`; a UDF guard (`udf:<name>`, a Python function) allows only
   `skip`, because a bug in the code should not remove records. A guard written as a plain string acts
   like `filter`. A condition has a time limit (`timeout`, 5 seconds by default).
3. After a `skip` (or a join), a later action reads the missing field as optional: `"a.f?"` (quoted
   inside `[ ]`) gives `null`, `{field: a.f, default: ...}` gives the default.
4. Two `filter` guards and a fan-in lose every record. A router sends each record into one branch by one
   field, a join brings all records back, and `agac dispositions` counts the records given to the other
   branch as `sent_elsewhere`.

+++
## 🧠 Test yourself

1. `draft_reply` has `guard: {condition: 'classify.category != "spam"'}`. How many spam tickets does it
   store, and does `queue_note`, below it, see them?
2. The same guard with `on_false: skip`. What does `queue_note` get for a spam ticket?
3. Why can a UDF guard not use `on_false: filter`?
4. You write `observe: [classify.category, draft_reply.reply?]`. What does agac say?
5. Why did `queue_note` get 0 records in Experiment 5.4, and what exit code did the run give?
6. What does `sent_elsewhere` count, and why is it not in `Total`?
7. When would you replace the router's `on:` field by a tool action that computes the case?

<details><summary>Answers</summary>

1. None: `filter` removes them from `draft_reply` and from every action that reads it, so `queue_note`
   does not see them.
2. The record, with `draft_reply` set to `null`. If `queue_note` reads `draft_reply.reply` without `?`,
   the record fails; with `?` or a default, it succeeds.
3. agac allows only `skip` for a UDF guard: the code can raise an error, and a record must not
   disappear because of a bug. agac refuses the pair before the run.
4. A YAML error: a bare `?` inside `[ ]` must be quoted. The message gives the fix.
5. Each ticket was filtered by one of the two guards, and a filtered record is removed from every action
   below its filter. The run gave exit code 0 with the warning "No records reached the final output".
6. The records that a router sent to another branch. They are not this action's records, so they are
   not counted in its `Total`.
7. When the choice needs more than one field or a score: the router matches one string field exactly.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
