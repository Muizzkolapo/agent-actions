# 01 · Why agac exists

**Time:** about 35 minutes. **You need:** notebook 00 (the setup check). You know Python,
JSON and the shell.

**Questions this notebook answers:**

1. What goes wrong when a plain Python loop calls a model once for each of many tickets?
2. What does agac do differently for the same job?
3. Why does agac describe a job as YAML, prompts and schemas, and not as Python code?

```python cell
%run ../course_helpers/setup.py
import json
from course_helpers.extra import nb01 as here
work = fresh_workspace("01_why_agac")
tickets = running_example.tickets()
```

+++
## 1. The job

A support team gets **tickets**: messages from customers. A person reads each ticket and
gives it a **category** (billing, technical, account or spam), so the right team answers it.
The team wants a model to do this first sort. Here are three of the 24 tickets of this course:

```python cell
table([[t["id"], t["subject"], t["body"][:60] + "…"] for t in tickets[:3]],
      headers=["id", "subject", "body (start)"], title="Three of the 24 tickets",
      read="Each ticket has an id (T-01 to T-24), a subject and a body. The model reads the subject and the body.")
```

+++
> **📌 Ask 3b · The problem first, with the original failing.** Before agac appears, you see
> the plain solution fail on a real run, with the numbers.
>
> **Why this section:** each agac feature in this course answers one of these failures. If you
> know the failure, you can defend the feature.

This is the script most people write first. It asks the model about each ticket, keeps the
answers in a list, and writes the list to a file at the end:

```python cell
def plain_script(tickets, model, out_file):
    answers = []
    for ticket in tickets:
        answers.append(model(ticket))             # one paid model call per ticket
    out_file.write_text(json.dumps(answers))      # the file is written at the end
    return answers
```

+++
The model is `here.PaidModel`, a stand-in for a paid model API. It counts the requests you send
and the answers you pay for. Like a real provider under load, it refuses request 13 with a
**rate limit** error: a provider's limit on requests per minute. Over the limit, the provider
answers "429 Too Many Requests" and gives no answer.

#### 🧪 Experiment 1.1 · A crash loses the paid answers
- **What we test:** what the plain script keeps when the model fails in the middle of the run.
- **What we do:** we run the script on the 24 tickets. Request 13 fails. Then we run it again.
- **What to look at:** the answers we paid for, and the answers we kept.

> **🤔 Predict first:** request 13 fails. How many answers does the first run keep in
> `results.json`? Write your guess before you run the next cell.

This failure is the result we want: it shows the problem.

```python cell
model = here.PaidModel(fail_at=13)
out_file = work / "results.json"
try:
    plain_script(tickets, model, out_file)
except here.RateLimitError as error:
    print("The script stopped:", error)
print("results.json exists:", out_file.exists())
first_run = {"requests": model.requests, "paid": model.answers, "kept": 0}
```

+++
The first run stopped at ticket T-13. The 12 answers before it were in the `answers` list,
in memory only, and the error threw them away. We run the script again from the start:

```python cell
answers = plain_script(tickets, model, out_file)
second_run = {"requests": model.requests - first_run["requests"],
              "paid": model.answers - first_run["paid"], "kept": len(answers)}
table([["first run", *first_run.values()], ["second run", *second_run.values()],
       ["total", model.requests, model.answers, len(answers)]],
      headers=["run", "requests sent", "answers paid for", "answers kept"],
      title="The plain script, 24 tickets, one rate limit",
      read="Compare 'answers paid for' with 'answers kept' in the total row: the difference is money spent twice.")
check("answers the plain script paid for", model.answers, 36)
```

+++
**What it means:** the script paid for 36 answers to keep 24. The 12 answers of the first run
were paid for and lost, because the script saves nothing until the last line.

**Consequence:** the loss grows with the run. A failure near the end of a long run costs
nearly the whole run. Catching the error is not enough: you must also know which tickets
already have an answer, and that needs the next thing the script lacks.

