# 19 · Human review

**Time:** about 40 minutes. **You need:** notebooks 05 (guards, routes and joins) and 07 (expectations).

**Questions this notebook answers:**

1. How does a workflow stop for a person's decision, and what does the person see?
2. Where are the decisions kept, and how does a rejected record go on?
3. What happens when nobody decides in time, and how does the review go on later?
4. How do you test a workflow with a review step when no person is there?

**🔁 Review first** (notebooks 16 to 18):

1. What can `dispatch_task('name')` decide for each record?
2. An action searches a knowledge base with `context_scope.retrieve`. What does agac add to the graph?
3. A new row arrives in the database of a `type: database` source. Does a plain `agac run` answer it?

<details><summary>Answers</summary>

1. The text of the prompt, or the output schema (from `schema_options`): a Python tool picks it
   for each record.
2. A step of its own, named `<action>__<entry>`, that runs the local search before the action and
   stores the matches like any action's output.
3. No. A plain run reads the snapshot. `agac run --refresh-input` reads the query again and
   answers only the new and changed rows.
</details>

```python cell
%run ../course_helpers/setup.py
import json, shutil
from collections import Counter
from course_helpers.extra import nb19 as here
work = fresh_workspace("19_human_review")
gold = running_example.gold()
```

+++
## 1. A wrong label that nobody sees

> **📌 Ask F7 · `kind: hitl`: human review.** You can add a human review action to a workflow,
> say what the reviewer sees and what the run does while it waits, read the decisions in the
> store, send approved and rejected records down different paths, and test the workflow with no
> person (auto-approve). You can also drive the review server over HTTP.
>
> **Why this section:** a schema, a rule or a judge cannot tell that a valid label is the wrong one
> for a ticket. Before a reply goes to a customer, the team wants a person to confirm the category.

The ticket project gets a second action, `draft_reply`. The model is not the mock this time:
`here.weak_model` runs behind a small model server on this machine (`StubModel`, notebook 01). It
picks the category from words in the ticket, so it is right for most tickets and wrong for a few,
like a weak real model.

```python cell
project = running_example.stage("first_action", work / "triage")
model = StubModel(here.weak_model).start()
here.use_local_model(project, model)
write_files(project, {"schema/triage/reply.yml": "name: reply\nfields:\n  - {id: reply, type: string, required: true}\n",
                      "schema/triage/relabel.yml": "name: relabel\nfields:\n  - {id: category, type: string, "
                                                    "enum: [billing, technical, account, spam], required: true}\n"})
```

+++
```python cell
here.add_to_workflow(project, """
  - name: draft_reply
    intent: "Draft the first reply to the customer"
    dependencies: [classify]
    prompt: |
      Write the first reply to a {{ classify.category }} ticket.
      Subject: {{ source.subject }}
    schema: reply
    context_scope:
      observe: [classify.category, source.subject]
""")
```

+++
#### 🧪 Experiment 19.1 · A valid but wrong label goes all the way
- **What we test:** whether anything in the workflow stops a category that is allowed but wrong.
- **What we do:** a real run (not `--sandbox`) on the weak model; then we compare each category
  with the correct label a person wrote (`running_example.gold()`).
- **What to look at:** the exit code, the number of wrong categories, and the reply of one of them.

This failure is the result we want: it shows the problem.

```python cell
agac("run", "-w", "triage", cwd=project, expect=0, tail=3)
category = store.answers(project, "classify", "category", sandbox=False)
reply = store.answers(project, "draft_reply", "reply", sandbox=False)
wrong = sorted(t for t in gold if category[t] != gold[t]["category"])
check("categories that are wrong", wrong, ["T-10", "T-22", "T-24"])
```

+++
```python cell
subjects = {t["id"]: t["subject"] for t in running_example.tickets()}
table([[t, subjects[t], gold[t]["category"], category[t], reply[t]] for t in wrong],
      headers=["ticket", "subject", "correct", "the model said", "the drafted reply"],
      title="The three wrong categories, after the run", read="Each wrong category is an allowed value, so it passed the schema and reached the reply.")
```

+++
**What it means:** the run ended with exit code 0. 21 of 24 categories are right; three are wrong
and each one got a reply. T-24 asks how to upgrade "from Free to Pro"; the word "Free" made the
weak model say `spam`, and the reply offers the "spam team". The schema accepted `spam`: it is
one of the four allowed values.

