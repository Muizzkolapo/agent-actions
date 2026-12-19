# 14 · Versions and voting

**Time:** about 45 minutes. **You need:** notebooks 04 (data flow between actions) and 07
(expectations).

**Questions this notebook answers:**

1. An action reads two upstream actions. Which records meet, and what happens when one of them
   filters, fails or splits a record?
2. How do you run one action several times on the same record, and read all the answers in the
   next action?
3. Why take the vote in a tool (code), and when does a vote not help?
4. How do you check an answer with a model that cannot simply agree with it?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb14 as here
work = fresh_workspace("14_versions_voting")
gold = running_example.gold()
```

+++
**🔁 Review first** (notebooks 11–13):

1. You edit the prompt of `summarize` and run `agac run` again. What does agac answer again?
2. What does `agac sandbox check` compare?
3. `agac run` starts a batch and the batch is not finished. Which exit code does the run return?

<details><summary>Answer</summary>

1. Nothing. agac warns that `summarize` was edited since it completed and prints `already
   complete`. You name the rerun: `agac run -w triage --rerun summarize` answers every record of
   `summarize` again, and the actions below it.
2. The outcome of a sandbox run (the exit code, the scenario counts, the status and the record
   counts of each action) with the expected values in `sandbox_expected.yml`.
3. Exit code 4: the run is paused while a batch is open.
</details>

+++
## 1. Fan-in: one record from several branches

> **📌 Ask B7 · Fan-in and its pairing rules.** You can explain how agac joins the records of
> two or more upstream actions into one record for the action that depends on all of them, and
> say what that action gets when one upstream action filters, fails or splits a record.
>
> **Why this section:** `draft_reply` already reads `classify` and `summarize`, and a vote reads
> three answers in the same way. You must know which records meet, and which do not.

We start from the ticket project as notebook 04 left it. Read `dependencies:` of `draft_reply`:

```python cell
project = running_example.stage("data_flow", work / "triage")
show_file(project / here.WORKFLOW_FILE, root=project, lines=(32, 39))
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, tail=9)
```

+++
`classify` and `summarize` both read the input and not each other. Each is a branch of the graph:
a path of actions from the input to a later action (notebook 05 uses the word for the paths of a
router). As notebook 04 showed, an action that lists two or more upstream actions in
`dependencies:` is a fan-in: for each input record, agac joins the records of every branch into
one record, and the action runs once on it. This section shows which records it joins.

+++
The line `Merging 2 input sources: ['classify', 'summarize']` is the fan-in. Which records does
agac join? Each record carries its source record: the input record it came from, named by its
`source_guid` (notebook 03). We check that each record of `draft_reply` holds the answers made for
its own ticket:

```python cell
by_guid = {r["source_guid"]: r["content"] for r in store.records(project, "classify")}
merged = store.records(project, "draft_reply")
same = sum(r["content"]["classify"] == by_guid[r["source_guid"]]["classify"] for r in merged)
print(sorted(merged[0]["content"]), "|", same, "of", len(merged), "records hold their own ticket's classify answer")
check("draft_reply records paired by source record", same, 24)
```

+++
```python cell hidden
here.fan_in_diagram();
```

+++
How to read the diagram: grey is the input, blue boxes are LLM actions, and the yellow box is the
decision agac makes before `draft_reply` runs. Each arrow from a branch carries that branch's
records; the yellow box joins the records with the same source record. The rule that decides
which records meet is the **pairing** rule: records pair by their source record, never by their
place in a file. It is like a SQL join on `source_guid`.

#### 🧪 Experiment 14.1 · A branch filters or fails some records
- **What we test:** what `draft_reply` gets when one branch does not give a record for every ticket.
- **What we do:** two copies of the project. In one, a guard on `summarize` filters the tickets of
  the free plan. In the other, a scenario makes one `summarize` call in four fail.
- **What to look at:** the dispositions of `draft_reply`, and the reason on its records.

A guard is a condition that agac tests before an action runs on a record; with
`on_false: filter`, a record that fails it leaves the workflow (notebook 05).

> **🤔 Predict first:** `summarize` filters 9 tickets. Does `draft_reply` write 24 replies with an
> empty summary, 15 replies, or fail? Write your guess before you run the next cell.

```python cell
filtered = here.pairing_case(work / "filtered", "filter")
run_filtered = agac("run", "-w", "triage", "--sandbox", cwd=filtered, expect=0, show=False)
for line in run_filtered.find(r"Records may arrive at 'draft_reply' via alternate dependency 'classify' with 'summarize' "
                              r"namespace as null|Guard pre-filter for 'summarize': \d+ passed, \d+ skipped, \d+ filtered|"
                              r"draft_reply: dropped \d+ record\(s\) filtered by an upstream guard"):
    print(line)