<details><summary>❓ Check: which change keeps the 12 answers? (click for the answer)</summary>

a) Catch the error and continue the loop. b) Write each answer to a file when it arrives,
with the ticket id. c) Send each request three times.

**b** is right. It saves each answer at once, and the id tells a second run what is done.
**a** keeps the run alive but leaves T-13 without an answer, and the list position of every
later answer is now wrong. **c** pays up to three times for each ticket and still loses
everything if the third request fails.
</details>

+++
## 2. An answer without an id

The file `results.json` holds a list of answers. Which answer belongs to which ticket? Only
the position in the list says it: answer 1 is for the first ticket in the file. Look:

```python cell
print(out_file.read_text()[:120], "…")
```

+++
#### 🧪 Experiment 1.2 · A new ticket moves every answer
- **What we test:** whether the saved answers still match the tickets the next day.
- **What we do:** a new ticket, T-25, arrives at the top of the file. We match yesterday's
  answers to today's tickets by position, as the script's output allows.
- **What to look at:** how many of the 24 old tickets now show another ticket's answer.

> **🤔 Predict first:** one ticket was added. How many of the 24 old tickets get a wrong answer?

This failure is the result we want.

```python cell
saved = json.loads(out_file.read_text())                      # 24 answers, no ids
new = {"id": "T-25", "channel": "chat", "tier": "free",
       "subject": "Dark mode resets", "body": "Dark mode turns off after every update."}
today = [new] + tickets
by_position = {t["id"]: answer for t, answer in zip(today, saved)}
own = {t["id"]: here.label_for(t["subject"] + " " + t["body"]) for t in tickets}
wrong = [i for i in own if by_position.get(i) != own[i]]
print(len(wrong), "of", len(own), "old tickets now show another ticket's answer")
```

+++
```python cell
table([[i, by_position.get(i, "(no answer)"), own[i]] for i in ["T-03", "T-04", "T-05", "T-24"]],
      headers=["ticket", "answer by position", "its own answer"],
      title="Four tickets after T-25 was added at the top",
      read="Each answer moved down one place: T-04 (a spam ticket) now shows T-03's answer, and T-24 has none.")
```

+++
**What it means:** the answers did not change; their order did. An answer that does not
carry the id of its ticket is correct only while nobody changes the input file.

**Consequence:** a team cannot trust a re-sorted or extended file, cannot add tickets to an
earlier run, and cannot answer the question "what did the model say about T-04?".

+++
## 3. Nothing checks the answer

The prompt asked for one of four categories. Did the model keep to them?

#### 🧪 Experiment 1.3 · A wrong answer is stored without a warning
- **What we test:** whether the script notices an answer outside the four categories.
- **What we do:** we compare each saved answer with the four allowed values.
- **What to look at:** which tickets got another value, and what the next step does with it.

This failure is the result we want.

```python cell
bad = {t["id"]: answer for t, answer in zip(tickets, saved) if answer not in here.ALLOWED}
print("Answers outside", here.ALLOWED, "->", bad)
teams = {"billing": "Billing desk", "technical": "Engineering support", "account": "Account services"}
try:
    print("T-01 goes to:", teams[saved[0]])
except KeyError as error:
    print("The next step crashed on T-01: KeyError", error)
```

+++
**What it means:** the model answered `refund` for T-01 and T-13 and `Billing` (capital B)
for T-06. The script stored all three. The step that sends each ticket to a team crashed on
the first one. Nothing warned us when the answer arrived; we found it one step later.

**Consequence:** a wrong answer travels until some later step breaks, far from its cause. In
a longer pipeline, that later step may already have paid for its own model calls.

