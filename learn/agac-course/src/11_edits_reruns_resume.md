# 11 · Edits, reruns and resume

**Time:** about 40 minutes. **You need:** notebook 10.

**Questions this notebook answers:**

1. What happens to the stored answers when you edit a prompt or a model?
2. How do you answer again one action, or only some records, and see the count before you pay?
3. How do you start over, and what does `agac clean` delete?
4. How do you run a small part of a project, and what does a limit do to the stored results?

**🔁 Review first:**

1. What does `votes: 3` on an `llm_judge` rule do, and what does a tie give?
2. Where does `agac sandbox check` read the values it expects?
3. A record is `exhausted`. What does that mean, and which command repairs it?

<details><summary>Answers</summary>

1. The judge runs three times on the value, and the majority is the verdict. A tie fails: an even
   split never counts as a pass (notebook 08).
2. In `sandbox_expected.yml` at the project root (or `sandbox_expected.<workflow>.yml`), which
   states the exit code, the scenario counts and the counts of each action (notebook 09).
3. A `retry:` block sent the record on every attempt, and every attempt got a transient error.
   `agac retry` sends it again, and continues its attempt count (notebook 10).
</details>

```python cell
%run ../course_helpers/setup.py
import shutil
from course_helpers.extra import nb11 as here
work = fresh_workspace("11_edits_reruns_resume")
triage = running_example.stage("data_flow", work / "triage")
agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=0, tail=2)
first_calls = here.calls_per_action(triage)
print("calls of the first run:", first_calls)
```

+++
## 1. An edit re-runs nothing

> **📌 Ask G6 · An edit re-runs nothing; `--rerun`, `--where`, `--records`, `--dry-run`.** You can
> say what agac does with stored answers after you edit a prompt, a schema or a model, run one
> action again (and the actions that read it) with `--rerun`, answer again only the records that
> `--where` or `--records` select, and see their count first with `--dry-run`.
>
> **Why this section:** notebook 01 listed a problem of the plain script that it did not show: one
> step cannot run again alone. The team wants shorter replies, so only `draft_reply` must change.

The project is the one of notebook 04: `classify` and `summarize` read the ticket, and
`draft_reply` reads both. The first run answered 72 calls: 24 records at each of three actions.

#### 🧪 Experiment 11.1 · Edit the prompt of `draft_reply`, then run
- **What we test:** what a plain `agac run` does after a prompt edit.
- **What we do:** we change one sentence of the prompt `Draft_Reply` and run again.
- **What to look at:** the calls of the run, the reply of T-01, the log line about the edit.

> **🤔 Predict first:** make rebuilds a target when its source file changes. Does agac answer
> `draft_reply` again?

This result is a problem if you expected new replies:

```python cell
before = here.reply_of(triage, "T-01")
here.edit_prompt(triage, "Write the first reply to a support ticket.",
                 "Write a short, friendly first reply to a support ticket.")
edited = agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=0, show=False)
for line in edited.find(r"draft_reply was edited since it completed \([^)]*\)\)") + edited.lines("already complete"):
    print(line)
check("calls of the run after the edit", sum(here.new_calls(triage, first_calls).values()), 0)
check("the reply of T-01 did not change", here.reply_of(triage, "T-01"), before)
```

+++
**What it means:** agac saw the edit and said so, and it called nothing. The stored answers stand.
An **edit** is a change to what an action asks: its prompt, schema, guard, `context_scope`,
dependencies, model, generation settings or tool code. A change to how a request travels
(`retry`, `request_timeout`, `api_key`, prompt caching) is not an edit, and gives no warning.

**Consequence:** an edit costs nothing until you decide. The warning repeats on every run until
you answer the records again, so a mixed store does not stay silent.

+++
#### 🧪 Experiment 11.2 · `--rerun draft_reply`
- **What we test:** what a **rerun** does: a run that answers again every record of the actions
  you name, and of the actions that read them.
- **What we do:** `agac run --rerun draft_reply`.
- **What to look at:** the calls of each action, and the reply of T-01 before and after.

```python cell
calls_before = here.calls_per_action(triage)
agac("run", "-w", "triage", "--sandbox", "--rerun", "draft_reply", cwd=triage, expect=0, tail=5)
rerun_calls = here.new_calls(triage, calls_before)
table([[a, n] for a, n in rerun_calls.items()], headers=["action", "calls of the rerun"],
      title="--rerun draft_reply", read="Only the action that was named ran again.")
check("calls of draft_reply", rerun_calls["draft_reply"], 24)
```