**Consequence:** a check on the shape (notebook 07) cannot see this, and a judge (notebook 08) is
another model that can be wrong too. Where a mistake is expensive (a reply to a customer, a refund,
a legal answer), the team wants a person to decide before the next action runs.

+++
## 2. A review step in the graph

A **human review action** is an action with `kind: hitl` (**HITL**: human in the loop). When the run
reaches it, agac starts the **review server**, a small web app on `127.0.0.1`, prints its address
and waits. A person opens the address in a browser and approves or rejects each record. When the
person submits, the run goes on. We add the action `review` between `classify` and `draft_reply`:

```python cell
port = here.free_port()            # hitl.port takes a port from 1024 up; we ask the system for a free one
here.add_to_workflow(project, f"""
  - name: review
    kind: hitl
    intent: "A person checks each category before a reply is drafted"
    dependencies: [classify]
    hitl:
      instructions: "Approve the category if it fits the ticket. Reject it and name the right category if not."
      port: {port}
      timeout: 120                 # seconds to wait for the decisions (5 to 3600; default 300)
    context_scope:
      observe: [source.id, source.subject, source.body, classify.category]   # what the reviewer sees
""")
```

+++
The decision of each record becomes three fields under the namespace `review`, the **decision
fields**: `hitl_status` (`approved` or `rejected`), `user_comment` and `timestamp`. Later actions read them like any other
field. `draft_reply` now runs only for approved records, and a new action, `relabel`, takes the
rejected ones and reads the reviewer's comment:

```python cell
here.edit_workflow(project, "    dependencies: [classify]\n    prompt: |\n      Write",
                   "    dependencies: [review]\n    guard:\n      condition: \"review.hitl_status == 'approved'\"\n"
                   "      on_false: filter\n    prompt: |\n      Write")
here.edit_workflow(project, "      observe: [classify.category, source.subject]\n",
                   "      observe: [classify.category, source.subject, review.hitl_status]\n")
```

+++
```python cell
here.add_to_workflow(project, """
  - name: relabel
    intent: "Give a rejected ticket the category the reviewer named"
    dependencies: [review]
    guard:
      condition: "review.hitl_status == 'rejected'"
      on_false: filter
    prompt: |
      A reviewer rejected the category {{ classify.category }} for this ticket.
      Reviewer note: {{ review.user_comment }}
      Subject: {{ source.subject }}
      Give the right category.
    schema: relabel
    context_scope: {observe: [classify.category, review.user_comment, source.subject]}
""")
```

+++
`draft_reply` must observe `review.hitl_status` although its prompt does not print it: agac refuses a
dependency that the action does not read (notebook 04). Before we run, we check the workflow:

```python cell
checked = agac("inspect", "-w", "triage", cwd=project, expect=0, show=False)
print(checked.find(r"relabel: prompt references 'review\.user_comment' .*? protects the ref\)")[0])
```

+++
The check passes with one warning: `user_comment` is not a guaranteed field, because an approval
needs no comment. Here the guard sends only rejected records to `relabel`, and a rejection must
carry a comment (`require_comment_on_reject: true` is the default), so every prompt of `relabel` has one.

We keep two copies of the project as it is now, for sections 4 and 5:

```python cell
for copy in ("timeout", "smoke"):
    shutil.copytree(project, work / copy)
```

+++
#### 🧪 Experiment 19.2 · A review, driven over HTTP
- **What we test:** what the reviewer sees, what the run does while it waits, and what happens after the submit.
- **What we do:** we start the run in the background. A script plays the reviewer: it reads the
  review page's data and sends one decision per record, the same HTTP requests the page sends.
  The reviewer knows the correct labels (`gold`): it approves a right category and rejects a wrong
  one with a comment that names the right category.
- **What to look at:** the fields on the page, the requests the server answers, and the step lines after the submit.

> **🤔 Predict first:** `classify` already answered all 24 records. While nobody has decided yet, what
> does the run do: go on with `draft_reply`, or wait?

`--rerun draft_reply` is needed: `draft_reply` answered every record in Experiment 19.1, and an edit
alone re-runs nothing (notebook 11).