```python cell
problems = [["1", "answers live in memory until the last line", "1.1",
             f"{model.answers - len(answers)} of {model.answers} paid answers lost"],
            ["2", "an answer has no ticket id", "1.2", f"{len(wrong)} of 24 tickets show a wrong answer"],
            ["3", "nothing checks the answer", "1.3", f"{len(bad)} of 24 answers outside the 4 categories"],
            ["4", "one step cannot run again alone", "not shown here (notebook 11)", "—"]]
table(problems, headers=["#", "problem", "experiment", "what it cost here"],
      title="What the plain script got wrong",
      read="Each row is one problem; the last column holds the numbers from the runs above.")
```

+++
## 4. The same job as one agac action

**agac** (Agent Actions) runs a **workflow**: a set of **actions** described in YAML files. An
**action** is one task the model does for each record, here "give this ticket a category". A
**record** is one input item with its own id, here one ticket. agac keeps every answer and its
outcome in the **store**, a SQLite database file in the project.

The course writes the ticket project for you. Notebook 02 explains every file; here we look
only at the action:

```python cell
triage = running_example.stage("first_action", work / "triage")
show_file(triage / "agent_workflow/triage/agent_config/triage.yml", root=triage)
```

+++
Read the action `classify` at the bottom: its `prompt` is a text in `prompt_store/triage.md`,
its `schema` names the allowed answers, and `context_scope.observe` names the two ticket fields
the prompt may read. The **schema** is a file that says which fields an answer must have and
which values they may take:

```python cell
show_file(triage / "schema/triage/classify.yml", root=triage)
```

+++
For a fair comparison, agac must call the same fake model as the plain script. `StubModel` is a
small model server on this machine that speaks the API of a real provider. `here.QuotaStopOnce`
gives it the script's fake model, and one provider stop: the first request for T-13 gets the
answer "402: you exceeded your current quota", which a provider sends when the account's money
is used up. We point the workflow at the server:

```python cell
server = StubModel(here.QuotaStopOnce()).start()
here.use_local_model(triage, server)
```

+++
#### 🧪 Experiment 1.4 · A stop costs nothing that was paid for
- **What we test:** what agac keeps when the provider stops the run at T-13, as in Experiment 1.1.
- **What we do:** we run the workflow, then run it again after the stop.
- **What to look at:** the exit code, and the requests each run sends.

> **🤔 Predict first:** the run stops at T-13. How many requests does the second run send?

This failure is the result we want: we want to see what agac does with it.

```python cell
stop = agac("run", "-w", "triage", cwd=triage, expect=5, tail=3)
first_requests = len(server.calls)
print("requests in the first run:", first_requests)
```

+++
How to read the output: agac stopped the whole run, because no request can succeed until
someone adds money. **Exit code** 5 says that the provider stopped the run; the message says
"run again to resume". (Exit code 0 means every record succeeded; you meet 1 and 3 below.)

Where are the 12 answers that arrived before the stop? agac wrote each one to a
**checkpoint**: a table of the store that holds each answer as soon as it arrives, so a stopped
run can go on without paying again. The store is a SQLite file, so we can count its rows:

```python cell
import sqlite3
db = sqlite3.connect(triage / "agent_workflow/triage/agent_io/store/triage.db")
saved_answers = db.execute("select count(*) from checkpoint_output").fetchone()[0]
db.close()
check("answers in the checkpoint after the stop", saved_answers, 12)
```

+++
Now the money is back. We run the same command again:

```python cell
result = agac("run", "-w", "triage", cwd=triage, expect=3, show=False)
second_requests = len(server.calls) - first_requests
paid = store.usage(triage, sandbox=False)["total"]["calls"]
print("requests in the second run:", second_requests)
check("answers agac paid for", paid, 24)
```

+++
```python cell
table([["plain script", model.requests, model.answers, model.answers - len(answers)],
       ["agac", len(server.calls), paid, paid - 24]],
      headers=["", "requests sent", "answers paid for", "paid twice"],
      title="The same 24 tickets, the same stop at T-13",
      read="agac paid once for each ticket. The plain script paid twice for 12 of them.")
```