+++
```python cell
table([["before the rerun", before], ["after the rerun", here.reply_of(triage, "T-01")]],
      headers=["T-01", "draft_reply.reply (mock text)"], title="One record, before and after",
      read="The mock's text changed because the prompt text changed; a real model would follow the new sentence.")
```

+++
**What it means:** `draft_reply` answered its 24 records again under the new prompt. `classify` and
`summarize` printed `already complete` and kept their answers: nothing they hold depends on
`draft_reply`. The mock's reply changed because its answer follows the prompt's text (the same
text gives the same answer); it says nothing about "short and friendly".

**Consequence:** one action ran again alone: the gap of the plain script is closed. The cost is
the 24 calls of the action you named, not the 72 of the workflow.

+++
#### 🧪 Experiment 11.3 · What runs downstream
- **What we test:** a rerun of an action that another action reads.
- **What we do:** we edit the prompt of `classify` and run `--rerun classify`.
- **What to look at:** which actions call the model.

> **🤔 Predict first:** `draft_reply` reads `classify` and `summarize`. Which actions run?

```python cell
here.edit_prompt(triage, "Read this support ticket and sort it.", "Read this support ticket carefully and sort it.")
calls_before = here.calls_per_action(triage)
agac("run", "-w", "triage", "--sandbox", "--rerun", "classify", cwd=triage, expect=0, show=False)
downstream = here.new_calls(triage, calls_before)
table([[a, n] for a, n in downstream.items()], headers=["action", "calls of the rerun"], title="--rerun classify",
      read="classify and the action that reads it ran; summarize, in another branch, did not.")
check("summarize calls", downstream["summarize"], 0)
```

+++
**What it means:** a rerun follows the graph down: `draft_reply` read the old categories, so it ran
again too. `summarize` is not below `classify`, so it kept its answers. The rule is the same as
`make`'s, but you start it by name.

#### 🧭 Decision D12 · Why does an edit re-run nothing, and why must a rerun be named?

| Option | What we gain | What it costs |
|---|---|---|
| Re-run every action whose config changed, and everything below it (like `make`) | The stored answers always match the files | A one-word prompt fix re-pays every record of the action and of each action below it; a model change in the middle of a long run re-pays what was done |
| Start over on any change (`--fresh` every time) | Nothing to remember | Every change costs the whole run |
| **An edit re-runs nothing and is reported; you name the rerun (`--rerun`, with `--where`, `--records`, `--dry-run`) (agac)** | No surprise spend: 0 calls after the edit (11.1); you choose the scope and see the count first; a model can change in the middle of a long run | The store can hold answers of two configs until you rerun; you must read the warning and act |

**Choice:** report the edit and wait for a named rerun, because only a person knows whether an edit
must apply to records already answered (a new policy) or only to new ones (a typo, a cheaper model
for the rest). Paid answers are never thrown away by accident.

**In production:** run the same command every night; a prompt change waits for an explicit
`--rerun` with a `--dry-run` count first. **The sign that would make us change it:** answers from
an old config reach users because nobody read the warning. Then make CI fail on the line
`was edited since it completed`, or rerun every edited action as part of the deploy.

+++
## 2. Answer again only some records

The new prompt matters only for some tickets. A **filtered rerun** answers again only the records
of one action that a condition (`--where`) or a list of ids (`--records`) selects, there and below.

#### 🧪 Experiment 11.4 · Look before you pay
- **What we test:** `--where` with `--dry-run`, then for real, then `--records`.
- **What we do:** select the records that `classify` (the mock) put in `billing`.
- **What to look at:** the count, the ids, and the calls.

```python cell
look = agac("run", "-w", "triage", "--sandbox", "--rerun", "draft_reply",
            "--where", 'classify.category == "billing"', "--dry-run", cwd=triage, expect=0, head=8)
billing_ids = [line for line in look.out.splitlines() if len(line) == 36 and line.count("-") == 4]
check("ids printed = records that match", str(len(billing_ids)), look.find(r"(\d+) of 24 record\(s\)")[0])
calls_before = here.calls_per_action(triage)
agac("run", "-w", "triage", "--sandbox", "--rerun", "draft_reply",
     "--where", 'classify.category == "billing"', cwd=triage, expect=0, tail=4)
check("calls of the filtered rerun", here.new_calls(triage, calls_before)["draft_reply"], len(billing_ids))
```