```python cell
review = here.ReviewRun(project, "run", "-w", "triage", "--rerun", "draft_reply").start()
page = review.get("/api/context")
print("fields, in this order:", page["field_order"])
show_json(page["data"][23], title="Record 24 of the review page")
print("the run's last lines while it waits:", [line.strip() for line in review.progress()[-2:]])
```

+++
The page shows only the four fields that `review` observes. The run stopped at `review` and waits.
Now the reviewer decides. First, two requests that the server refuses:

```python cell
print(review.post("/api/review-record", {"index": 23, "hitl_status": "rejected"}))
print(review.post("/api/review-record", {"index": 23, "hitl_status": "approved"}, session="an-old-tab"))
print(review.post("/api/review-record", {"index": 23, "hitl_status": "approved"}))     # a first, wrong decision
```

+++
How to read the answers: `400`: a rejection needs a comment. `409`: the request carries the
session of another review page (the header `X-HITL-Session`); a tab left open on an earlier review
cannot change this one. `200`: a request with no session header is accepted, so record 24 now holds
a wrong approval. The reviewer now decides every record, record 24 again included:

```python cell
decisions = [here.decide(record, gold) for record in page["data"]]
answers = [review.post("/api/review-record", {"index": i, **d}) for i, d in enumerate(decisions)]
print("answers:", Counter(status for status, _ in answers))
print("rejected:", [(r["id"], d["user_comment"]) for r, d in zip(page["data"], decisions) if d["hitl_status"] == "rejected"])
print("record 24 holds:", review.get("/api/review-state")["record_reviews"][23])
print("submit:", review.post("/api/submit", {}))
```

+++
```python cell
result = review.finish(expect=0)
here.key_lines(result, r"✓ review \d+ records", r"Guard pre-filter for '\w+': \d+ passed, .*? of \d+ total",
               r"✓ (?:relabel|draft_reply) \d+ records")
print("requests the review server answered:", Counter(r.split(" ->")[0].split("?")[0] for r in review.requests()))
```

+++
**What it means:** the run waited at `review` until the submit; nothing after it ran before. The
submit released it: `draft_reply` answered the 21 approved records, `relabel` the 3 rejected ones,
and each guard filtered the others.

**Consequence:** a review is a step with an input (the observed fields) and an output (the decision
fields), like any action. The browser page is one client of the server; this script was another.

⚠️ **The limits of the review server (v5.1.0).** The page data (`GET /api/context`) needs no token:
any program of your user on this machine can read the records under review. A decision request
with no session header is accepted. A second decision for the same record replaces the first one
before the submit (record 24 above); the server keeps no history of changes. The docs say so: "The trust boundary is
loopback" (`docs/guides/human-in-the-loop.md`, Security Notes). Use it on your own machine, not on a
shared host.

<details><summary>❓ Check: the reviewer must also see the ticket's plan (<code>source.tier</code>). What do you change? (click)</summary>

Add `source.tier` to `context_scope.observe` of `review`. The review page shows exactly the fields
the review action observes, in that order (`field_order` above). A field in the prompt of another
action, or in the record, is not enough: the page reads only what `review` observes.
</details>

+++
## 3. The decisions are data

`agac records` shows what the review stored for each record:

```python cell
agac("records", "-w", "triage", "-A", "review", "--field", "content.review", cwd=project, expect=0, head=10)
```

+++
```python cell
status = store.answers(project, "review", "hitl_status", sandbox=False)
comment = store.answers(project, "review", "user_comment", sandbox=False)
relabel = store.answers(project, "relabel", "category", sandbox=False)
reply = store.answers(project, "draft_reply", "reply", sandbox=False)
table([[t, category[t], status[t], comment[t] or "", relabel.get(t, "—"), (reply.get(t) or "— (filtered)")[:45]]
       for t in ["T-01", "T-10", "T-22", "T-24"]],
      headers=["ticket", "classify", "review.hitl_status", "review.user_comment", "relabel", "draft_reply"],
      title="Four records after the review", read="A record goes left to right; the decision fields choose which action answers it next.")
```

+++
The prompt that `relabel` sent for T-10, read from its trace (notebook 20), holds the reviewer's comment:

```python cell
t10 = next(r for r in store.records(project, "relabel", sandbox=False) if r["content"]["source"]["id"] == "T-10")
agac("traces", "-w", "triage", "-A", "relabel", "--record", t10["source_guid"], cwd=project, expect=0, head=7)
```