```

+++
This failure is the result we want: we want to see where a failed record goes.

```python cell
failed = here.pairing_case(work / "failed", "fail")
agac("run", "-w", "triage", "--sandbox", cwd=failed, expect=3, tail=4)
rows = []
for case, folder in [("guard filter on summarize", filtered), ("summarize calls fail", failed)]:
    d = store.dispositions(folder)
    rows.append([case, d["summarize"]["success"], d["summarize"]["filtered"], d["summarize"]["failed"],
                 d["draft_reply"]["success"], d["draft_reply"]["unprocessed"]])
table(rows, headers=["case", "summarize success", "filtered", "failed", "draft_reply success", "draft_reply unprocessed"],
      title="What the fan-in got", read="Compare the last two columns: a filtered record never reaches draft_reply; a failed one reaches it as unprocessed.")
```

+++
One record of `draft_reply` in the second copy, with the reason agac stored:

```python cell
waiting = next(r for r in store.records(failed, "draft_reply") if r["_state"] != "processed")
show_json({k: waiting[k] for k in ["_state", "_tombstone_reason", "metadata"]}, title="A record whose summarize call failed")
check("unprocessed records at draft_reply", store.dispositions(failed)["draft_reply"]["unprocessed"],
      store.dispositions(failed)["summarize"]["failed"])
```

+++
**What it means:**

* A record that a guard **filtered** in one branch does not reach the fan-in: agac drops it before
  the join ("filter is authoritative"). `draft_reply` wrote 15 replies, not 24 with an empty summary.
* A record that **failed** in one branch reaches the fan-in as a marker: its state is
  `cascade_skipped`, its disposition `unprocessed`, and its metadata names the branch
  (`upstream_action: summarize`) and the cause. `draft_reply` did not call the model for it.

Now the rate limit is over. `agac retry` answers the failed `summarize` records, and the fan-in
joins them:

```python cell
agac("retry", "-w", "triage", "--sandbox", "--scenario", "happy", cwd=failed, expect=0, tail=3)
check("draft_reply records with an answer after the retry", store.dispositions(failed)["draft_reply"]["success"], 24)
```

+++
**Consequence:** a failure in one branch costs only the records it touched, and a retry of that
branch completes the fan-in. A filter is final: if `draft_reply` must answer every ticket, the
guard belongs on `draft_reply` itself, or must use `on_false: skip`, which lets the record go on
with an empty `summarize` namespace that the prompt must then handle (notebook 05 compares the two).

⚠️ **Docs and code disagree.** The pre-flight warning of the first copy (the first line printed in
Experiment 14.1) says that records "may arrive at 'draft_reply' via alternate dependency 'classify'
with 'summarize' namespace as null". In v5.1.0 they do not arrive: the run dropped the 9 filtered
records before the join (`workflow/runner_file_processing.py`, `_process_stored_entry`).

#### 🧪 Experiment 14.2 · A branch that splits a record
- **What we test:** the pairing when a branch gives several records for one ticket.
- **What we do:** a tool action `sentences` returns one record for each sentence of the body (a
  **split**). `tag_sentence` reads `classify` and `sentences`. Then a second branch splits the same
  tickets into the words of the subject, and `tag_sentence` reads it too.
- **What to look at:** how many records `tag_sentence` writes, and what agac does with two splits.

A tool action runs a Python function instead of a model (notebook 06). This one returns a list:

```python cell
split = here.pairing_case(work / "split", "split")
show_file(split / "tools/split.py", root=split, lines=(4, 8))
agac("run", "-w", "triage", "--sandbox", cwd=split, expect=0, show=False)
d = store.dispositions(split)
print("sentences: records stored", d["sentences"]["records"], "| tag_sentence: records stored", d["tag_sentence"]["records"])
check("one tag_sentence record per sentence", d["tag_sentence"]["records"], d["sentences"]["records"])
t01 = next(t for t in running_example.tickets() if t["id"] == "T-01")
print("T-01:", sum(r["content"]["source"]["id"] == "T-01" for r in store.records(split, "sentences")), "sentence records;",
      len(t01["subject"].split()), "words in its subject:", repr(t01["subject"]))