+++
The condition has the syntax of a guard (notebook 05). It reads the stored record of the action:
`source.*`, the fields of earlier actions and the action's own fields. `--records FILE` takes one
`source_guid` per line; `#` starts a comment:

```python cell
write_files(triage, {"two_tickets.txt": "# two tickets the team reviewed\n" + "\n".join(billing_ids[:2]) + "\n"})
calls_before = here.calls_per_action(triage)
agac("run", "-w", "triage", "--sandbox", "--rerun", "draft_reply", "--records", "two_tickets.txt",
     cwd=triage, expect=0, tail=3)
check("calls of the --records rerun", here.new_calls(triage, calls_before)["draft_reply"], 2)
```

+++
This failure is the result we want: a misspelled field selects nothing, and agac stops before it
spends anything.

```python cell
typo = agac("run", "-w", "triage", "--sandbox", "--rerun", "draft_reply",
            "--where", 'classify.categry == "billing"', "--dry-run", cwd=triage, expect=1, tail=1)
```

+++
**What it means:** the dry run printed the count and the ids and called nothing. The real run
answered only those records, and the rest kept their answers. A field that no record has stops the
command with exit code 1. A filtered rerun refuses `--fresh`, `--record-limit` and `--file-limit`
with exit code 2: it adds no new work.

**Consequence:** a review that finds 100 bad answers of 500 costs 100 calls, not 500. Use the dry
run in a script to print the cost before you pay it.

<details><summary>❓ Check: you changed the schema of <code>classify</code> and ran <code>agac run -w triage</code>. Which answers follow the new schema? (click)</summary>

Only records that `classify` had not answered yet. A schema change is an edit: the stored answers
stand, and the run prints `classify was edited since it completed (...)`. Run
`agac run -w triage --rerun classify` to answer every record of `classify`, and of `draft_reply`
below it, under the new schema.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** a prompt changes after 10,000 paid answers. Re-running everything wastes
>   money; re-running nothing leaves old answers.
> - **Why it happened:** a pipeline that rebuilds on every config change cannot tell a typo from a
>   new policy.
> - **How agac solves it:** an edit re-runs nothing and is reported on every run. `--rerun ACTION`
>   answers that action and everything below it again; `--where` or `--records` narrows it to some
>   records, and `--dry-run` prints the count first.
> - **The limits I must admit:** until the rerun, the store mixes answers of two configs, and only
>   a warning says so. The person must choose the scope; agac does not judge whether an edit
>   matters.

+++
## 3. Start over: `--fresh` and `agac clean`

> **📌 Ask G8 · `--fresh`, `agac clean` (and the staging trap).** You can start a workflow over
> with `--fresh`, say what `agac clean --target` and `--all` delete, and keep the input safe from
> `--all`.
>
> **Why this section:** sometimes every answer must come from one config, and sometimes disk space
> or a clean test needs the outputs gone. One of these commands also deletes the input.

`--fresh` clears the stored results, dispositions, traces, status and usage of the workflow (only
the sandbox output with `--sandbox`), then runs every action. The input stays.

```python cell
calls_before = here.calls_per_action(triage)
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, tail=2)
print("calls of the fresh run:", here.calls_per_action(triage))
check("calls counted after --fresh", sum(here.calls_per_action(triage).values()), 72)
```

+++
After `--fresh`, the usage counts only the fresh run: 72 calls, one per record and action.
`agac clean` deletes folders instead. Without a scope it deletes nothing and lists the choices:

```python cell
agac("clean", "-w", "triage", cwd=triage, expect=2, tail=6)
```

+++
#### 🧪 Experiment 11.5 · The staging trap
- **What we test:** what `agac clean --all` deletes.
- **What we do:** on a copy of the project, `agac clean --all -f` (`-f` skips the question), then
  a run.
- **What to look at:** the folders left under `agent_io/`, and the run.

> **🤔 Predict first:** "clean" sounds like "remove what agac generated". Is `tickets.json` still
> there afterwards?

This failure is a problem, not a wanted result: the input is gone.

```python cell
copy = work / "clean_copy"
shutil.copytree(triage, copy)
agac("clean", "-w", "triage", "--all", "-f", cwd=copy, expect=0, tail=1)
tree(copy / "agent_workflow/triage/agent_io")
gone = agac("run", "-w", "triage", "--sandbox", cwd=copy, expect=1, tail=3)
```

+++
**What it means:** `--all` removed `staging/` (the input), the store and the sandbox output.
Only the empty lock file stayed. The next run stopped with exit code 1: `Local data source folder
does not exist`. The help text says it ("removes everything including staging"), but the name
`clean` does not.