+++
```python cell
final = {t: relabel.get(t, category[t]) for t in gold}
right = sum(final[t] == gold[t]["category"] for t in gold)
wrong_replies = sum(category[t] != gold[t]["category"] for t in reply)
table([["before the review", 24 - len(wrong), 24, len(wrong)], ["after review and relabel", right, len(reply), wrong_replies]],
      headers=["", "right categories", "replies drafted", "replies with a wrong category"],
      title="Before and after, on the same 24 tickets", read="The three rejected tickets got the reviewer's category and no reply yet.")
check("right categories after the review", right, 24)
```

+++
**What it means:** each decision is stored in the record, next to the answer it judged, with the
reviewer's comment and the time. The guards read `review.hitl_status` like any field. `relabel`
read the comment in its prompt, and the model followed it: T-24 is `billing` now. The rejected
tickets have no reply yet; a later run can draft one from `relabel`'s category.

**Consequence:** you can count, audit and replay the decisions with the same tools as the model's
answers: `agac records`, guards, `agac dispositions`. A decision is not lost in a chat or an email.

```python cell hidden
here.review_diagram();
```

+++
How to read the diagram: blue boxes are LLM actions, the orange box is the human review action, and
the yellow box stands for the two guards that read the decision. The arrows after it say which
records each action answers: `draft_reply` the approved ones, `relabel` the rejected ones.

<details><summary>❓ Check: you write the guard of <code>draft_reply</code> as <code>condition: "hitl_status == 'approved'"</code>. What happens? (click)</summary>