```

+++
`sentences` stored 40 records for 24 tickets, and `tag_sentence` ran once for each sentence:
each sentence record paired with the one `classify` record of its ticket. Now a second split:

> **🤔 Predict first:** `sentences` splits T-01 into two records, and a branch `subject_words` will
> split its subject into four (printed above). How many records should `tag_sentence` write for T-01?

This failure is the result we want: agac refuses to guess.

```python cell
here.add_second_split(split)
two = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=split, expect=1, show=False)
print(two.find(r"Branches \['sentences', 'subject_words'\] of a fan-in hold records split from one source record")[0])
print(two.find(r"Split the source once, in an action upstream of every branch[^;]+;")[0])
```

+++
**What it means:** two sentences and four words have no natural pairing: 8 records (each sentence
with each word) would repeat each sentence four times, and a pairing by position would drop two
words. agac fails the action `tag_sentence` (exit
code 1) and says how to fix the design: split once, upstream of both branches; or let one branch
split; or gather a split back into one record per ticket.

```python cell
table([["each branch gives one record per ticket", "one merged record per ticket", "24"],
       ["a guard filters a record in one branch", "the record is dropped", f"{store.dispositions(filtered)['draft_reply']['success']}"],
       ["a branch fails a record", "unprocessed (reason upstream_unprocessed); retry fills it", "24 after retry"],
       ["one branch splits a record", "one merged record per split record", f"{d['tag_sentence']['records']}"],
       ["two branches split the same record", "the action fails, exit code 1", "0"]],
      headers=["the branches", "what the fan-in action runs on", "records here"], title="The pairing rules, as run in this section",
      read="Each row is one case from this section; the last column is what the action wrote.")
```

+++
<details><summary>❓ Check: <code>draft_reply</code> reads <code>classify</code> and <code>summarize</code>. <code>classify</code> fails 3 records. What happens to those 3 tickets at <code>draft_reply</code>? (click)</summary>

a) `draft_reply` answers them with an empty `classify` namespace. b) They are dropped, as with a
filter. c) They are stored as `unprocessed`, and a retry of `classify` lets `draft_reply` answer them.

**c** is right: a failure leaves a marker (`cascade_skipped`, reason `upstream_unprocessed`), so
the record is not lost. **a** is wrong: agac does not send a half-empty record to the model.
**b** describes a guard `filter`, which is a decision; a failure is not a decision.
</details>

> **🎤 Say it in the interview**
> - **The problem:** an action that reads two upstream actions must get, for each ticket, the
>   two answers about that ticket, even when one branch drops, fails or splits records.
> - **Why it happened:** branches run apart; their outputs are separate lists that can differ in
>   length and order.
> - **How agac solves it:** a fan-in pairs records by their source record (`source_guid`). A
>   filtered record is dropped, a failed one waits as `unprocessed` for a retry, and one split
>   pairs each part with the other branches' record. Two splits of one ticket fail the action.
> - **The limits I must admit:** two branches cannot both split the same record; the design
>   must split once, upstream. And a pre-flight warning in v5.1.0 still describes the filter
>   case wrongly.

+++
## 2. Versions: one action, several answers

> **📌 Ask D2 · Versions and `version_consumption: merge`.** You can run one action several times
> on each record with `versions:`, give each instance its own setting (here its own model), and
> read all the answers in the next action with `version_consumption: merge`.
>
> **Why this section:** one model call gives one opinion. A wrong category has nothing to be
> compared with, so nothing warns us.

The mock's categories do not follow the tickets (notebook 02). To see a vote help, we need answers
that do. `here.stand_in` is a set of stand-in models behind `StubModel`, the local model server of
notebook 01. **Assumption:** each stand-in voter is right on every ticket except three mistakes of
its own, and all three make the same two mistakes. We decide these mistakes, so the gain you see
is the gain for errors of exactly this shape.

First, the problem: one `classify` call per ticket, on the model `voter-1`. This failure is the
result we want: it shows what one opinion costs.

```python cell
table([[m, ", ".join(f"{t}→{c}" for t, c in mistakes.items()), ", ".join(here.SHARED_MISTAKES)]
       for m, mistakes in here.OWN_MISTAKES.items()], headers=["model", "its own mistakes", "shared mistakes"],
      title="The stand-in voters", read="T-05→technical: for T-05 this model answers technical. Every other answer is the correct label.")