+++
**What it means:** the second run sent only the 12 requests that had no answer: T-13 to T-24.
`agac usage` counts the calls that returned an answer: 24, one for each ticket. agac kept the
12 answers of the first run in the checkpoint and used them.

**Consequence:** a long run can stop many times and still pay once for each record. You do not
write any saving code for this; every workflow gets it.

+++
#### 🧪 Experiment 1.5 · Every answer keeps its ticket
- **What we test:** whether agac's answers still match the tickets after T-25 is added at the top.
- **What we do:** we read the stored records, add T-25 at the top of a copy of the input file,
  run the copy, and compare each record's id.
- **What to look at:** how many of the 24 record ids stay the same.

Each stored record keeps the ticket it came from, and an id that agac made, its `source_guid`:

```python cell
first = store.records(triage, "classify", sandbox=False)
table([[r["content"]["source"]["id"], r["source_guid"][:8] + "…"]
       for r in sorted(first, key=lambda r: r["content"]["source"]["id"])[:4]],
      headers=["source.id", "source_guid"], title="The first four stored records",
      read="Each answer is stored with its ticket, so no position is needed.")
```

+++
The copy runs in the sandbox (`--sandbox`): agac answers with its built-in fake model, the
**mock**, and writes to separate sandbox files. Notebook 02 explains it.

```python cell
copy = running_example.stage("first_action", work / "triage_plus_one")
write_files(copy, {"agent_workflow/triage/agent_io/staging/tickets.json": [new] + tickets})
agac("run", "-w", "triage", "--sandbox", cwd=copy, expect=0, show=False)
ids_before = {r["content"]["source"]["id"]: r["source_guid"] for r in first}
ids_after = {r["content"]["source"]["id"]: r["source_guid"] for r in store.records(copy, "classify")}
same = sum(ids_before[i] == ids_after[i] for i in ids_before)
print(same, "of", len(ids_before), "record ids are the same after T-25 was added at the top")
check("unchanged record ids", same, 24)
```

+++
**What it means:** the record id does not depend on the position in the file. Notebook 03
shows how agac makes it, and what it lets you do.

+++
#### 🧪 Experiment 1.6 · A wrong answer is caught when it arrives
- **What we test:** what agac did with the answers `refund` and `Billing` of the fake model.
- **What we do:** we read the schema messages of both runs, and the outcome of each record after
  the second run, which ended with exit code 3.
- **What to look at:** the outcome of T-01, T-06 and T-13, and what the store holds for them.

> **🤔 Predict first:** three answers broke the schema. Did agac store them, stop the run, or
> do something else?

This failure is the result we want.

```python cell
for message in stop.find(r"Field 'category': '\w+' is not one of \[[^\]]*\]") + \
               result.find(r"Field 'category': '\w+' is not one of \[[^\]]*\]"):
    print(message)
agac("dispositions", "-w", "triage", cwd=triage, expect=0, head=6)
```

+++
The outcome of a record at an action is its **disposition**. `agac dispositions` counts them:
21 records succeeded and 3 failed. **Exit code** 3 means that the run finished and some records
failed.

```python cell
stored = store.answers(triage, "classify", "category", sandbox=False)
state = {r["content"]["source"]["id"]: r["_state"] for r in first}
rows = [[i, bad[i], stored[i] or "nothing (null)", state[i]] for i in sorted(bad)]
table(rows, headers=["ticket", "the model said", "agac stored", "record state"],
      title="The three answers outside the schema",
      read="agac stored nothing for these records: it marked them failed and went on with the others.")
check("records failed by the schema", store.dispositions(triage, sandbox=False)["classify"]["failed"], 3)
```

+++
**What it means:** agac checked each answer against the schema when it arrived. The three
answers outside the four categories did not reach the store; their records are `failed`, and
the 21 others succeeded. Nothing later can crash on `refund`.

`agac retry` sends the failed records to the model again. Does that fix them?

```python cell
before = len(server.calls)
agac("retry", "-w", "triage", cwd=triage, expect=3, tail=2)
print("requests sent by the retry:", len(server.calls) - before)
server.stop()
```

