# 10 · Failures and retry

**Time:** about 45 minutes. **You need:** notebooks 03 and 07.

**Questions this notebook answers:**

1. Which failures does agac send again by itself, and which failures does it leave to you?
2. What does `agac retry` repair, and which options choose the records?
3. How do you stop a run that goes badly before it spends more money?
4. What does each exit code say, and why can two runs of one workflow not run at the same time?

**🔁 Review first:**

1. An answer breaks a rule of an `expect:` block with `repair: auto`. What does agac send to the
   model next?
2. Why must a different call judge an answer, and not the action that wrote it?
3. What does `agac sandbox check` compare, and what makes it fail?

<details><summary>Answers</summary>

1. The same prompt again, with the list of the rules that failed and their hints, so the model
   can correct that answer. It stops after `max_iterations` generations (notebook 07).
2. An action that grades its own answer has the blind spots that made the mistake. A judge is a
   separate call with its own prompt, and votes and a budget limit its cost (notebook 08).
3. It runs the workflow in the sandbox and compares the result (the exit code, the scenario counts
   and the counts of each action) with the values in `sandbox_expected.yml`. One value that
   differs makes it fail (notebook 09; notebook 12 goes deeper).
</details>

```python cell
%run ../course_helpers/setup.py
from collections import Counter
import shutil
from course_helpers.extra import nb10 as here
work = fresh_workspace("10_failures_retry")
seen = {}      # exit code -> the command that gave it (section 4 collects them)
```

+++
## 1. A failure that a second try fixes

> **📌 Ask G1 · `retry:` (off until the block exists).** You can say which errors a `retry:` block
> sends again, how many times and with which wait, what an `exhausted` record is, and why agac
> sends nothing again until the workflow has the block.
>
> **Why this section:** a provider refuses some requests for a short time. The ticket project must
> answer those tickets without a person starting a second run.

We start where notebook 01 stopped: the ticket project with one action, `classify`, and the
scenario that makes the mock refuse about one call in four with a rate limit.

```python cell
triage = running_example.stage("first_action", work / "triage")
write_yaml(triage, "sandbox.yml", """
seed: 7                                         # the same faults on every run
actions:
  classify:
    errors: {rate: 0.25, kinds: [rate_limit]}   # about 1 call in 4 fails with a rate limit
""")
agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=3, tail=3)
no_retry = store.dispositions(triage)["classify"]
check("records with an answer", no_retry["success"], 15)
check("failed records", no_retry["failed"], 9)
```

+++
A rate limit is a **transient error**: an error that goes away after a short wait, without a
change to the request. A network error, a timeout and a server error (HTTP 5xx) are transient
too. The 9 records failed at their first error, because the workflow has no **retry block**: the
`retry:` setting that tells agac to send a request again after a transient error. Without the block,
agac sends nothing again.

Each send of a request for one record is an **attempt**. Before the next attempt, agac waits: the
**backoff**. The wait is a random time up to `base_delay` (1 second), and the limit doubles after
each failed attempt, up to `max_delay` (60 seconds). A sandbox run skips the wait, because the
mock answers at once.

#### 🧪 Experiment 10.1 · Three attempts for each record
- **What we test:** what a `retry:` block with three attempts does with the same faults.
- **What we do:** we add the block to `defaults:`, and run again from the start (`--fresh`), so
  the same records fail their first attempt.
- **What to look at:** the dispositions, and the attempts in the event log.

> **🤔 Predict first:** 9 records failed their first attempt. With up to three attempts each, how
> many of the 9 get an answer?

```python cell
here.edit_workflow(triage, "  model_name: mock\n",
                   "  model_name: mock\n  retry: {max_attempts: 3}     # the first call and up to 2 more\n")
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=3, tail=5)
seen[3] = "agac run: a record is exhausted (10.1)"
```

+++
The run log of each command is `agent_io/sandbox/logs/events.json`: one event per line. We count
the requests the mock got, the rate limits and the answers, and read two retry lines:

```python cell
events = here.count_events(triage)
print(events["LLMRequestEvent"], "requests,", events["RateLimitEvent"], "rate limits,",
      events["LLMResponseEvent"], "answers")
for line in here.messages(triage, "skipped in sandbox")[:2]:
    print(line)
check("requests the mock got", events["LLMRequestEvent"], 40)
check("rate limits", events["RateLimitEvent"], 17)
with_retry = store.dispositions(triage)["classify"]
check("records with an answer", with_retry["success"], 23)
check("exhausted records", with_retry["exhausted"], 1)
```