**Consequence:** never point `clean --all` at the only copy of your input. Use `--target` for
generated output, `--fresh` to start the results over, and keep the input where `clean` does not
look.

The input folder is the workflow's `data_source.folder`, read from `agent_io/`. It may be any
folder inside the project. We move the tickets to `input/` at the project root:

```python cell
safe = running_example.stage("data_flow", work / "safe_input")
shutil.move(safe / "agent_workflow/triage/agent_io/staging", safe / "input")
here.edit_workflow(safe, "    folder: ./staging\n", "    folder: ../../../input      # <project>/input, outside agent_io/\n")
agac("run", "-w", "triage", "--sandbox", cwd=safe, expect=0, tail=1)
agac("clean", "-w", "triage", "--all", "-f", cwd=safe, expect=0, tail=1)
agac("run", "-w", "triage", "--sandbox", cwd=safe, expect=0, tail=1)
```

+++
```python cell
table([["agac clean --target", "agent_io/target/ (generated output)", "no"],
       ["agac clean --all", "target, staging, the store, the sandbox output, local batch records", "yes, if it is in staging/"],
       ["agac run --fresh", "stored results, dispositions, traces, status, usage, event logs", "no"]],
      headers=["command", "what it removes", "removes the input?"], title="Three ways to start over",
      read="Only clean --all removes the input, and only when the input is in agent_io/staging/.")
```

+++
`data_source.folder` must stay inside the project; agac refuses a folder outside it. Version
control (git) keeps a second copy of a small input.

<details><summary>❓ Check: you want every answer of the workflow from today's config, and you want to keep the input. Which command? (click)</summary>

`agac run -w triage --fresh`. It clears the results and runs every action; the input stays. `agac
clean --all` would also delete `staging/`. `agac clean --target` deletes only generated output
files, and a plain run would keep the stored answers.
</details>

+++
## 4. Run a smaller project

> **📌 Ask G9 · Record and file limits.** You can run a cheap version of a workflow with
> `record_limit`, `file_limit`, `--record-limit`, `--file-limit`, `AGAC_RECORD_LIMIT` and
> `AGAC_FILE_LIMIT`, say what each one counts, and what a changed limit does to stored answers.
>
> **Why this section:** before a real run of 10,000 tickets, the team tries five. The limit must
> not cost more later.

A **record limit** keeps the first N records of each input file at each action. A **file limit**
stops each action after N input files. Each has a key (`record_limit`, `file_limit` in `defaults:`
or an action), a flag for one run, and an environment variable (the docs say that the flag wins
over the variable; not tested here).

#### 🧪 Experiment 11.6 · A limit, then the full run
- **What we test:** what a later run does with the answers of a limited run.
- **What we do:** `AGAC_RECORD_LIMIT=5`, then a run without it, then `--record-limit 3`.
- **What to look at:** the records `classify` processes, the calls in all, the records stored.

```python cell
small = running_example.stage("first_action", work / "small")
run(AGAC, "run", "-w", "triage", "--sandbox", cwd=small, env={"AGAC_RECORD_LIMIT": "5"}, expect=0,
    label="AGAC_RECORD_LIMIT=5 agac run -w triage --sandbox", tail=4)
limited = here.calls_per_action(small)["classify"]
```

+++
> **🤔 Predict first:** 5 records have answers. How many calls does the run without the limit make?

```python cell
full = agac("run", "-w", "triage", "--sandbox", cwd=small, expect=0, show=False)
for line in full.find(r"limit config changed for classify, resetting to pending") + full.lines("records in"):
    print(line.strip())
after_full = here.calls_per_action(small)["classify"]
check("calls in all, for 24 records", after_full, 29)
```

+++
**What it means:** the limited run answered 5 records. Without the limit, agac saw a changed limit,
reset `classify` and answered all 24 records, the first 5 again: 29 calls for 24 records. A limit
is part of what the action stored, so a new limit is new work.

This result is a problem if you thought a smaller limit is safe on a project that already ran:

```python cell
agac("run", "-w", "triage", "--sandbox", "--record-limit", "3", cwd=small, expect=0, tail=3)
check("records classify holds after --record-limit 3", here.records_stored(small), 3)
```

+++
**What it means:** the smaller limit ran `classify` again under it, and rewrote its output to 3
records: the 21 other answers left the store. The docs say it: on a workflow that already ran, a
limit "is not read-only".