+++
**Consequence:** the retry sent only the 3 failed records, and they failed again: the same model
gave the same wrong answers. A retry repeats the question; it cannot fix a wrong answer. You fix
the cause (a clearer prompt, a rule with a hint; notebook 07), then retry.

⚠️ **Docs and code disagree.** The warning says "the answer did not parse". The answer did
parse: it was valid JSON that broke the schema. The page
`docs/reference/validation/output-validation.md` says a schema mismatch fails the action; in
v5.1.0 it fails only the record (see notebook 27).

+++
#### 🧪 Experiment 1.7 · A failure that goes away: retry fixes it
- **What we test:** what agac does when single requests fail for a short time (rate limits).
- **What we do:** a sandbox run where the mock refuses about one call in four with a rate limit,
  then `agac retry` when the limit is over.
- **What to look at:** whether the run stops, and how many records the retry fixes.

A **sandbox run** (`agac run --sandbox`) answers every action with the mock. A **scenario**
file, `sandbox.yml`, tells the mock which faults to add:

```python cell
sandboxed = running_example.stage("first_action", work / "triage_sandbox")
write_yaml(sandboxed, "sandbox.yml", """
seed: 7                       # the same faults on every run
actions:
  classify:
    errors: {rate: 0.25, kinds: [rate_limit]}   # about 1 call in 4 fails with a rate limit
""")
agac("run", "-w", "triage", "--sandbox", cwd=sandboxed, expect=3, tail=4)
```

+++
```python cell
counts = store.dispositions(sandboxed)["classify"]
check("records with an answer", counts["success"], 15)
check("failed records", counts["failed"], 9)
agac("retry", "-w", "triage", "--sandbox", "--scenario", "happy", cwd=sandboxed, expect=0, tail=3)
check("records with an answer after the retry", store.dispositions(sandboxed)["classify"]["success"], 24)
```

+++
**What it means:** a rate limit hits one request, not the account, so agac did not stop the run:
it marked 9 records `failed`, kept the 15 answers, and went on. `--scenario happy` is a built-in
scenario with no faults: the limit is over, and the retry answered the 9 records.

**Consequence:** agac treats two kinds of failure differently. A stop for the whole account (a
quota) stops the run, and a second run resumes it. A failure of one request fails one record,
and `agac retry` repairs it later. Notebook 10 goes deeper.

+++
## 5. Before and after, on the same 24 tickets

```python cell hidden
here.script_diagram();
```

+++
```python cell hidden
here.agac_diagram();
```

+++
How to read the two diagrams:

* **Grey boxes** are data: the ticket file and the result file. **White** is a step of the
  script. **Red** marks the problem: the answers wait in memory.
* **Blue** is an LLM action: agac calls the model there. **Pink** is a check: here the schema.
  **Purple** is the store. **Green** is the repair: `agac retry`.
* A solid arrow is the normal path of an answer. The dashed arrow goes back: `agac retry`
  sends the failed records to the action again.

```python cell
summary = [["answers live in memory", f"{model.answers - len(answers)} paid answers lost",
            "each answer kept in a checkpoint when it arrives; a second run resumes", "1.4, 1.7"],
           ["no id on an answer", f"{len(wrong)} of 24 wrong", "each record keeps its ticket and an id", "1.5"],
           ["nothing checks the answer", f"{len(bad)} bad answers stored",
            "the schema check fails the record", "1.6"]]
table(summary, headers=["problem", "plain script", "agac", "experiment"],
      title="The change, problem by problem", read="Read each row left to right: the problem, its cost, the agac answer.")
```

+++
## 6. Why YAML, prompts and schemas?

#### 🧭 Decision D1 · Why write workflows as YAML, prompts and schemas instead of code?