server = StubModel(here.stand_in).start()
voting = running_example.stage("data_flow", work / "voting")
here.use_local_models(voting, server)
here.edit_workflow(voting, "    schema: classify\n", "    schema: classify\n    model_vendor: local\n    model_name: voter-1\n")
agac("run", "-w", "triage", cwd=voting, expect=0, show=False)
one, one_wrong = here.accuracy(store.answers(voting, "classify", "category", sandbox=False), gold)
print(one, "of 24 categories are correct. Wrong:", one_wrong)
```

+++
T-09 ("Cancel my subscription") is a billing ticket; `voter-1` answered `account`. The cause is
the model's own mistake, and nothing in the run shows it: the answer fits the schema, so the
record succeeded like the 23 others.

A **version action** runs one action several times on each record, as separate instances. You
add `versions:`; `range: [1, 3]` makes the instances `classify_1`, `classify_2` and `classify_3`.
In the action's settings, `{{ i }}` is the number of the instance, so each one can use its own
model:

#### 🧪 Experiment 14.3 · Versions rename the action
- **What we test:** what changes for the actions that read `classify` when it gets `versions:`.
- **What we do:** add `versions: range: [1, 3]` and `model_name: "voter-{{ i }}"`, then check the
  workflow; then add a tool action `vote` that reads the three instances.
- **What to look at:** the names agac reports, and the two messages.

This failure is the result we want.

```python cell
here.edit_workflow(voting, "    model_name: voter-1\n", '    model_name: "voter-{{ i }}"   # voter-1, voter-2, voter-3\n'
                   "    versions:\n      range: [1, 3]\n")
renamed = agac("inspect", "-w", "triage", cwd=voting, expect=1, show=False)
print(renamed.find(r"Referenced action 'classify' does not exist in workflow")[0])
print(renamed.find(r"Did you mean 'classify_1' or 'classify_2' or 'classify_3'\?")[0])
```

+++
**What it means:** after `versions:`, no action is named `classify`; there are three, each with its
own namespace. `draft_reply` must read one answer per ticket, so we add a tool action `vote` that
reads the three and keeps the majority. The tool is code:

```python cell
write_files(voting, {"schema/triage/vote.yml": here.VOTE_SCHEMA, "tools/vote.py": '''
from collections import Counter
from agent_actions import udf_tool

@udf_tool()
def majority_vote(data):
    votes = [v for v in (data.get(f"classify_{i}") for i in (1, 2, 3)) if v]   # skip a version with no answer
    category, agree = Counter(v["category"] for v in votes).most_common(1)[0]
    urgency = Counter(v["urgency"] for v in votes).most_common(1)[0][0]
    return {"category": category, "urgency": urgency, "agree": agree}
'''})
```

+++
We add `vote` and make `draft_reply` read it. First without `version_consumption:`, to see what
that key does. We test the wiring in the sandbox, so no stand-in model is called. This failure is
the result we want, but it comes late: pre-flight accepts the workflow.

```python cell
here.edit_workflow(voting, "  - name: draft_reply\n", "  - name: vote\n    intent: \"Keep the majority answer of the three classify versions\"\n"
                   "    kind: tool\n    impl: majority_vote\n    dependencies: [classify]\n    schema: vote\n"
                   "    context_scope:\n      observe: [classify.*]\n\n  - name: draft_reply\n")
here.read_vote_in_draft(voting)
late = agac("run", "-w", "triage", "--sandbox", cwd=voting, expect=1, show=False)
print(late.find(r"Action 'vote': Input source directories not found: \[\"'classify'")[0])
```

+++
`dependencies: [classify]` names no action, so `vote` looks for the output folder of `classify` and
finds none. **Version consumption** is the key that says "`classify` means its versions". We add
it and run on the stand-in models; `--fresh` clears the results of the one-model run first
(notebook 11), so `draft_reply` answers again from the vote:

```python cell
here.edit_workflow(voting, "    dependencies: [classify]\n", "    dependencies: [classify]\n"
                   "    version_consumption:\n      source: classify\n      pattern: merge   # one record holds every version\n")