**Consequence:** try a limit on a copy or a fresh project, not on the results you keep. Decide the
sample size before the run, because each change re-answers the action.

+++
#### 🧪 Experiment 11.7 · Per file, and per walk
- **What we test:** what the two limits count when the input has several files.
- **What we do:** the 24 tickets in 3 files of 8; one run with `--record-limit 2`, one with
  `--file-limit 1`.
- **What to look at:** the records `classify` stores.

> **🤔 Predict first:** `--record-limit 2` on 3 files: 2 records, or more?

```python cell
rows = []
for flag in [["--record-limit", "2"], ["--file-limit", "1"]]:
    parts = running_example.stage("first_action", work / "parts")
    files = here.split_staging(parts, 3)
    agac("run", "-w", "triage", "--sandbox", *flag, cwd=parts, expect=0, show=False)
    rows.append([" ".join(flag), len(files), here.records_stored(parts)])
table(rows, headers=["flag", "input files", "records classify stored"], title="Two limits, three files of 8 tickets",
      read="--record-limit counts records in each file; --file-limit counts files.")
check("records with --record-limit 2", rows[0][2], 6)
```

+++
**What it means:** `--record-limit 2` kept 2 records of each of the 3 files: 6. `--file-limit 1`
read one file whole: 8. The size of a run is the product of the two.

**Consequence:** a smoke test of a big project needs both: `--record-limit 2 --file-limit 1`.

**Not tested here** (from `docs/reference/cli/run.md` and `retry.md`): a run with a limit flag
writes no database tables (`outputs:`, notebook 18), and neither limit restricts `agac retry`,
which walks the files of the records it repairs.

<details><summary>❓ Check: a staging folder holds 5 files of 100 records. You run <code>agac run --record-limit 10</code>. How many records does the first action process? (click)</summary>

50: 10 from each of the 5 files. The record limit counts per input file. For 10 records in all,
add `--file-limit 1`.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** I want to try a big workflow on a few records, then start over cleanly, and
>   neither step may destroy data or cost twice by surprise.
> - **Why it happened:** "small", "fresh" and "clean" mean different things for results, input and
>   cost.
> - **How agac solves it:** limits per file and per walk, as keys, flags or variables; `--fresh`
>   clears results but keeps input; `clean --target` and `--all` delete folders; every limit is
>   stored with the action, so a short run never passes for a complete one.
> - **The limits I must admit:** a changed limit re-answers the action (29 calls for 24 records
>   here), a smaller limit drops stored answers, and `clean --all` deletes the staging input. Each
>   is documented, but the names do not warn you.

+++
## Key points

1. An edit (prompt, schema, model, guard…) re-runs nothing: the stored answers stand, and every
   run reports the edit. `retry`, `request_timeout` and caching changes are not edits.
2. `--rerun ACTION` answers that action and the actions below it again; `--where` or `--records`
   narrows it to some records, and `--dry-run` prints the count and the ids without a call.
3. `--fresh` clears the results and runs everything, keeping the input. `agac clean --target`
   deletes generated output; `--all` also deletes the store and the `staging/` input. Keep the input
   outside `agent_io/` or under version control.
4. `record_limit` counts per input file, `file_limit` counts files. A changed limit re-runs the
   action: a larger one re-answers the first records, a smaller one rewrites the output smaller.

+++
## 🧠 Test yourself

1. You change the model of `summarize` and run. How many calls does `summarize` make?
2. Which actions run with `--rerun classify` in the ticket project?
3. What does `--dry-run` print with `--where`, and what does it call?
4. You add `request_timeout: 60` to `defaults:`. Does the next run report an edit?
5. Why did `agac clean --all` break the next run?
6. A project ran fully. You run it with `--record-limit 3`. What happens to the stored answers?
7. Name two ways to run the first 2 records of each file without changing the workflow file.

<details><summary>Answers</summary>

1. None for the records it answered: an edit re-runs nothing. Only records it has not answered use
   the new model. Use `--rerun summarize` to answer all again.
2. `classify` and `draft_reply` (which reads it). `summarize` keeps its answers.
3. The number of matching records and their ids; it calls no model and changes nothing.
4. No. `request_timeout` changes how a request travels, not what it asks.
5. It deleted `agent_io/staging/`, the input, so the data source folder did not exist (exit code 1).
6. Each action runs again under the limit, and its output is rewritten to 3 records per file; the
   other answers leave the store.
7. `agac run --record-limit 2`, or `AGAC_RECORD_LIMIT=2 agac run`.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