+++
```python cell
fails = here.failures_per_record(triage)
by_count = Counter(fails.values())
table([[0, 24 - len(fails), "an answer at attempt 1"], [1, by_count[1], "an answer at attempt 2"],
       [2, by_count[2], "an answer at attempt 3"], [3, by_count[3], "exhausted: no attempt left"]],
      headers=["failed attempts", "records", "outcome"], title="The 24 records of classify, with retry: {max_attempts: 3}",
      read="Each row counts the records that failed that many attempts. Only the last row has no answer.")
exhausted_id = next(r for r, n in fails.items() if n == 3)
exhausted_ticket = here.ticket_ids(triage)[exhausted_id]
print("the exhausted record:", exhausted_id[:8], "=", exhausted_ticket)
check("records saved by the retry block", by_count[1] + by_count[2], 8)
```

+++
**What it means:** the block saved 8 of the 9 records. The mock got 40 requests for 24 records:
24 first attempts and 16 later attempts, and 17 of the 40 got a rate limit. One record failed all
three attempts. Its disposition is **exhausted**: a transient error on
every attempt, and no attempt left. It differs from `failed`, which says that one attempt failed
and nothing sent it again.

Each decision of the scenario uses the seed, the action, the record's input and the attempt
number. So the same records fail their first attempt in both runs, and a later attempt can pass.

**Consequence:** a `retry:` block turns most transient failures into answers within the run. It
costs requests (40 sends for 24 records here) and, with a real provider, time: the backoff.

`on_exhausted` says what an exhausted record does to the run. `return_last` (the default) keeps
the run going, as here. `raise` fails the action at once; section 4 shows it.