The guard cannot find `hitl_status`: a decision field lives under the namespace of the review
action, `review.hitl_status`. The docs say a missing field counts as "not matched", and a bare name
that exists inside a namespace is an error, so `on_false` applies and `draft_reply` filters every
record, also the approved ones (`docs/guides/human-in-the-loop.md`, "Guard Filters or Skips All
Records"). **Not tested here:** this case comes from the docs, not from a run.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** a valid but wrong category passed every automatic check and got a reply; the
>   schema cannot know that `spam` is wrong for an upgrade question.
> - **Why it happened:** checks test the shape of an answer, and a judge is another model; some
>   decisions need a person's authority.
> - **How agac solves it:** `kind: hitl` is an action in the graph. The run stops there and serves a
>   local review page; each decision is stored in the record as `hitl_status`, `user_comment` and
>   `timestamp`. Guards send approved and rejected records on different paths, and a later action can
>   read the comment.
> - **The limits I must admit:** the server is local and single-user: no login, the page data needs
>   no token, and the last decision for a record wins. The run blocks while it waits, at most one
>   hour per file.

+++
## 4. Nobody decides in time

#### 🧪 Experiment 19.3 · A review that times out, then `agac retry`
- **What we test:** what happens to the records when the reviewer stops halfway.
- **What we do:** in the copy `timeout`, we set `timeout: 5` (the smallest value). The reviewer
  decides 10 of 24 records and does not submit. Then `agac retry` opens the review again.
- **What to look at:** the exit code, the message, the file that keeps the 10 decisions, and the
  decisions the retry's page already holds.

This failure is the result we want: we want to see what agac keeps.

```python cell
late = work / "timeout"
here.edit_workflow(late, "      timeout: 120 ", "      timeout: 5   ")
review = here.ReviewRun(late, "run", "-w", "triage", "--fresh").start()
page = review.get("/api/context")
for i in range(10):
    review.post("/api/review-record", {"index": i, **here.decide(page["data"][i], gold)})
result = review.finish(expect=1)
print(result.find(r"HITL review timed out \(\d+/\d+ records reviewed\) in \S+ Partial reviews saved\. Run `agac retry` to review them\.")[0])
```

+++
```python cell
here.key_lines(result, r"all \d+ active input item\(s\) failed or exhausted \(\d+ failed, \d+ exhausted\)", r"○ draft_reply +skipped — Upstream dependency 'review' failed")
saved = next((late / "agent_workflow/triage/agent_io/target/review/hitl").glob(".hitl_reviews_*.json"))
kept = json.loads(saved.read_text())
print(saved.relative_to(late), "->", sum(r is not None for r in kept["record_reviews"]), "of", kept["total_records"], "decisions")
```

+++
The 24 records of `review` are failed, the actions after it did not run, and the run ended with
exit code 1. The 10 decisions wait in the **review state file**, under the action's output folder.
`agac retry` opens the review again:

```python cell
review = here.ReviewRun(late, "retry", "-w", "triage").start()
state = review.get("/api/review-state")
print("decisions already on the page:", sum(r is not None for r in state["record_reviews"]), "of", state["record_count"])
page = review.get("/api/context")
for i, done in enumerate(state["record_reviews"]):
    if done is None:
        review.post("/api/review-record", {"index": i, **here.decide(page["data"][i], gold)})
review.post("/api/submit", {})
here.key_lines(review.finish(expect=0), r"✓ review \d+ records", r"✓ (?:relabel|draft_reply) \d+ records", r"Retry complete\.")
check("the review state file is still there", saved.exists(), False)
```

+++
**What it means:** a timeout is not a decision. agac marked the 24 records `failed` instead of
sending them on unreviewed, and kept the 10 decisions on disk. The retry served the same records,
with those 10 decisions already in place; the reviewer sent the 14 others. The state file is
deleted after a submit.

**Consequence:** a reviewer can stop and go on later, and the run never treats "no answer" as
"approved". The cost: while the review is open, the run holds the workflow, and `timeout` is at
most 3600 seconds per file.

```python cell
my_answer = None    # after a timeout, which command opens the review again with the decisions kept?
check_answer("Command after a review timeout", my_answer, "agac retry -w triage",
             "The timeout failed the records; agac retry answers failed records again, and the review restores the state file.")
```

+++
## 5. Testing without a person

A workflow with a review step must still run in tests and in the sandbox. agac has two ways to
**auto-approve**: to approve every record with no person.

#### 🧪 Experiment 19.4 · Two ways to approve with no person
- **What we test:** what a sandbox run and the variable `AGAC_HITL_AUTO_APPROVE=true` do at `review`.
- **What we do:** a sandbox run of the main project; a real run of the copy `smoke` with the variable set.
- **What to look at:** the comment each record gets, the warning, and how many records `relabel` answers.

> **🤔 Predict first:** in these runs, does the path of the rejected records (`relabel`) run?

```python cell
sandboxed = agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, show=False)
here.key_lines(sandboxed, r"✓ review \d+ records", r"○ relabel +skipped — All records guard-filtered")
smoke = agac("run", "-w", "triage", "--fresh", cwd=work / "smoke", env={"AGAC_HITL_AUTO_APPROVE": "true"},
             expect=0, show=False)
here.key_lines(smoke, r"\[review\] AGAC_HITL_AUTO_APPROVE=true .*? approval gate\.", r"○ relabel +skipped — All records guard-filtered")
```

+++
```python cell
by_sandbox = store.answers(project, "review", "user_comment", sandbox=True)
by_variable = store.answers(work / "smoke", "review", "user_comment", sandbox=False)
table([["agac run --sandbox", *Counter(by_sandbox.values()).most_common(1)[0], store.dispositions(project)["relabel"]["success"]],
       ["AGAC_HITL_AUTO_APPROVE=true agac run", *Counter(by_variable.values()).most_common(1)[0],
        store.dispositions(work / "smoke", sandbox=False)["relabel"]["success"]]],
      headers=["run", "review.user_comment", "records with it", "records relabel answered"], title="Approved with no person",
      read="The comment is the only mark in the data that no person decided.")
model.stop()
```

+++
**What it means:** both ways approved all 24 records without a server, and wrote a comment that
says so: `auto-approved (sandbox)` in the sandbox store, `auto-approved (smoke test)` in the real
store, with a warning in the output. In both, `relabel` answered no record.

**Consequence:** the sandbox tests the approved path of the workflow, never the rejected one. To test
the rejected path, drive the review as in Experiment 19.2. Never set the variable where the data
matters: it approves every review gate of every workflow, and only the comment shows it.

<details><summary>❓ Check: a CI job runs every workflow with <code>AGAC_HITL_AUTO_APPROVE=true</code> exported for the whole job, and also writes production tables. What is wrong? (click)</summary>

The variable approves every review gate of every workflow the job runs, so production data gets
`approved` with no person; only the comment `auto-approved (smoke test)` shows it. Set it for one
command of a smoke test only, never where the data is kept. To test the review step itself, use the
sandbox (it writes apart from real data) and drive the rejected path over HTTP.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** a review step must not block tests, and a half-done review must not be lost.
> - **Why it happened:** a person is slow and may stop halfway; a test has no person.
> - **How agac solves it:** a timeout fails the records instead of passing them, the decisions made
>   wait in a state file, and `agac retry` serves them again. The sandbox and
>   `AGAC_HITL_AUTO_APPROVE=true` approve with no person and say so in the comment.
> - **The limits I must admit:** auto-approve tests only the approved path; the rejected path needs a
>   driven review. A timeout is per file and at most an hour.

+++
#### 🧭 Decision D19 · Why is human review a step in the graph, with decisions kept as data?

| Option | What we gain | What it costs |
|---|---|---|
| Review outside the workflow: export a file, people edit it, import it again | Any tool, any number of people, no server | The decisions lose the record id unless someone keeps it; nothing stops the next action from running first; no resume after a half-done review |
| A separate review service that the workflow calls and polls | Several reviewers, logins, remote access | A service to build and run; the decisions live in another system, so guards and audits need a second data source |
| **A `kind: hitl` action in the graph; each decision stored in the record (agac)** | The run cannot pass the step before the decisions; guards read `review.hitl_status` like any field (21 and 3 records in 19.2); a timeout fails the records, and `agac retry` keeps the decisions made (10 of 24 in 19.3); the sandbox can auto-approve | One person on one machine: no login, the page data needs no token, the last decision wins; the run waits, at most an hour per file; the sandbox never runs the rejected path |

**Choice:** a step in the graph, because a decision that the next action needs must come before it,
and a decision kept in the record can be read, guarded, counted and audited with the same tools as
any answer.

**In production:** keep reviews small (guard the review action so that only doubtful records reach
it, as the docs' "Pre-filtered HITL Review" pattern does), and keep the default comment rule on
rejections. **The sign that would make us change:** several people must review, reviews take longer
than an hour, or reviewers work on other machines. Then write the records to a review queue
(`outputs:`, notebook 18), let a review tool collect the decisions, and read them back into a
second workflow as a data source.

+++
## Key points

1. An action with `kind: hitl` stops the run and serves a local review page that shows the
   observed fields; the run waits until the reviewer submits, then goes on.
2. Each decision is stored in the record as `review.hitl_status`, `user_comment` and `timestamp`.
   Guards on later actions send approved and rejected records on different paths, and a later
   action can read the comment.
3. A review that times out fails its records (exit code 1 here, one file); the decisions made so
   far stay in a state file, and `agac retry` opens the review again with them.
4. A sandbox run and `AGAC_HITL_AUTO_APPROVE=true` approve every record with no person and mark it
   in the comment; the rejected path then never runs.

+++
## 🧠 Test yourself

1. What does the reviewer see on the review page, and which key decides it?
2. Where does agac store the decision of one record, and under which names?
3. A downstream guard reads `hitl_status == 'approved'`. What is wrong?
4. The reviewer rejects a record without a comment. What does the server answer, and why?
5. Nobody submits before the timeout. What happens to the records, and to the decisions already made?
6. Why did `draft_reply` need `--rerun` after we added the review step?
7. Your sandbox tests pass. Which path of a review workflow did they not test?
8. Name one limit of the review server that you would mention before using it on a shared server.

<details><summary>Answers</summary>

1. The fields that the review action observes (`context_scope.observe`), in that order.
2. In the record, under the namespace of the review action: `review.hitl_status` (`approved` or
   `rejected`), `review.user_comment` and `review.timestamp`.
3. The field lives under the review action's namespace: write `review.hitl_status == 'approved'`.
   Without it, the guard filters every record.
4. `400` with "Comment is required when rejecting." `require_comment_on_reject` is `true` by default,
   so a rejection always says why.
5. The records of that file are marked failed and nothing after the review runs for them. The
   decisions made stay in the review state file; `agac retry` serves them again.
6. `draft_reply` had answered every record before, and an edit alone re-runs nothing; a rerun must
   be named.
7. The rejected path: both auto-approve ways approve every record, so `relabel` answered none.
8. Any of: the page data needs no token; a request with no session header is accepted; the last
   decision for a record wins; there is no login and no remote review.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