single_calls = server.count()
agac("run", "-w", "triage", "--fresh", cwd=voting, expect=0, tail=12)
version_calls = {m: server.count(m) - (single_calls if m == "voter-1" else 0) for m in ["voter-1", "voter-2", "voter-3"]}
```

+++
`Step 1/3` ran the three instances and `summarize` together: the versions have the same
dependencies, so they are in the same level of the graph and run in parallel. `vote` ran once per
ticket on a **merged record**: one record that holds every version's answer under its own name.
`agac inspect action` shows it as `merge of 3`:

```python cell
agac("inspect", "action", "-w", "triage", "vote", cwd=voting, expect=0, head=12)
t09 = next(r for r in store.records(voting, "vote", sandbox=False) if r["content"]["source"]["id"] == "T-09")
show_json({k: t09["content"][k] for k in ["classify_1", "classify_2", "classify_3", "vote"]}, title="The merged record of T-09")
```

+++
```python cell hidden
here.vote_diagram();
```

+++
How to read the diagram: the three blue boxes on the left are the instances of one versioned
action; each calls its own model. The green box is the tool action `vote`: Python code, no model.
An arrow means "the next action reads this one's records". `summarize` is a branch beside the
versions, so `draft_reply` is a fan-in of `vote` and `summarize`, paired by source record as in
section 1.

#### 🧪 Experiment 14.4 · Do the versions answer differently in the sandbox?
- **What we test:** whether the mock gives the three instances the same answer for the same ticket.
- **What we do:** run the same project with `--sandbox` (the mock replaces the stand-in models) and
  count how many tickets get the same category from all three.
- **What to look at:** the `agree` values of `vote`.

> **🤔 Predict first:** the three instances send the same rendered prompt for each ticket, and the
> mock's answer is the same for the same prompt text. Do all three agree on every ticket?

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=voting, expect=0, show=False)
agree = store.answers(voting, "vote", "agree")
counts = {n: sum(v == n for v in agree.values()) for n in (3, 2, 1)}
table([[n, counts[n]] for n in (3, 2, 1)], headers=["versions that agree", "tickets"], title="The mock's three versions",
      read="3: all three gave one category; 1: three different categories (a tie).")
```

+++
**What it means:** the instances disagree on most tickets. The mock seeds each answer with the
action name and the prompt text, and the action names differ (`classify_1`, `classify_2`,
`classify_3`) (`agent_actions/llm/providers/agac/client.py`, the comment at `seed_key`). So a
sandbox run tests the vote's wiring, including ties; its vote counts say nothing about quality.

**Consequence:** the tie (three different answers) needs a rule decided before you look at real
results. Here `vote` keeps the first answer and writes `agree: 1`; a guard could send those tickets
to a person (notebook 05).

#### 🧪 Experiment 14.5 · What the vote fixes, and what it cannot fix
- **What we test:** the categories of each voter and of the vote, against the correct labels.
- **What we do:** read the real run on the stand-in voters (the store without `--sandbox`).
- **What to look at:** the wrong tickets in each row, and the calls paid for.

> **🤔 Predict first:** each voter has 5 wrong tickets. How many does the vote have?

```python cell
rows = []
for action in ["classify_1", "classify_2", "classify_3", "vote"]:
    right, wrong = here.accuracy(store.answers(voting, action, "category", sandbox=False), gold)
    rows.append([action, right, ", ".join(wrong)])
table(rows, headers=["action", "correct of 24", "wrong tickets"], title="Three voters and their vote",
      read="Each voter's own mistakes disappear in the vote; the two shared mistakes stay.")
voted, voted_wrong = here.accuracy(store.answers(voting, "vote", "category", sandbox=False), gold)
check("tickets the vote gets wrong", voted_wrong, sorted(here.SHARED_MISTAKES))
t09_vote = store.answers(voting, "vote", "category", sandbox=False)["T-09"]
table([["one classify (voter-1)", "account", one, single_calls], ["vote of 3 versions", t09_vote, voted, sum(version_calls.values())]],
      headers=["", "T-09 (correct: billing)", "correct of 24", "classify calls"], title="Before and after, on T-09",
      read="The vote fixed T-09 and two other tickets; it cost three calls per ticket instead of one.")
print("calls per stand-in model in the versioned run:", version_calls)
```

+++
**What it means:** a mistake made by one voter is outvoted by the two others. A mistake that all
three share (T-16 and T-22) wins the vote with `agree: 3`: the vote is sure, and wrong. The vote
paid 72 classify calls for 24 tickets: 24 on each stand-in model.

**Consequence:** a vote helps against mistakes that differ between voters, not against a blind
spot they share. Three instances of the same model share most blind spots; different models, or
different prompts, make the mistakes differ (**Estimate:** how much depends on the models; measure
it with the `agree` counts on real runs).

#### 🧪 Experiment 14.6 · One instance fails some records
- **What we test:** what the vote gets when `classify_2` fails a few records and the others do not.
- **What we do:** in a copy of the project, a sandbox scenario rate-limits one `classify_2` call in
  four. Then we try `agac retry`, then `agac run --rerun classify_2`.
- **What to look at:** the exit codes, and what happens to `vote`.