#### 🧪 Experiment 10.2 · Which errors does `retry:` send again?
- **What we test:** each of the seven error kinds of the mock, with the same `retry:` block.
- **What we do:** a **record entry** (an item of the scenario's `records:` list) selects records
  by a field of their input (`match`) and gives them a fault on every attempt (`error: <kind>`).
  Seven tickets get seven kinds.
- **What to look at:** how many attempts each record got, and its disposition.

```python cell
kinds = here.kind_scenario(triage, {"T-01": "rate_limit", "T-02": "timeout", "T-03": "server_error",
                                    "T-05": "refusal", "T-06": "truncated", "T-07": "empty", "T-08": "invalid_json"})
show_file(triage / "sandbox.yml", lines=(1, 6), root=triage)
```

+++
`here.kind_scenario` wrote one entry per ticket; the first two are shown. The mock sends
`truncated` as an answer cut in half, `empty` as an answer with no text, `refusal` as a model
that refuses, and `invalid_json` as text that is not JSON.

> **🤔 Predict first:** which of the seven kinds does a `retry:` block send three times?

```python cell
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=3, tail=2)
fails = here.failures_per_record(triage)
ids = {ticket: guid for guid, ticket in here.ticket_ids(triage).items()}
state = {r["content"]["source"]["id"]: r["_state"] for r in store.records(triage, "classify")}
reasons = here.quarantine_reasons(agac("dispositions", "-w", "triage", "--sandbox", "--quarantined", cwd=triage, show=False))
rows = [[t, k, fails[ids[t]], state[t], reasons[ids[t]]] for t, k in kinds.items()]
table(rows, headers=["ticket", "error kind", "attempts that failed", "disposition", "reason (dispositions --quarantined)"],
      title="Seven error kinds, retry: {max_attempts: 3}",
      read="3 attempts: retry sent the request again. 1 attempt: retry left it alone.")
check("kinds sent three times", sum(row[2] == 3 for row in rows), 3)
```

+++
**What it means:** `retry:` sent again only the three transient errors: `rate_limit`, `timeout`
and `server_error`. Each failed three attempts and is `exhausted`. The other four kinds are answers
that came back broken: no answer, half an answer, a refusal, or text that is not JSON. agac stored
each one as `failed` with the reason `parse_error` after one attempt, and `retry:` did not send
it again.

**Consequence:** a broken answer is not a transport problem. The same request would often get the
same answer back (notebook 01 showed it). agac gives broken answers to the `expect:` block of
notebook 07: `repair` sends a new request that says what was wrong.

### The provider's own client retries too

The mock raises its errors inside agac. A real provider is reached through its client library
(the vendor SDK), and the OpenAI client sends a failed request again by itself, two times, before
agac sees the error. A declared endpoint uses that client. We put a local server behind the
workflow, as notebook 01 did: `here.Provider` answers every request for T-01 with HTTP 429.

#### 🧪 Experiment 10.3 · Retries multiply
- **What we test:** how many requests one rate-limited record costs, without and with `retry:`.
- **What we do:** two runs of the ticket project on the local server; the second has
  `retry: {max_attempts: 3}`.
- **What to look at:** the requests the server got for T-01, and the time of each run.

> **🤔 Predict first:** without a `retry:` block, how many requests for T-01 reach the server?

```python cell
provider_rows = []
for block in ["", "  retry: {max_attempts: 3}\n"]:
    sdk = running_example.stage("first_action", work / "sdk")
    provider = here.Provider(rate_limited="Charged twice this month")
    with StubModel(provider) as server:
        here.use_local_model(sdk, server)
        here.edit_workflow(sdk, "  model_name: fake-model\n", "  model_name: fake-model\n" + block, show=False)
        result, seconds = here.timed(lambda: agac("run", "-w", "triage", cwd=sdk, expect=3, show=False))
    t01 = here.ticket_state(sdk, "T-01", sandbox=False)
    provider_rows.append([block.strip() or "(no retry block)", provider.requests["Charged twice this month"],
                          t01, seconds])
```

+++
```python cell
table(provider_rows, headers=["workflow", "requests for T-01", "T-01 disposition", "seconds (rounded)"],
      title="One ticket that always gets HTTP 429",
      read="The first row is the client library alone; the second row is agac's 3 attempts times the client's 3 sends.")
check("requests without a retry block", provider_rows[0][1], 3)
check("requests with retry: {max_attempts: 3}", provider_rows[1][1], 9)
check("the run with retry: took longer", provider_rows[1][3] > provider_rows[0][3], True)
```

+++
**What it means:** with "retry off", T-01 still got 3 requests: the client sent each request up to
three times. With `retry: {max_attempts: 3}`, agac made 3 attempts, and the client sent each one
3 times: 9 requests, and a slower run, for a record that never succeeded.

**Consequence:** "retry is off" means agac's own retry is off. Before you choose `max_attempts`,
count the client's sends too, and use `agac retry` later for what is left. `request_timeout` and
the concurrency settings of notebook 13 change the time of each attempt.

The page `docs/reference/execution/retry.md` says it too: the OpenAI, Anthropic and Groq clients
retry two times before agac's retry. The run shows it for a declared endpoint.

+++
#### 🧭 Decision D11 · Why keep retry apart from repair, and why is retry off by default?

| Option | What we gain | What it costs |
|---|---|---|
| One "try again" loop for every failure | One setting to learn | A broken answer sent again unchanged often comes back the same; a permanent error (a refusal, a bad key) costs every attempt; nobody can tell the cause from the count |
| **Two mechanisms: `retry:` sends the same request again after a transient error, with backoff; `expect:` repair sends a new request that names what was wrong (agac)** | Each failure gets the fix that can work: a wait for a rate limit, feedback for a broken answer (Experiment 10.2) | Two blocks to configure; a broken answer needs an `expect:` block, or it fails |
| Retry on by default | Works without a setting | Multiplies with the client's own sends (Experiment 10.3: 9 requests for one record) and hides a provider problem behind slow runs |
| **Retry off until a `retry:` block exists (agac)** | The author sets the attempts, the wait and the cost; without it, a failure shows at once as `failed`, and `agac retry` repairs it later | A run without the block fails records that one more try would fix (9 here) |

**Choice:** two mechanisms, and retry off until the workflow asks for it, because a transient
error and a broken answer need different fixes, and because every extra attempt costs requests and
time that the author must choose. The code keeps them apart: `retry:` sees only transport errors;
broken answers become `parse_error` records for `expect:`.

**In production:** put `retry: {max_attempts: 3}` in `defaults:` for every real vendor, and an
`expect:` block on each action whose answers can break. **The sign that would make us change
it:** `agac dispositions` shows many `exhausted` records with a rate-limit reason. Then lower
`record_concurrency` or `--concurrency-limit` (notebook 13) or raise `base_delay`, instead of more
attempts.

<details><summary>❓ Check: a run ends with 4 records <code>failed</code> with the reason <code>parse_error</code>. You add <code>retry: {max_attempts: 5}</code> and run again. What happens? (click)</summary>

Nothing changes for those 4 records. A `parse_error` is a broken answer, and `retry:` sends again
only transient errors (rate limit, timeout, server error). Also, a changed `retry:` block is not an
edit, so the completed action does not run again. Add an `expect:` block with `repair: auto`
(notebook 07), then use `agac retry` for the 4 records.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** some provider requests fail for a few seconds (rate limits, timeouts), and
>   some answers come back broken. A plain loop either stops or retries everything blindly.
> - **Why it happened:** the two failures look alike from outside (no usable answer), but one
>   goes away with a wait and the other needs a different request.
> - **How agac solves it:** a `retry:` block sends the same request again after a transient error,
>   with exponential backoff, up to `max_attempts`; then the record is `exhausted`. A broken answer
>   is a `parse_error` that `expect:` repair handles with feedback. Retry is off until the block
>   exists, so the author chooses the cost.
> - **The limits I must admit:** the vendor client retries on its own, so attempts multiply (3 × 3
>   = 9 requests here). In the sandbox the backoff is skipped, so the sandbox shows the attempts,
>   not the time they cost.

+++
## 2. `agac retry`: repair what is left

> **📌 Ask G7 · `agac retry` and its options.** You can choose the records that `agac retry` sends
> again (all failed and exhausted ones, from one action, one record, every pass with `--all`), see
> the plan first with `--dry-run`, and keep a record out with `--filter`.
>
> **Why this section:** after the run of Experiment 10.1, one ticket has no category. A person
> should repair it without paying again for the 23 answers that exist.

We put back the rate-limit scenario and the run of Experiment 10.1, so the store again holds 23
answers and the exhausted ticket.

```python cell
here.rate_limit_scenario(triage)
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=3, show=False)
agac("retry", "--help", cwd=triage, expect=0)
```

+++
How to read the options, in four groups:

* **What to retry:** with no option, the failed and exhausted records from the earliest action that
  holds one. `--from ACTION` starts at another action; `--record ID` takes one record (with
  `--from`); `--all` repeats the retry while a pass closes a failure (`--max-passes N` stops it).
* **Look first:** `--dry-run` prints the plan and changes nothing.
* **Keep a record out:** `--filter ACTION:RECORD_ID --reason TEXT` marks the record `filtered`, so
  no retry selects it again.
* **Where and how:** `--sandbox` and `--scenario` as for `agac run`; `--abandon-in-flight` for a
  batch that was not collected (notebook 13); `--label` names the run for `agac traces`.

⚠️ **Docs and code disagree.** The help text of `--label` says "Each pass of `--wait` carries it",
but `agac retry` has no `--wait`. This failure is the result we want:

```python cell
wrong = agac("retry", "-w", "triage", "--sandbox", "--wait", cwd=triage, expect=2, tail=1)
seen[2] = "agac retry --wait: no such option (usage error)"
```

+++
#### 🧪 Experiment 10.4 · The plan, then the retry
- **What we test:** which records `agac retry` sends, and whether the same faults hit them again.
- **What we do:** `--dry-run`, then `agac retry` with the same scenario (no `--scenario happy`).
- **What to look at:** the plan, the attempt numbers in the event log, the exit code.

```python cell
plan = agac("retry", "-w", "triage", "--sandbox", "--dry-run", cwd=triage, expect=0, show=False)
here.excerpt(plan, "From action", "Records to retry", "exhausted", "Dry run")
```

+++
> **🤔 Predict first:** the scenario has no `heal_on_attempt`: every attempt can fail. The record
> already failed attempts 1 to 3. Can `agac retry` give it an answer?

```python cell
agac("retry", "-w", "triage", "--sandbox", cwd=triage, expect=0, tail=4)
seen[0] = "agac retry: no failed record left (10.4)"
for record, attempt, kind in here.failed_attempts(triage):
    print(f"attempt {attempt} of record {record[:8]} failed with {kind}")
check("records with an answer after the retry", store.dispositions(triage)["classify"]["success"], 24)
```

+++
**What it means:** the plan named 1 record, the exhausted one. The retry continued the attempt
count of that record: attempt 4 failed, attempt 5 succeeded (the `retry:` block applies inside
`agac retry` too). The other 23 records were not sent.

**Consequence:** you can run `agac retry` when the provider is calm again, without a new scenario
or a new run. Each retry is a later attempt, so the mock may give another answer than the first
attempt would have given.

### Keep a record out: `--filter`

Some records fail on every try, for example a ticket that is too long for the model. `--filter`
marks such a record `filtered`, with your reason, so `agac retry` stops selecting it. We try it on
a copy that still holds the exhausted record:

```python cell
kept_out = work / "kept_out"
shutil.copytree(work / "triage", kept_out)
here.rate_limit_scenario(kept_out)
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=kept_out, expect=3, show=False)
filtered = agac("retry", "-w", "triage", "--sandbox", "--filter", f"classify:{exhausted_id}",
                 "--reason", "the team answers it by hand", cwd=kept_out, expect=0, show=False)
here.excerpt(filtered, "Filtered", "classify /")
here.excerpt(agac("retry", "-w", "triage", "--sandbox", "--dry-run", cwd=kept_out, expect=0, show=False), "Nothing")
check("filtered records", store.dispositions(kept_out)["classify"]["filtered"], 1)
```

+++
The record now counts as `filtered` (as a guard would filter it), and a dry run finds nothing to
retry. The docs add that `agac run --fresh` answers it again: the filter lasts until the action is
reset.

#### 🧪 Experiment 10.5 · One retry, or retry until nothing changes
- **What we test:** a workflow with failures at two actions, and records that reach a third
  action only after the retry.
- **What we do:** the three-action project of notebook 04 (`classify`, `summarize`,
  `draft_reply`), with faults that stop at the second attempt (`heal_on_attempt: 2`) on every
  action. Then `agac retry` on one copy, and `agac retry --all` on another.
- **What to look at:** the failures left, and the exit codes.

```python cell
flow_project = running_example.stage("data_flow", work / "two_actions")
write_yaml(flow_project, "sandbox.yml", """
seed: 7
defaults:                         # every LLM action
  errors: {rate: 0.25, kinds: [rate_limit], heal_on_attempt: 2}   # the second attempt passes
""")
agac("run", "-w", "triage", "--sandbox", cwd=flow_project, expect=3, show=False)
table([[a, c["success"], c["failed"], c["unprocessed"]] for a, c in store.dispositions(flow_project).items()],
      headers=["action", "success", "failed", "unprocessed"], title="After the first run",
      read="unprocessed: draft_reply could not run these records, because an action it reads failed them.")
```

+++
`unprocessed` is the disposition of a record that an action did not run, because an upstream
action failed it. The dry run shows that a plain retry starts at one action and names the others:

```python cell
plan = agac("retry", "-w", "triage", "--sandbox", "--dry-run", cwd=flow_project, expect=0, show=False)
here.excerpt(plan, "From action", "Actions to re-run", "Records to retry", "Note:", "use --all")
_ = shutil.copytree(flow_project, work / "two_actions_all")
```

+++
> **🤔 Predict first:** every fault stops at the second attempt. Does one plain `agac retry`
> leave zero failures?

```python cell
once = agac("retry", "-w", "triage", "--sandbox", cwd=flow_project, expect=3, tail=3)
check("records the retry sent to draft_reply", once.find(r"draft_reply (\d+) records")[0], "19")
left = store.dispositions(flow_project)["draft_reply"]["failed"]
passes = agac("retry", "-w", "triage", "--sandbox", "--all", cwd=work / "two_actions_all", expect=0, show=False)
for line in passes.lines("Pass "):
    print(line)
check("failures left after one plain retry", left, 3)
```

+++
**What it means:** the plain retry started at `summarize` and ran the actions after it. It sent
19 records to `draft_reply`: its 3 failed records and the 16 `unprocessed` ones, which reached it
for the first time. A record at its second attempt cannot fail here (`heal_on_attempt: 2`), so the
3 new failures were first attempts. 3 failures were left (exit code 3). `--all` read the failures again after each pass: pass 1 left 3, pass 2
closed them (exit code 0).

**Consequence:** a retry can open new first attempts downstream. In a script or CI job, use
`--all` (with `--max-passes` as a limit), or run `agac retry` until the exit code is 0.

<details><summary>❓ Check: which command repairs only the record <code>3f9a…</code> at <code>summarize</code>, and the actions after it? (click)</summary>

`agac retry -w triage --from summarize --record 3f9a…`. `--record` needs `--from`. A plain
`agac retry` would also send every other failed record; `--all` refuses `--record`; `--filter`
sends nothing, it only keeps the record out.
</details>

+++
## 3. Stop a run that goes badly

> **📌 Ask G10 · `failure_limit`.** You can set a limit on the share of bad records of an action,
> say what the run does when an action is over it, and how to go on afterwards.
>
> **Why this section:** when 9 of 24 classifications fail, every later action works on a broken
> run, and its calls are paid for a run that you will repair anyway.

#### 🧪 Experiment 10.6 · The run goes on, then it stops
- **What we test:** what a run does after an action with 9 failed records of 24, without and
  with a `failure_limit`.
- **What we do:** the three-action project with the rate-limit scenario on `classify` (no
  `retry:`), once as it is and once with a `failure_limit` in `defaults:`.
- **What to look at:** the exit code, the status of `draft_reply`, the calls of each action.

This first run shows the problem: the run goes on.

```python cell
limit = running_example.stage("data_flow", work / "limit")
here.rate_limit_scenario(limit)
agac("run", "-w", "triage", "--sandbox", cwd=limit, expect=3, show=False)
calls_without = here.calls_per_action(limit)
print("calls per action without a limit:", calls_without)
```

+++
`draft_reply` answered the 15 records that `classify` answered: 15 calls for a run that will need
a retry anyway. Now the same run with a **failure limit**: a share of bad records above which the
run stops after the action.

```python cell
limit = running_example.stage("data_flow", work / "limit")
here.rate_limit_scenario(limit)
here.edit_workflow(limit, "  model_name: mock\n", """  model_name: mock
  failure_limit:
    max_share: 0.2            # stop when more than 20% of the checked records are bad
    min_records: 20           # only from 20 checked records on
""")
```

+++
This failure is the result we want: the run must stop.

```python cell
stopped = agac("run", "-w", "triage", "--sandbox", cwd=limit, expect=1, tail=4)
seen[1] = "agac run: stopped by the failure limit (10.6)"
calls_with = here.calls_per_action(limit)
agac("status", "-w", "triage", "--sandbox", cwd=limit, expect=0, tail=6)
```

+++
```python cell
table([[a, calls_without.get(a, 0), calls_with.get(a, 0)] for a in ["classify", "summarize", "draft_reply"]],
      headers=["action", "calls without a limit", "calls with the limit"], title="The same faults, with and without failure_limit",
      read="draft_reply did not run: the limit stopped the run after classify.")
check("draft_reply calls saved", calls_without["draft_reply"] - calls_with.get("draft_reply", 0), 15)
```

+++
**What it means:** the run counted the checked records of `classify` (the records it answered:
24), found 9 bad ones (37.5%, above 20%), and stopped before `draft_reply`. It kept the 15
answers. It exited with code 1, and the message names the command that repairs the records.
`summarize` ran because it is in the same step as `classify` (the two do not read each other).

The limit holds on the next run too. A plain `agac run` stops again, so you repair first:

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=limit, expect=1, show=False)
agac("retry", "-w", "triage", "--sandbox", "--from", "classify", "--scenario", "happy", cwd=limit, expect=0, tail=5)
```

+++
**Consequence:** `failure_limit` turns "many records failed" into a stop, before the expensive
actions run. Use the `--from` that the message names: a plain `agac retry` starts at the first
action with failures, which can be an action above the one that stopped. `count` can add
`failed_checks` (rule failures) to the bad dispositions.

<details><summary>❓ Check: an action has 10 checked records, and 5 failed. <code>failure_limit: {max_share: 0.2}</code>. Does the run stop? (click)</summary>

No. `min_records` is 20 by default, and the action has only 10 checked records, so the limit does
not apply. With `min_records: 5`, it would stop: 50% is above 20%. A small sample is a weak sign,
so the default waits for 20 records.
</details>

+++
## 4. Exit codes and the run lock

> **📌 Ask G11 · Exit codes and the run lock.** You can say what each exit code of `agac run` and
> `agac retry` means, which one a script should accept, and why agac refuses a second run of the
> same workflow.
>
> **Why this section:** a CI job or a cron job reads only the exit code. Two runs that write the
> same store at the same time would mix their records.

A **run lock** is a file lock that a command holds on `agent_io/store/<workflow>.db.lock` while it
runs. The operating system releases it when the command ends, however it ends.

#### 🧪 Experiment 10.7 · Two runs of one workflow at the same time
- **What we test:** what a second `agac run` does while the first one runs.
- **What we do:** a slow run (the scenario waits 250 ms before each answer) starts in the
  background; we read its status, then start a second run, and a real run.
- **What to look at:** the exit code and the message of the second run, and the first run's end.

This failure is the result we want: the second run must be refused.

```python cell
locked = running_example.stage("first_action", work / "locked")
write_yaml(locked, "sandbox.yml", "actions:\n  classify:\n    latency_ms: 250   # the mock waits before each answer\n")
first = here.start_in_background(locked, "run", "-w", "triage", "--sandbox")
print("agac status during the run:", store.status(locked)["actions"][0]["status"])
second = agac("run", "-w", "triage", "--sandbox", cwd=locked, expect=75, head=6)
seen[75] = "agac run: another run holds the run lock (10.7)"
real = agac("run", "-w", "triage", cwd=locked, expect=75, show=False)
print("a real run (no --sandbox) at the same time: exit code", real.code)
check("the first run was still running", first.poll() is None, True)
check("exit code of the first run", here.finish(first), 0)
```

+++
**What it means:** the second run stopped before it loaded anything, with exit code 75 and
`RunInProgressError` (the message names the pid that holds the lock). `agac status` worked during
the run: read commands take no lock. The first run finished normally.

**Consequence:** a scheduler that starts a run while the last one still runs gets 75 and can try
later. A real run of the same workflow got 75 too: a sandbox run and a real run share the lock,
although they write different stores.

### A rate limit fails a record; a quota stop stops the run

A provider can also answer that the account's money or quota is used up: HTTP 402, or a 429 with
the code `insufficient_quota` from OpenAI. That is a **quota stop**. No wait fixes it, and every
later request would get the same answer, so agac stops the whole run.

#### 🧪 Experiment 10.8 · Two errors, two outcomes
- **What we test:** what each error does to the run.
- **What we do:** the local server answers T-01 with HTTP 429 every time, and the first request for
  T-13 with HTTP 402. We run twice; the 402 does not come back.
- **What to look at:** the exit code, the disposition of T-01, the records with no outcome.

```python cell
quota = running_example.stage("first_action", work / "quota")
provider = here.Provider(rate_limited="Charged twice this month", quota_stop="Refund for unused seats")
server = StubModel(provider).start()
here.use_local_model(quota, server)
stop = agac("run", "-w", "triage", cwd=quota, expect=5, tail=2)
seen[5] = "agac run: the provider's quota is used up (10.8)"
agac("status", "-w", "triage", cwd=quota, expect=0, tail=3)
after_stop = store.dispositions(quota, sandbox=False)["classify"]
print({k: v for k, v in after_stop.items() if v})
```

+++
```python cell
before = sum(provider.requests.values())
agac("run", "-w", "triage", cwd=quota, expect=3, tail=2)
print("requests of the second run:", sum(provider.requests.values()) - before)
check("requests of the second run", sum(provider.requests.values()) - before, 15)
check("T-01 after the second run", here.ticket_state(quota, "T-01", sandbox=False), "failed")
server.stop()
```

+++
**What it means:** the 429 for T-01 cost only T-01 (after the client's three sends), and the run
went on to T-12. The 402 for T-13 stopped the run with exit code 5, and `classify` shows
`interrupted`. After the stop, the store holds the 11 answers and no other disposition: neither
T-01 nor the records from T-13 on are `failed`. The second run sent the 13 records with no answer:
T-01 (3 requests, still a 429) and T-13 to T-24 (12 requests), 15 in all. It ended with exit code 3,
because T-01 is now `failed`. After a quota stop, a plain `agac run` resumes; `agac retry` is not
needed.

Two more codes, then the whole table. `on_exhausted: raise` fails the action when a record is
exhausted, and an action in `run_mode: batch` (notebook 13) pauses the run after it sends its batch:

```python cell
raised = running_example.stage("first_action", work / "raised")
here.rate_limit_scenario(raised)
here.edit_workflow(raised, "  model_name: mock\n", "  model_name: mock\n  retry: {max_attempts: 3, on_exhausted: raise}\n", show=False)
agac("run", "-w", "triage", "--sandbox", cwd=raised, expect=1, tail=3)
batch = running_example.stage("first_action", work / "batch")
here.edit_workflow(batch, "  model_name: mock\n", "  model_name: mock\n  run_mode: batch\n", show=False)
agac("run", "-w", "triage", "--sandbox", cwd=batch, expect=4, tail=3)
seen[4] = "agac run: a batch is open (run again or --wait)"
```

+++
```python cell
meaning = {0: "every record succeeded", 1: "an action failed, or a failure limit stopped the run",
           2: "the command line is wrong; nothing ran", 3: "the run finished; some records are failed or exhausted",
           4: "paused: a batch is open, or the run stopped early", 5: "the provider's quota or credit is used up",
           75: "another command of this workflow holds the run lock", 130: "you pressed Ctrl+C"}