| Option | What we gain | What it costs |
|---|---|---|
| A plain Python script | Nothing new to learn; any logic is possible | Each team writes saving, ids, checks and retry again, and gets them wrong in the ways shown above |
| A Python library that runs your functions as a graph | Saving and retry come with the library; logic stays in code | The graph exists only when the code runs, so a tool cannot read it or check it before the first paid call |
| **Files: YAML for the workflow, text for prompts, YAML for schemas (agac)** | agac reads the whole job before any call: it can refuse a wrong workflow, show the graph and count the calls. A prompt or a schema is a file a reviewer can read without reading code | A new file format to learn. Logic that YAML cannot say goes into tool actions in Python (notebook 06) |

**Choice:** files, because a job described as data can be checked, shown and compared before
it spends money, and the runtime gives every workflow the same saving, ids, checks and retry.

**In production:** some teams need logic that the YAML cannot express. **The sign that would
make us change:** most actions of a workflow become tool actions with Python code. Then the
workflow is really code, and a code-first library fits it better.

**Not tested here:** this notebook compares agac only with the plain script. It does not run
any other library.

+++
> **🎤 Say it in the interview**
> - **The problem:** a plain loop over model calls kept answers in memory, had no record ids
>   and no output check. One rate limit made us pay for 12 answers twice, one new ticket moved
>   every answer, and a wrong label crashed the next step.
> - **Why it happened:** the script mixed the job (what to ask) with the plumbing (saving,
>   ids, checks, retry), and wrote the plumbing badly.
> - **How agac solves it:** the job is files (YAML, prompts, schemas); the runtime does the
>   plumbing the same way for every workflow: it keeps each answer in a checkpoint when it
>   arrives, so a stopped run resumes without paying again; it keeps each record's id and
>   outcome, checks each answer against the schema, and retries only what failed.
> - **The limits I must admit:** the YAML cannot say everything, so some logic goes into
>   Python tools. A schema check catches a wrong shape or value, not a wrong meaning: `billing`
>   for a technical ticket passes it (notebooks 07 and 08 add rules and judges). A retry
>   repeats the question, so it cannot fix a wrong answer.

+++
## Key points

1. A plain loop loses paid answers on a crash (36 paid for 24 kept here), matches answers to
   tickets only by position, and stores wrong answers without a warning.
2. agac keeps each answer in a checkpoint when it arrives, so the same stop at T-13 cost
   nothing (24 paid for 24). It keeps each record's id and outcome, checks each answer against
   the schema, and `agac retry` sends only the failed records.
3. A workflow is files, so agac can check and show the whole job before the first paid call.
   The cost is a new format, and Python tools for logic that YAML cannot express.

+++
## 🧠 Test yourself

1. The plain script failed at request 13. Why did the rerun pay for 24 answers and not 12?
2. Why is a list position a poor id for an answer?
3. What do exit codes 3 and 5 mean after `agac run`?
4. After the stop at T-13, why did the second agac run send only 12 requests?
5. `agac retry` ran after the rate-limit run. Which records did it send? Why did a retry not
   fix T-01?
6. A model answers `billing` for a technical ticket. Does the schema check catch it? Why?
7. Give one cost of describing a workflow in YAML.

<details><summary>Answers</summary>

1. The first run saved nothing (the answers were in memory), and the script cannot tell which
   tickets already had an answer, so it started from the start.
2. The position changes when a ticket is added, removed or re-sorted; the answer then points
   at another ticket (Experiment 1.2).
3. 3: the run finished, and some records failed. 5: the provider stopped the run (quota or
   billing); run again to resume. 0 means every record succeeded.
4. agac had kept the 12 answers of the first run in the checkpoint, so it sent only T-13 to T-24.
5. Only the 9 records with the disposition `failed`. T-01 failed because the model gave a wrong
   answer; the retry asked the same model again and got the same wrong answer.
6. No. `billing` is one of the allowed values, so the shape is correct. A wrong meaning needs
   a rule or a judge (notebooks 07 and 08).
7. A new format to learn, or: logic that YAML cannot say must go into a Python tool action.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