> **🤔 Predict first:** in section 1, a failed record reached the fan-in as `unprocessed`, and the
> other records went on. Does `vote` do the same with a failed record of `classify_2`?

This failure is a problem, not a wanted result: a few failed records stop the whole merge.

```python cell
import shutil
broken = shutil.copytree(voting, work / "one_version_fails")
write_files(broken, {"sandbox.yml": "seed: 7\nactions:\n  classify_2:\n    errors: {rate: 0.25, kinds: [rate_limit]}\n"})
stuck = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=broken, expect=1, show=False)
print(stuck.find(r"Could not align versions for source record '[\w-]+': version 'classify_2' produced a record with no version_correlation_id")[0])
print("classify_2:", store.dispositions(broken)["classify_2"]["failed"], "failed | vote: records stored", store.dispositions(broken)["vote"]["records"])
```

+++
```python cell
refused = agac("retry", "-w", "triage", "--sandbox", "--scenario", "happy", cwd=broken, expect=1, show=False)
print(refused.find(r"1 action\(s\) hold no current answer for some of their records \(vote \(failed\)\)")[0])
again = agac("run", "-w", "triage", "--sandbox", "--scenario", "happy", cwd=broken, expect=1, show=False)
print("a plain agac run:", again.find(r"Could not align versions for source record")[0], "(again)")
agac("run", "-w", "triage", "--sandbox", "--scenario", "happy", "--rerun", "classify_2", cwd=broken, expect=0, tail=6)
check("vote records after --rerun classify_2", store.dispositions(broken)["vote"]["success"], 24)
```

+++
**What it means:** a failed record of one instance has no `version_correlation_id` (the id that
ties the three answers of one ticket together), so `vote` cannot group the answers and the whole
action fails: no ticket gets a vote. `agac retry` refuses, because `vote` holds no answer, and a
plain `agac run` fails at the same place again (`classify_2` counts as done). Only
`--rerun classify_2`, which answers all 24 records of that instance again, unblocks it.