table([[code, text, seen.get(code, "Not tested here")] for code, text in meaning.items()],
      headers=["exit code", "meaning", "seen in this notebook"], title="The exit codes of agac run and agac retry",
      read="A script should treat 0 as done, 3 and 4 as 'run agac retry or run again', 5 and 75 as 'wait and run again', 1 and 2 as errors.")
check("exit codes seen in this notebook", sorted(seen), [0, 1, 2, 3, 4, 5, 75])
```

+++
**Not tested here:** exit code 130 needs Ctrl+C in a terminal. The help text of `agac retry`
lists 0, 1, 3, 4 and 5; 2 and 75 come from the command line and the lock.

<details><summary>❓ Check: a nightly job runs <code>set -e; agac run -w triage</code>. Which exit codes stop the job although nothing is broken? (click)</summary>

**4** (a batch was submitted: run again later or use `--wait`), **75** (the last night's run still
holds the lock: try again later) and **5** (add credits, then run again). `set -e` stops on every
code that is not 0. **3** is a real outcome (failed records), and a job may accept it and run
`agac retry`. **1** and **2** are errors to look at.
</details>

> **🎤 Say it in the interview**
> - **The problem:** a scheduler must know if a run is done, partly done, waiting or broken, and
>   two overlapping runs must not write one store at the same time.
> - **Why it happened:** an LLM run has more outcomes than "worked or crashed": some records fail,
>   batches wait at the provider, quotas run out.
> - **How agac solves it:** one exit code per outcome: 0 done, 3 failed records, 4 paused, 5 quota
>   stop, 1 failed or stopped by `failure_limit`, 2 usage, 75 locked. A run holds an OS file lock,
>   so a second run of the workflow exits 75 before it loads anything, and the lock never stays
>   behind a killed run.
> - **The limits I must admit:** exit code 0 does not mean the answers are good: records that fail
>   their rule checks (`failed_checks`) do not change it (notebook 12 shows it). A script must
>   accept 3, 4, 5 and 75 on purpose, or it treats normal states as crashes.

+++
## Key points

1. `retry:` sends the same request again after a transient error (rate limit, timeout, server
   error), with backoff, up to `max_attempts`; then the record is `exhausted`. Broken answers
   (`parse_error`) are left to `expect:` repair. Retry is off until the block exists, and the vendor
   client's own sends multiply with it (9 requests for one record).
2. `agac retry` sends only the failed and exhausted records, and continues their attempt count.
   `--dry-run` shows the plan, `--from` and `--record` narrow it, `--all` repeats it while a pass
   closes a failure, and `--filter` keeps a record out.
3. `failure_limit` stops the run after an action whose share of bad records is too high (exit code
   1), so the later actions do not spend; repair with `agac retry --from <action>`.
4. Exit codes: 0 done, 1 failed or stopped, 2 usage, 3 failed records, 4 paused, 5 quota stop, 75
   locked. A run lock lets one command of a workflow write its store at a time.

+++
## 🧠 Test yourself

1. A workflow has no `retry:` block. A rate limit hits T-07. What is its disposition after the run?
2. What is the difference between `failed` and `exhausted`?
3. Which three error kinds does `retry:` send again?
4. A record failed attempts 1 to 3. You run `agac retry` with the same scenario. Which attempt
   number does the mock see?
5. Why did one plain `agac retry` leave 3 failures in Experiment 10.5?
6. A `failure_limit` stopped the run after `classify`. Which command continues the run?
7. A run gets HTTP 402. What is the exit code, and what must you do?
8. Why does `agac status` work while a run holds the lock?

<details><summary>Answers</summary>

1. `failed`, after one attempt: without the block, agac sends nothing again.
2. `failed`: an attempt failed and nothing sent it again (or the answer was broken). `exhausted`: a
   transient error on every attempt of a `retry:` block, with no attempt left.
3. `rate_limit`, `timeout` and `server_error`.
4. Attempt 4: a retry continues the count in the sandbox store.
5. The retry sent records to `draft_reply` for the first time, and 3 of those first attempts
   failed. `--all` repeats the retry until no pass closes a failure.
6. `agac retry -w triage --from classify` (the command the message names); a plain run stops again.
7. Exit code 5: add credits, then run again with a plain `agac run`; it resumes.
8. Read commands take no lock; only commands that write the store (run, retry, clean, sandbox
   check, export) take it.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