⚠️ **Docs and code disagree.** `docs/reference/execution/versions.md` ("When the merge cannot read
its versions") says the next `agac run` or `agac retry` runs the merge again. In v5.1.0 the merge
runs again and fails again, and `agac retry` refuses. The comment "A voter that failed arrives as
None" in `examples/incident_triage/tools/incident_triage/aggregate_severity_votes.py` holds only
when the action has a `retry:` block, as the next cell shows.

A `retry:` block (notebook 10) on `classify` asks again inside the run. A record that still fails
after the last attempt ends `exhausted`, not `failed`, and keeps its id:

```python cell
here.edit_workflow(broken, "    versions:\n", "    retry: {enabled: true, max_attempts: 2}\n    versions:\n")
write_files(broken, {"sandbox.yml": "seed: 7\nactions:\n  classify_2:\n    errors: {rate: 0.6, kinds: [rate_limit]}\n"})
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=broken, expect=3, show=False)
d = store.dispositions(broken)
print("classify_2:", d["classify_2"]["success"], "success,", d["classify_2"]["exhausted"], "exhausted | vote:", d["vote"]["success"], "success")
```

+++
**Consequence:** give a versioned action a `retry:` block. Then a record that fails in one
instance reaches the vote with that instance empty (`{}`), and the vote tool must count only the
answers it got, as `majority_vote` does. Without the block, one failed record blocks every ticket.

+++
## 3. Why a vote in code

The `vote` action has no prompt and no model: a Python function counts the answers. The other way
is a fourth LLM action that reads the three answers and chooses. The decision:

#### 🧭 Decision D15 · Why versions for fan-out, and a vote in code?

| Option | What we gain | What it costs |
|---|---|---|
| Three actions written by hand (`classify_a`, `_b`, `_c`) | Each can differ in anything | Three copies of the same block drift apart; the next action names each one |
| One call that asks the model for three answers | One call, one price | The three answers are not independent: one context, one failure loses all three |
| **`versions:` on one action (agac)** | One block, N instances that run in parallel; `{{ i }}` gives each its own model or prompt | The action's name changes (Experiment 14.3); the instances cannot read each other; a merge needs an integer `range`; without a `retry:` block, one failed record stops the whole merge (Experiment 14.6) |
| A fourth LLM action that picks the answer | It can weigh the reasons of each answer | A paid call that can make its own mistake, and that you cannot test offline |
| **A vote in a tool action (agac)** | Free, the same result every time, testable with the sandbox; the rule (majority, tie) is written before you see results | It needs answers you can compare (an `enum`); it cannot judge free text |

**Choice:** versions, because one block gives N independent answers with names that a tool can
read; and a vote in code, because counting is something code does exactly, at no cost, with a rule
a reviewer can read. A model should not decide what code can decide (notebook 06).

**In production:** watch the share of tickets with `agree: 3`. **The sign that would make us
change:** the voters agree on almost every record, so the extra calls buy nothing; or the
mistakes the people find are the shared ones, so the vote needs a different model, not more
instances; or the answers are free text, so a judge (notebook 08) must compare them.

<details><summary>❓ Check: you add <code>versions: range: [1, 5]</code> to <code>summarize</code>. What else must you change? (click)</summary>

Every action that reads `summarize` must read the instances instead: a tool or a merge action with
`version_consumption: {source: summarize, pattern: merge}` that observes `summarize.*`, and the
actions below it read that action. Without it, pre-flight refuses a template that says
`{{ summarize.summary }}` (Experiment 14.3), and an action that only lists `summarize` in
`dependencies:` fails at run time because no folder `summarize` exists.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** one model call gives one opinion, and a wrong answer that fits the schema
>   passes without a sign. Here one voter got 5 of 24 tickets wrong.
> - **Why it happened:** nothing compared the answer with another answer.
> - **How agac solves it:** `versions:` runs one action as N instances, each with its own model;
>   `version_consumption: merge` gives the next action one record with every answer; a tool
>   counts the votes. The vote fixed each voter's own mistakes (22 of 24 correct).
> - **The limits I must admit:** N times the calls; ties need a rule; a mistake all voters share
>   wins the vote with full agreement; and in v5.1.0, without a `retry:` block, one failed record
>   of one instance stops the whole merge. The sandbox mock tests the wiring, not the gain.

+++
## 4. Blind verification

> **📌 Ask (notebook 14) · Blind verification.** You can check an answer with a second model that
> answers the same question without seeing the answer under test, or which version produced it,
> and compare the two answers in code.
>
> **Why this section:** T-16 and T-22 passed the vote with `agree: 3`. Only an opinion that does
> not come from the same blind spot can catch them, and only if it is not swayed by the answer.

A **checker** is an action that answers the same question again, so a tool can compare its answer
with the answer under test. **Blind verification** means the checker never sees the answer under
test, nor any field that reveals it (the votes, `agree`, the version names). The comparison is code.

**Assumption:** the stand-in `checker` is another model: it has one mistake of its own (T-07) and
not the voters' blind spot. When its prompt proposes a category, it agrees with it. Real models do
this often, not always; our stand-in does it always, to make the effect plain.

```python cell
here.add_checker(voting)
agac("run", "-w", "triage", cwd=voting, expect=0, tail=5)
blind = store.answers(voting, "confirm", "confirmed", sandbox=False)
blind_flagged = sorted(t for t, ok in blind.items() if not ok)
print("tickets where the vote and the blind checker disagree:", blind_flagged)
```

+++
```python cell hidden
here.blind_diagram();
```

+++
How to read the diagram: the checker (blue) and the vote (green) both read the ticket, and never
each other. The pink box is the comparison tool `confirm`: the only action that sees both answers.
The orange box is a person, who reads only the tickets where the two answers differ (notebook 19
shows human review).

#### 🧪 Experiment 14.7 · The checker that sees the answer
- **What we test:** what the check catches when the checker can read the answer under test.
- **What we do:** the checker depends on `vote` and its prompt starts with
  `Proposed category: {{ vote.category }}`; we answer `check_vote` again with `--rerun`.
- **What to look at:** the tickets where the two answers differ, before and after.

> **🤔 Predict first:** the checker now reads the vote's answer. How many of the two shared
> mistakes does the check still catch?

This result is a problem, not a wanted failure: the check passes everything.

```python cell
here.make_checker_leaky(voting)
agac("run", "-w", "triage", "--rerun", "check_vote", cwd=voting, expect=0, tail=4)
leaky = store.answers(voting, "confirm", "confirmed", sandbox=False)
leaky_flagged = sorted(t for t, ok in leaky.items() if not ok)
server.stop()
rows = [[name, ", ".join(flagged) or "(none)", len(set(flagged) & set(voted_wrong)), len(set(flagged) - set(voted_wrong))]
        for name, flagged in [("blind checker", blind_flagged), ("checker that sees the vote", leaky_flagged)]]
table(rows, headers=["checker", "tickets sent to a person", "vote mistakes caught (of 2)", "false alarms"],
      title="The same checker model, with and without the answer", read="A false alarm is a correct vote that the checker disputes.")
check("vote mistakes the blind checker caught", len(set(blind_flagged) & set(voted_wrong)), 2)
check("tickets the leaky checker disputed", leaky_flagged, [])
```

+++
**What it means:** blind, the checker caught both shared mistakes (T-16, T-22), at the price of one
false alarm (T-07, its own mistake): three tickets go to a person instead of 24. With the answer in
its prompt, the same model agreed every time, and the check caught nothing. Pre-flight accepted
both workflows: nothing in agac knows that `vote.category` should not reach the checker. The
`observe:` list is the only guard.

**Consequence:** keep the answer under test, and every field derived from it, out of the checker's
`observe:` list and prompt; give the checker a different model; let a tool compare. The skill
`agac-workflow-design` (`references/blind-verification.md`) adds two leaks to watch: a wildcard
such as `vote.*` in `observe`, and ids or an order in a list that reveal the reference.

<details><summary>❓ Check: which <code>observe</code> list keeps the checker blind? (click)</summary>

a) `[source.subject, source.body]` b) `[source.subject, source.body, vote.agree]`
c) `[source.subject, classify_1.category]` d) `[source.*, vote.*]`

**a** is right: only the ticket. **b** leaks: `agree: 3` tells the checker the voters were sure.
**c** leaks one voter's answer. **d** leaks everything of `vote` through the wildcard.
</details>

> **🎤 Say it in the interview**
> - **The problem:** all voters shared a blind spot, so the vote was sure and wrong on 2 tickets.
>   A checker that saw the answer agreed with it every time.
> - **Why it happened:** a model shown a proposed answer tends to agree; the check measured
>   agreement with itself.
> - **How agac solves it:** `context_scope.observe` decides exactly what the checker reads, so it
>   can answer from the ticket alone; a tool compares the two answers and sends only the
>   disagreements to a person.
> - **The limits I must admit:** agac does not detect a leak: pre-flight accepts a checker that
>   reads the answer. A checker with the same blind spot catches nothing. Agreement is evidence,
>   not proof.

+++
## Key points

1. A fan-in pairs the records of its branches by source record. A filtered record is dropped, a
   failed one waits as `unprocessed` until a retry, a split pairs each part with the other
   branches' record, and two splits of the same record fail the action.
2. `versions: range: [1, 3]` makes `classify_1`, `_2`, `_3`, each with its own `{{ i }}` (here its
   own model). The name `classify` disappears; `version_consumption: merge` gives the next action
   one record with every version's answer. Give the versioned action a `retry:` block: without
   it, one failed record of one instance stops the whole merge.
3. A vote in a tool is free, repeatable and testable. It fixed each voter's own mistakes (19 → 22
   of 24) for three times the calls, but not the mistakes all voters share.
4. A blind checker reads only the ticket, a tool compares, and a person reads the disagreements.
   The same checker that saw the answer agreed with all 24.

+++
## 🧠 Test yourself

1. Records of `classify` and `summarize` arrive in a different order. Can `draft_reply` pair a
   summary with the wrong ticket? Why?
2. A guard `filter` on one branch removes T-04. Does `draft_reply` answer T-04?
3. Why does agac fail an action whose two branches both split the same ticket?
4. What is the name of the second instance of `versions: range: [1, 3]` on `extract`?
5. A vote tool lists `dependencies: [classify]` but has no `version_consumption`. When does
   the mistake show?
6. Why do the mock's three versions answer differently, and what does a sandbox vote prove?
7. Your three voters agree on 98% of tickets. What does the vote buy, and what would you change?
8. Give two fields a blind checker must not observe.

<details><summary>Answers</summary>

1. No. A fan-in pairs records by their source record (`source_guid`), not by their order.
2. No. A filtered record is dropped before the join; `draft_reply` stores nothing for it.
3. The splits have no natural pairing (2 sentences × 4 words); agac refuses to guess and asks you
   to split once, upstream of both branches.
4. `extract_2`.
5. At run time: pre-flight accepts it, and `vote` fails with "Input source directories not found".
6. The mock seeds each answer with the action name and the prompt text, and each instance has its
   own name. A sandbox vote proves the wiring (merge, ties), not the quality.
7. Little: the extra calls rarely change an answer. Use one call, or make the voters differ (a
   different model or prompt) so their mistakes differ.
8. The answer under test (`vote.category`) and fields derived from it: `vote.agree`, a voter's
   answer (`classify_1.category`), or a wildcard such as `vote.*`.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
