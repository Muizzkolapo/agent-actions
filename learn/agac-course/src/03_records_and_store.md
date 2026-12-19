# 03 · Records and the store

**Time:** about 45 minutes. **You need:** notebook 02.

**Questions this notebook answers:**

1. How does a staged file become records, and what does agac refuse before the first call?
2. How does one long text become several records?
3. What does the store hold, and how does a stopped run go on without paying twice?
4. What is the outcome of each record at each action, and why does one failure not stop the others?
5. How do you follow one record across actions?

**🔁 Review first:**

1. The plain script of notebook 01 stopped at T-13. Why did its second run pay for all 24 answers?
2. You misspell one key in the workflow file and one in `agent_actions.yml`. Which typo does agac refuse?
3. What does a sandbox run prove, and what does it not prove?

<details><summary>Answers</summary>

1. It kept the answers in memory and saved nothing before the crash, and its answers had no ticket
   ids, so it could not tell which tickets were done (notebook 01).
2. The typo in the workflow file: agac refuses an unknown workflow key with exit code 1. It ignores
   an unknown key in `agent_actions.yml` without a word (notebook 02).
3. It proves the wiring: files, references, schemas, the order of actions, failures and retries.
   The mock's answers are fake, so it proves nothing about the quality of the answers (notebook 02).
</details>

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb03 as here
work = fresh_workspace("03_records_and_store")
```

+++
## 1. From a file to records

> **📌 Ask B9 · Input formats and staging checks.** You can say which input files agac reads, how
> each file becomes records with ids, and which mistakes in the input agac refuses before the first
> model call (and which ones fail only one record).
>
> **Why this section:** the 24 tickets reach agac as a file. If agac reads the file wrongly, or
> gives a record the wrong id, every later answer is attached to the wrong ticket.

A JSON file in `staging/` must hold a list: each object in the list becomes one record. A CSV,
TSV or Excel file gives one record per row, and the header row names the fields. A text file
(`.txt`, `.md`, `.html`, `.pdf`, `.docx`) is cut into pieces (section 2). The workflow names the
file types it reads in `data_source.file_type`. **Not tested here:** Excel, HTML, PDF and Word files;
this notebook runs JSON, CSV and Markdown.

Each record gets an id when it is staged: its **source_guid**. Notebook 01 showed that it does not
change when a ticket is added at the top of the file. Here we test the file format, and a ticket
that appears twice.

#### 🧪 Experiment 3.1 · The id comes from the content
- **What we test:** whether the record id depends on the file format, and what agac does with two
  identical tickets.
- **What we do:** we run the same 24 tickets as JSON, as CSV, and as JSON with T-01 twice.
- **What to look at:** the number of records and of different ids, and how many ids equal the ids
  of the JSON run.

> **🤔 Predict first:** the CSV file holds the same 24 tickets in another format. Do they get the
> same 24 ids?

```python cell
as_json = running_example.stage("first_action", work / "as_json")
as_csv = here.as_csv(running_example.stage("first_action", work / "as_csv"))
twice = here.with_duplicate(running_example.stage("first_action", work / "twice"), "T-01")
ids = {}
for name, project in [("JSON", as_json), ("CSV", as_csv), ("JSON, T-01 twice", twice)]:
    agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, show=False)
    ids[name] = [(r["content"]["source"]["id"], r["source_guid"]) for r in store.records(project, "classify")]
```

+++
```python cell
json_ids = dict(ids["JSON"])
rows = [[name, len(pairs), len({guid for _, guid in pairs}), sum(json_ids[t] == guid for t, guid in pairs)]
        for name, pairs in ids.items()]
table(rows, headers=["input", "records", "different ids", "ids equal to the JSON run"],
      title="The same tickets in three inputs", read="Compare the last column with the number of records.")
check("CSV ids equal to the JSON ids", rows[1][3], 24)
print("the two T-01 records:", [guid[:8] for t, guid in ids["JSON, T-01 twice"] if t == "T-01"])
```

+++
**What it means:** the CSV run gave the same 24 ids as the JSON run. agac computes the
`source_guid` from the record's fields: a hash (UUID5) of the fields, sorted by name
(`agent_actions/utils/id_generation.py`, `derive_source_guid`). The file name, the format and the
position play no part. Two identical tickets would get the same id, so agac gives the second copy
its own id, derived from the first one (`derive_repeat_source_guid`): T-01 twice gave 25 records
with 25 different ids.

**Consequence:** a later run finds the same records under the same ids, whatever happens to the
file around them. The other side: a ticket whose text you edit is a new record with a new id
(section 3, Decision D4).

#### 🧪 Experiment 3.2 · What agac checks before the first call
- **What we test:** which input mistakes stop the run, and which ones fail one record.
- **What we do:** three broken copies of the project: the file holds one object instead of a list;
  the action observes a field that no ticket has; one ticket (T-02) has no `body`.
- **What to look at:** the exit code, the records answered or failed, and the model calls.

> **🤔 Predict first:** which of the three mistakes costs model calls?

This failure is the result we want: each copy is broken on purpose.

```python cell
broken = {"one object, not a list": (here.lone_object, 1),
          "observes source.message": (here.observe_missing_field, 1),
          "T-02 has no body": (here.drop_body, 3)}
outcomes, messages = [], {}
for label, (breaker, code) in broken.items():
    project = running_example.stage("first_action", work / "broken")
    breaker(project)
    result = agac("run", "-w", "triage", "--sandbox", cwd=project, expect=code, show=False)
    counts, calls = store.dispositions(project)["classify"], store.usage(project)["total"]["calls"]
    outcomes.append([label, result.code, counts["success"], counts["failed"], calls])
    messages[label] = result.find(r"(?:✗ classify|prep failed) [^✗]*?namespace 'source'|✗ classify [^.]+\.")[0]
```

+++
```python cell
table(outcomes, headers=["broken input", "exit code", "records answered", "records failed", "model calls"],
      title="Three broken inputs", read="Exit code 1 and 0 calls: refused before any call. Exit code 3: the run went on.")
for label, message in messages.items():
    print(f"{label}:\n    {message}")
```

+++
**What it means:** the first two mistakes stopped the run with exit code 1 and 0 model calls. A
**staging check** is a check that agac runs on every staged file before the first record is stored
or sent: a JSON file must be a list of objects, a field name must not be a reserved name such as
`source`, and a field that an action observes must exist in the file. The third mistake is
different: a field that only some records lack is not refused. T-02 alone failed (the log says
`prep failed (context incomplete)`), without a model call, and the 23 other tickets were answered.

**Consequence:** a broken file costs nothing, because it fails before the first call. A broken
record costs only itself: exit code 3 tells you to look (section 4 shows how).

<details><summary>❓ Check: the file holds 24 tickets, and 3 of them lack <code>subject</code>, which <code>classify</code> observes. What happens? (click)</summary>

The run goes on: the 21 complete tickets are answered and the 3 others fail as `prep_failed`, with
no model call. Exit code 3. A staging check refuses the run only when **no** record of the file has
the field (the second broken copy above), because then every record would fail.
</details>

+++
## 2. One long text, several records

> **📌 Ask B11 · `chunk_config` and split methods.** You can cut a long text file into records with
> `chunk_config`, choose a split method (`chars`, `markdown`), and say what changes when you change
> the settings later.
>
> **Why this section:** the support team wants answer cards from its help page. The page is one
> file; a model should read one part at a time.

A text file becomes records in **chunks**: a chunk is one piece of the text, and each chunk becomes
one record with a single field, `content`. `chunk_config` says how to cut: `chunk_size`,
`chunk_overlap` (the text that two neighbouring chunks share) and the **split method**, the rule
that decides where a chunk ends. We use a small project whose input is the team's help page:

```python cell
helpdesk = here.help_project(work / "help")
show_file(helpdesk / "agent_workflow/help/agent_io/staging/help.md", root=helpdesk)
show_file(helpdesk / here.HELP_FILE, root=helpdesk)
```

+++
`split_method: chars` cuts every 200 characters, and each chunk starts 20 characters before the end
of the one before (`chunk_size: 200`, `chunk_overlap: 20`).

#### 🧪 Experiment 3.3 · Two ways to cut the same page
- **What we test:** where each split method ends a chunk.
- **What we do:** we run the `help` workflow with `chars`, then with `markdown`.
- **What to look at:** the number of records, and the start and end of each chunk.

> **🤔 Predict first:** `chars` counts characters and knows nothing about words. Where does the
> first chunk end?

```python cell
agac("run", "-w", "help", "--sandbox", cwd=helpdesk, expect=0, tail=4)
by_chars = [r["content"]["source"]["content"] for r in store.records(helpdesk, "card", workflow="help")]
print("page length:", len(here.HELP_PAGE), "characters; records:", len(by_chars))
print("end of chunk 1:  ", repr(by_chars[0][-40:]))
print("start of chunk 2:", repr(by_chars[1][:40]))
check("chunk 1 ends inside a word", by_chars[0].endswith("will ar"), True)
```

+++
The first chunk ends inside the word "arrive", and chunk 2 starts with the last 20 characters of
chunk 1. A model would read half a rule. The `markdown` method cuts at headings first, then at
paragraphs, then at sentences, and it starts each chunk with the path of its headings. Its size is
counted in tokens (pieces of words); agac counts them offline with a simple rule
(`agent_actions/input/preprocessing/transformation/markdown_splitter.py`). We change the method and
run again:

```python cell
here.set_chunks(helpdesk, "{split_method: markdown, chunk_size: 60, chunk_overlap: 0}")
agac("run", "-w", "help", "--sandbox", cwd=helpdesk, expect=0, tail=4)
```

+++
This result is a problem, not a wanted failure: agac says `already complete` and sends nothing. A
change to `chunk_config` is not an edit that agac tracks: the status file (section 3) keeps a hash
of the prompt, the schema, the model and other settings, but not of the chunk settings. The stored
records are still the `chars` chunks. `--fresh` clears the stored results of the workflow and runs
every action again:

```python cell
agac("run", "-w", "help", "--sandbox", "--fresh", cwd=helpdesk, expect=0, tail=3)
by_markdown = [r["content"]["source"]["content"] for r in store.records(helpdesk, "card", workflow="help")]
table([[i + 1, repr(c[:22] + "…" + c[-18:]), repr(m.split("\n")[0])] for i, (c, m) in enumerate(zip(by_chars, by_markdown))],
      headers=["record", "chars: start … end", "markdown: first line"], title="The same page, cut two ways",
      read="chars cuts at a count; markdown cuts at headings and names the section in each record.")
check("records with markdown", len(by_markdown), 4)
```

+++
**What it means:** both methods gave the same number of records here, but `markdown` gave one
whole section per record, and its first line names the section (`Support help page > Billing >
Duplicate charges`). A model that reads it knows where the text comes from.

**Consequence:** choose `markdown` for documents with headings, `chars` for plain text with no
structure. After you change `chunk_config`, run with `--fresh` (or `--rerun card`), or the old
chunks stay.

**Not tested here:** the default split method, `tiktoken`, counts real tokens with a tokenizer file
that the `tiktoken` package downloads the first time. This course sets `chars` or `markdown`, which
need no download. `spacy` needs a language model, also not installed here.

```python cell
my_answer = None    # how many records would `chars` give with chunk_size: 400, chunk_overlap: 0?
check_answer("records with chars, size 400, no overlap", my_answer, -(-len(here.HELP_PAGE) // 400),
             "With no overlap, each chunk takes the next 400 characters: the page length divided by 400, rounded up.");
```

<details><summary>Solution</summary>

The page has the length printed above. With `chunk_overlap: 0`, chunk 1 holds characters 1–400,
chunk 2 the rest: the number of records is the length divided by 400, rounded up.
</details>

+++
## 3. The store, the status file and resume

> **📌 Ask J1 · The store, `.agent_status.json`, resume.** You can say what each table of the store
> holds, what the status file says about each action, and what agac does when you run a workflow
> again after it stopped in the middle.
>
> **Why this section:** notebook 01 stopped a run at T-13 and showed that the next run paid only for
> the 12 missing answers. Here we look inside: where those answers waited, and how agac knew.

From here on we use the ticket project with three actions. Notebook 04 builds it; here you need
only the order of the actions:

```python cell
triage = running_example.stage("data_flow", work / "triage")
here.actions_table(triage)
```

+++
We give the project the same provider stop as notebook 01: a small local model server
(`StubModel`) answers every request, except the first request of `classify` for T-13, which gets
"402: you exceeded your current quota". **This failure is the result we want.**

```python cell
server = StubModel(here.QuotaStopAtT13()).start()
here.use_local_model(triage, server)
stop = agac("run", "-w", "triage", cwd=triage, expect=5, tail=4)
first = here.requests_by_action(server.calls)
print("requests per action in the first run:", first)
check("requests of classify in run 1", first["classify"], 13)
```

+++
`summarize` finished its 24 records. `classify` got 13 requests: 12 answers, then the stop at T-13.
`draft_reply` never started. Now we look at the store. It is one SQLite file per workflow,
`agent_io/store/triage.db`. We count the rows of its main tables (a count reads no record):

```python cell
held = here.store_tables(triage, title="The store after the stop")
check("answers of classify in the checkpoint", held["checkpoint_output"]["classify"], 12)
check("records of classify in target_data", held["target_data"].get("classify", 0), 0)
```

+++
The 12 answers of `classify` are in `checkpoint_output`, the checkpoint of notebook 01: agac
writes each answer there as soon as it arrives, with a `success` row in `record_disposition`. The
table `target_data` holds an action's records only when the action has finished its file. So the
read commands, which read `target_data`, show nothing for `classify` yet:

```python cell
agac("records", "-w", "triage", "-A", "classify", cwd=triage, expect=1)
agac("dispositions", "-w", "triage", cwd=triage, expect=0, head=7)
```

+++
How to read it: `agac records` finds no stored record of `classify` (exit code 1). `agac
dispositions` counts 12 outcomes (`Total`) but 0 stored records (`Records`) for `classify`: its
output is not written yet. The table `target_data` keeps its records compressed, so `sqlite3`
shows only bytes. Compare one stored file of `summarize`, read with `sqlite3` and with `agac records`:

```python cell
kind, start = here.raw_column(triage, "summarize")
print("sqlite3 sees a", kind, "that starts with", start)
agac("records", "-w", "triage", "-A", "summarize", "--field", "content.summarize", cwd=triage, expect=0, head=4)
```

+++
The **status file**, `agent_io/.agent_status.json` (`agent_io/sandbox/.agent_status.json` for a
sandbox run), keeps the state of each action. `agac status` prints it:

```python cell
agac("status", "-w", "triage", cwd=triage, expect=0)
status = here.status_file(triage)
show_json({"classify": {k: status["classify"][k] for k in ["status", "answered_under", "staged_input_at_start"]}},
          title=".agent_status.json, the entry of classify (cut)")
```

+++
How to read it:

* `status`: `completed` (every record has an outcome), `interrupted` (the run stopped while the
  action ran) or `pending` (not started).
* `answered_under`: hashes of what the answers depend on: the prompt, schema and guard
  (`config_hash`), the model, the context scope, the dependencies and more. A later run compares
  them with the workflow to see an edit (notebook 11).
* `staged_input_at_start`: the size and the change time of each input file. A changed file makes
  the first actions run again for the new or changed records.

#### 🧪 Experiment 3.4 · The next run, action by action
- **What we test:** what the next `agac run` sends after the stop.
- **What we do:** we run the same command again; the server no longer stops.
- **What to look at:** the requests of each action, in the first run and in the second.

> **🤔 Predict first:** `summarize` is complete, `classify` is half done, `draft_reply` has not
> started. How many requests does each action send in the second run?

```python cell
before = len(server.calls)
agac("run", "-w", "triage", cwd=triage, expect=0, tail=8)
second = here.requests_by_action(server.calls[before:])
server.stop()
table([[a, first[a], second[a]] for a in first], headers=["action", "requests, run 1", "requests, run 2"],
      title="Two runs of the same command", read="Run 2 sends only what run 1 did not answer.")
check("requests of classify in run 2", second["classify"], 12)
check("requests of summarize in run 2", second["summarize"], 0)
```

+++
**What it means:** **resume** is what the second run did: it went on from where the first one
stopped, at two levels.

1. **Actions.** agac read the status file. `summarize` was `completed`, so the run skipped it.
   `classify` was `interrupted`, so agac set it back to `pending` (`Reset 1 action(s) for retry:
   ['classify']`) and kept its `success` outcomes; it clears only `failed`, `exhausted` and
   `deferred` outcomes of a stopped action (`agent_actions/workflow/coordinator.py`,
   `_reset_retryable_actions`).
2. **Records.** Before `classify` sent anything, its disposition gate (the code that reads each
   record's outcome first) split the 24 records: a record with a `success` outcome is **carried
   forward** (its answer is copied from the checkpoint, not asked again), the others are sent (`agent_actions/processing/disposition_gate.py`). So `classify`
   sent 12 requests and still reported 24 records. `draft_reply` then ran for the first time: 24.

```python cell hidden
here.resume_diagram();
```

+++
How to read the diagram: the blue box is a model answer; purple boxes are tables of the store;
the grey box is the status file; the green box is what the next run does. When the action finishes
its file, agac writes the records to `target_data` and deletes the checkpoint rows:

```python cell
after = here.store_tables(triage, title="The store after the second run")
check("rows left in the checkpoint", sum(after["checkpoint_output"].values()), 0)
```

+++
⚠️ **Docs and code disagree.** `docs/reference/execution/artifacts.md` (Action Status) describes
`interrupted` as "the run was killed while this action ran, or the process that owned it no longer
exists". After a run is killed (SIGKILL), `agac status` shows `running` for the action, not
`interrupted`: it reads the status file as it is, and a killed process cannot write it. The next
run treats `running` like `interrupted` and resumes it (`RETRYABLE_STATUSES` in
`agent_actions/workflow/managers/state.py`). **Not tested here:** this notebook does not kill a
process; it was checked on v5.1.0 outside the notebook (see notebook 27).

#### 🧭 Decision D4 · Why a stable record id, an append-only record, and a durable SQLite store?

| Option | What we gain | What it costs |
|---|---|---|
| Id: the position in the file | Nothing to compute | A ticket added at the top moves every answer (notebook 01, Experiment 1.2) |
| Id: a random id at staging | Unique, even for identical rows | A new id in every run: the next run cannot find what is done, so no resume and no retry |
| Id: a key field you name (such as `id`) | Ids a person can read | Every input needs a unique, correct key; agac v5.1.0 has no such setting |
| **Id: a hash of the record's fields (agac)** | The same id in every run, order and format (Experiment 3.1); nothing to set up | An edited ticket is a new record: it is answered again and its old answers are forgotten. Identical rows need the repeat rule |
| Record: each action replaces the record with its answer | A small record | Later actions and people lose the earlier answers |
| **Record: each action adds its answer under its own name (agac)** | Every later action can read every earlier answer; the record explains its own path (section 5) | The record grows with each action. A retry replaces the record at that action, so the record keeps only the path of its current answer (section 5) |
| Store: memory until the end, or one JSON file per action | No database | A crash loses the answers of the file in progress (notebook 01) |
| **Store: one SQLite file per workflow, a row per answer at once (agac)** | No server; answers, outcomes, traces and usage in one file; a stop costs no paid answer (Experiment 3.4) | One run of a workflow at a time (a lock file, `store/triage.db.lock`); compressed columns must be read with `agac records` |
| Store: a database server | Many writers on many machines | A service to run and secure, also for a test on a laptop |

**Choice:** a content id, answers added under each action's name, and a SQLite file, because
together they let any later run answer the three questions of a resume: which records exist (the
id), what each action already said (the namespaces), and which answers survived the stop (the
rows written at once), with nothing to install.

**In production:** a team that edits its inputs often pays again for each edited record, and a team
that runs one workflow from many machines at once hits the lock. **The sign that would make us
change it:** many re-answered records after small input fixes (then you want a key field), or runs
that wait for the lock (then you want a database server).

**Not tested here:** the lock. `agent_actions/storage/run_lock.py` stops a second run of the same
workflow with `Another run of workflow 'triage' is in progress`; notebook 10 runs it.

> **🎤 Say it in the interview**
> - **The problem:** a long run stops: a quota, Ctrl-C, a crash. I must not pay again for the
>   answers I already have, and I must know exactly which records are missing.
> - **Why it happened:** a script keeps answers in memory and knows records only by position.
> - **How agac solves it:** each record has an id computed from its content. Each answer is written
>   to the store's checkpoint as soon as it arrives, with a `success` outcome. The status file says
>   which action stopped; the next run skips the completed actions, carries the answered records
>   forward and sends only the rest.
> - **The limits I must admit:** an edited input record is a new record, answered again. One run per
>   workflow at a time. A change to `chunk_config` is not tracked; I need `--fresh`.

<details><summary>❓ Check: after the stop, <code>agac records -A classify</code> said "No stored records". Were the 12 answers lost? (click)</summary>

No. They were in `checkpoint_output`, with a `success` row each in `record_disposition`. `agac
records` reads `target_data`, which agac writes when the action finishes its file. The next run
carried the 12 answers forward and sent 12 requests.
</details>

+++
## 4. The outcome of each record

> **📌 Ask J2 · Dispositions and `agac dispositions`.** You can read the outcome of each record at
> each action with `agac dispositions`, name what each outcome means, and follow one failed record
> to its cause.
>
> **Why this section:** a run that ends with exit code 3 finished with some records missing. You
> must find which ones, where, and why, before you decide what to do.

We go back to the sandbox. The scenario of notebook 01 makes about one call of `classify` in four
fail with a rate limit. **This failure is the result we want.**

```python cell
faults = running_example.stage("data_flow", work / "faults")
write_yaml(faults, "sandbox.yml", """
seed: 7
actions:
  classify:
    errors: {rate: 0.25, kinds: [rate_limit]}
""")
agac("run", "-w", "triage", "--sandbox", cwd=faults, expect=3, tail=5)
```

+++
```python cell
agac("dispositions", "-w", "triage", "--sandbox", cwd=faults, expect=0, head=8)
counts = store.dispositions(faults)
check("failed at classify", counts["classify"]["failed"], 9)
check("unprocessed at draft_reply", counts["draft_reply"]["unprocessed"], 9)
```

+++
How to read it: each line is an action; each column counts the records with that disposition.
`classify` answered 15 records and failed 9. `draft_reply` answered 15 and left 9 `unprocessed`:
it did not send them, because their `classify` answer is missing. `summarize` does not read
`classify`, so it answered all 24. The 15 complete records went all the way.

One of the 9 is T-01. `agac dispositions --record` follows one record through the actions:

```python cell
records = store.records(faults, "draft_reply")
t01 = here.record_of(records, "T-01")
check("state of T-01 at draft_reply", t01["_state"], "cascade_skipped")
agac("dispositions", "-w", "triage", "--sandbox", "--record", t01["source_guid"], cwd=faults, expect=0, head=9)
show_json(t01["metadata"], title="T-01 at draft_reply: the metadata of its stored row")
```

+++
**What it means:** `draft_reply` stored a **tombstone** for T-01: a row that says why there is no
answer, without an answer. Its `metadata` names the action that blocked the record
(`upstream_action: classify`), the state it left the record in (`failed`) and that action's reason
(the rate limit). You find the cause from the last action, without reading logs.

The dispositions you meet in this course:

| Disposition | The record… | You meet it in |
|---|---|---|
| `success` | got an answer that passed the schema (and the rules) | every notebook |
| `failed` | got an error, or an answer that broke the schema | 01, 03, 10 |
| `unprocessed` | was not sent: an action it reads did not answer it (reason `upstream_unprocessed`) | 03 |
| `guard_skipped`, `filtered` | was skipped or removed by a guard; `sent_elsewhere` counts records a route sent to another branch | 05 |
| `exhausted`, `failed_checks` | used all repair rounds, or was kept with a rule that failed | 07 |
| `passthrough`, `skipped`, `deferred` | got an empty answer kept on purpose; was left out by `--where`; waits for a batch or a person | 11, 13, 19 |

#### 🧪 Experiment 3.5 · Does a second run repair the failed records?
- **What we test:** what `agac run` does with the 9 failed records, and what `agac retry` does.
- **What we do:** we run the same command again; then we run `agac retry` with no faults.
- **What to look at:** the exit code, the model calls, and the dispositions after each command.

> **🤔 Predict first:** after a stop, the next run resumed. Does it also send the 9 failed records?

```python cell
calls_before = store.usage(faults)["total"]["calls"]
agac("run", "-w", "triage", "--sandbox", cwd=faults, expect=3, tail=5)
check("new model calls of the second run", store.usage(faults)["total"]["calls"] - calls_before, 0)
```

+++
No. `classify` ended `completed_with_failures` (every record has an outcome, some failed), so the run
counts it as done: `already complete`, 0 calls, exit code 3 again. A failed record keeps its outcome
until you ask for it again. `agac retry` does that, as in notebook 01:

```python cell
agac("retry", "-w", "triage", "--sandbox", "--scenario", "happy", cwd=faults, expect=0, tail=9)
after_retry = store.dispositions(faults)
table([[a, counts[a]["success"], after_retry[a]["success"]] for a in counts], headers=["action", "success before", "success after retry"],
      title="Dispositions before and after agac retry", read="The retry answered the 9 records at classify, then the same 9 at draft_reply.")
check("success at draft_reply after the retry", after_retry["draft_reply"]["success"], 24)
```

+++
**What it means:** a stop (a quota, Ctrl-C) leaves an action unfinished, and the next run
resumes it. A failed record is a finished outcome; the next run leaves it alone, and `agac
retry` sends it again, with the actions below it: the retry plan names `classify → draft_reply`,
so the 9 `unprocessed` records of `draft_reply` were answered too.

**Consequence:** read the exit code. Exit code 3 means "finished, with records to look at": run
`agac dispositions`, fix the cause if the failure is not a passing one, then `agac retry`
(notebook 10 goes deeper).

#### 🧭 Decision D5 · Why does each record keep its own outcome, so one failure does not stop the run?

| Option | What we gain | What it costs |
|---|---|---|
| Stop the run at the first failed record (a script without `try`) | You notice at once | One rate limit or one bad ticket stops 23 good ones, and the answers so far may be lost (notebook 01) |
| Catch the error and go on (`try: ... except: continue`) | The run finishes | Nobody knows which records are missing; the next step reads a gap; there is no list to retry |
| **Each record keeps an outcome at each action, with a reason (agac)** | The run finishes; the failed records are named with a reason (Experiment 3.2: T-02 alone); later actions mark them `unprocessed` instead of reading a gap; `agac retry` sends exactly them (Experiment 3.5) | A run can "finish" with 9 of 24 replies missing: exit code 3 must be read. A second run does not repair them; only `agac retry` does |

**Choice:** an outcome per record and per action, because most failures hit one record (a rate
limit, a bad answer, a bad row), and the other records should not pay for it. A failure that hits
every record, such as a quota, still stops the run (exit code 5).

**In production:** a share of failures can be a sign of a broken prompt or input, not of bad luck.
**The sign that would make us change it:** many records of one action fail for the same reason. Then
stop early with `failure_limit` (notebook 10), instead of paying for a run that fails a third of its
records.

> **🎤 Say it in the interview**
> - **The problem:** in a batch of 24 tickets, 9 calls hit a rate limit. I want the other 15 to
>   finish, and I want to know exactly which 9 are missing and why.
> - **Why it happened:** a script either stops at the first error or swallows it.
> - **How agac solves it:** every record has a disposition at every action, with a reason. A failed
>   record does not stop the others; the actions below it store a tombstone that names the action
>   and the reason that blocked it. `agac dispositions` counts and follows them; `agac retry` sends
>   only them.
> - **The limits I must admit:** exit code 3 is easy to ignore. A rerun does not repair failed
>   records. A failure that is the same for every record should stop the run: agac stops it for
>   account-wide errors (exit code 5), and for many failures only when I set a `failure_limit`.

<details><summary>❓ Check: <code>summarize</code> fails T-05, and <code>classify</code> answers it. What is T-05's disposition at <code>draft_reply</code>, and what does its metadata name? (click)</summary>

`unprocessed`, reason `upstream_unprocessed`, and the metadata names `upstream_action: summarize` and
`upstream_state: failed`. `draft_reply` reads both actions, so a missing answer in either one blocks
the record. `classify` keeps its own `success` for T-05: an outcome is per action.
</details>

+++
## 5. States, history and lineage

> **📌 Ask J5 · Record states, history and lineage.** You can read a record's state, its
> `_state_history` and its lineage fields, and use them to say what happened to the record, in which
> action, and which earlier records it was made from.
>
> **Why this section:** a reviewer asks "why did T-01 get this reply?". The record itself must
> answer: which actions it went through, what happened at each, and which answers it was built on.

Each stored record has a **record state**, `_state`: `active` (ready for the next action),
`processed` (an action answered it), `guard_skipped` (a guard skipped it; notebook 05), and three
states that stop the record: `failed`, `exhausted` (repair rounds used up; notebook 07) and
`cascade_skipped` (an action above it did not answer it). Its **state history**, `_state_history`,
lists each change of state with the action and the reason.

#### 🧪 Experiment 3.6 · The history of T-01, before and after the retry
- **What we test:** what the history of one record says, and what a retry does to it.
- **What we do:** we read T-01 at `draft_reply` as it was before the retry (saved in section 4), and
  as it is now.
- **What to look at:** the actions and states in each history, and the entries that disappear.

```python cell
here.show_history(t01, "T-01 at draft_reply, before the retry")
t01_now = here.record_of(store.records(faults, "draft_reply"), "T-01")
here.show_history(t01_now, "T-01 at draft_reply, after the retry")
check("state of T-01 now", t01_now["_state"], "processed")
```

+++
**What it means:** before the retry, the history said: `classify` failed the record, and
`draft_reply` set it to `cascade_skipped` with the reason `upstream_unprocessed`. After the retry, the
history says: `classify` answered it (`processed`), the record went back to `active` before the next
action (`downstream_reset`), and `draft_reply` answered it. The failure is no longer in the record:
the retry replaced the record at `classify`, and the history follows the record's current answer.

**Consequence:** the history explains the answer you have, not every attempt. The store keeps each
attempt's prompt in its traces (`agac traces --run all`, notebook 20).

#### 🧪 Experiment 3.7 · Whose history does draft_reply keep?
- **What we test:** what a record of `draft_reply`, which reads two actions, takes from each.
- **What we do:** we read T-02 at `classify`, `summarize` and `draft_reply`, and compare their ids.
- **What to look at:** the history, `parent_target_id` and `lineage` of the `draft_reply` record.

> **🤔 Predict first:** `draft_reply` reads `classify` and `summarize`. Does its history hold the
> states of both actions?

```python cell
parents = {a: here.record_of(store.records(faults, a), "T-02") for a in ["classify", "summarize"]}
reply = here.record_of(store.records(faults, "draft_reply"), "T-02")
here.show_history(reply, "T-02 at draft_reply")
table([["target_id of the record", parents["classify"]["target_id"][:8], parents["summarize"]["target_id"][:8], reply["target_id"][:8]],
       ["parent_target_id", "(none: first action)", "(none: first action)", reply["parent_target_id"][:8]],
       ["lineage", *[", ".join(n.rsplit("_", 1)[0] for n in r["lineage"]) for r in (*parents.values(), reply)]]],
      headers=["field", "classify", "summarize", "draft_reply"], title="T-02 in three actions",
      read="Find the parent_target_id of draft_reply in the first line.")
check("parent of draft_reply is the classify record", reply["parent_target_id"], parents["classify"]["target_id"])
```

+++
**What it means:** the **lineage** fields say which records a record was made from. `target_id` is
the id of the record at one action. `parent_target_id` is the `target_id` of the record it came
from: here the `classify` record, because `classify` is the first name in `dependencies: [classify,
summarize]`. `lineage` lists the node of every action the record went through: `classify`,
`summarize` and `draft_reply`. The history holds only the states of `classify` and `draft_reply`:
when agac joins two records, it keeps the history and the ids of the first one
(`agent_actions/workflow/merge.py`, `deep_merge_record`: "other fields first-wins").

```python cell hidden
here.lineage_diagram();
```

+++
How to read the diagram: grey is the staged ticket; blue boxes are LLM actions. The arrow from
`classify` carries the history and the parent id; the arrow from `summarize` carries only its
answer and its entry in `lineage`.

**Consequence:** to ask "what happened to T-02 at `summarize`?", read the `summarize` record or
`agac dispositions --record`, not the history of the `draft_reply` record. The `source_guid` joins
them: it is the same in all three records.

⚠️ **Docs and code disagree.** `docs/reference/data-io/data-lineage.md` says that the merged record
takes its `parent_target_id` from the first branch, which is true, but
`docs/guides/record-lifecycle.md` says "The history becomes longer" with each action, and "You can
answer any question about this record from this single object". In a join of two actions, the history of the second
action is not kept (Experiment 3.7), and after a retry the failed attempt is gone (Experiment 3.6).

<details><summary>❓ Check: put the history of a record that failed at <code>classify</code> (no retry) in order. (click)</summary>

Lines: (a) `draft_reply`: (none) → `cascade_skipped`, `upstream_unprocessed`; (b) `classify`: (none)
→ `failed`, the rate-limit reason.

The order is **b, a**. `classify` runs first and fails the record; `failed` is a state that stops
the record, so there is no `downstream_reset` line, and `draft_reply` stores it as
`cascade_skipped` without a model call.
</details>

> **🎤 Say it in the interview**
> - **The problem:** someone asks why one ticket got its reply, or why it got none.
> - **Why it happened:** in a pipeline, the answer of one step is built on earlier answers, and logs
>   are spread over many runs.
> - **How agac solves it:** every record carries its state, a history of state changes with reasons,
>   the answers of every action above it, and lineage ids that link it to the records it came from;
>   the `source_guid` links all of them.
> - **The limits I must admit:** the history follows the current answer only: a retry removes the
>   failed attempt, and a join keeps the history of its first dependency. For every attempt I read
>   the traces; for each action I read its own record or `agac dispositions --record`.

+++
## Key points

1. Each staged record gets a `source_guid` computed from its fields, so the id is the same in every
   run, order and format. agac refuses a file that cannot give records (not a list, a field that no
   record has) before any call; a record that lacks a field fails alone.
2. A text file is cut into chunks by `chunk_config`: `chars` cuts at a count, `markdown` cuts at
   headings and names the section. A change to `chunk_config` re-runs nothing: use `--fresh`.
3. The store is one SQLite file: answers go to `checkpoint_output` at once and to `target_data` when
   the file is done; the status file keeps each action's state. After a stop, the next run skips
   completed actions, carries the answered records forward and sends only the rest.
4. Each record has a disposition at each action, with a reason; a failure stops only its record, and
   the actions below store a tombstone that names the cause. A second run does not repair failed
   records; `agac retry` does.
5. `_state`, `_state_history`, `target_id`, `parent_target_id` and `lineage` tell a record's path.
   The history follows the current answer and, in a join, the first dependency only.

+++
## 🧠 Test yourself

1. You move the column `tier` to the end of the CSV file. Do the record ids change? Why?
2. Why does agac refuse a run when an observed field is missing from every record, but not when it is
   missing from one record?
3. You change `chunk_size` from 200 to 400 and run again. What happens, and what should you do?
4. A run stopped with exit code 5. `agac records -A classify` shows nothing. Where are the answers,
   and what will the next `agac run` send?
5. What is the difference between a stopped action and a failed record, for the next `agac run`?
6. `draft_reply` shows 9 `unprocessed` records. Where do you look for the cause?
7. Why does the history of a `draft_reply` record show no `summarize` line?

<details><summary>Answers</summary>

1. No. The id is a hash of the record's fields sorted by name; the column order, the file format and
   the position play no part (Experiment 3.1).
2. A field that no record has would fail every record, so agac refuses the file before any call. A
   field that one record lacks fails only that record (`prep_failed`); the others are worth answering.
3. Nothing is re-run (`already complete`): agac does not track `chunk_config`. Run with `--fresh` or
   `--rerun <action>`.
4. In the store's `checkpoint_output` table, each with a `success` disposition. The next run skips
   completed actions, carries those answers forward and sends only the records with no answer.
5. A stopped action (`interrupted`) is resumed by the next run. A failed record has a finished
   outcome; the next run leaves it, and `agac retry` sends it again.
6. In the tombstone of a record (`agac records`, its `metadata.upstream_action` and
   `upstream_reason`), or with `agac dispositions --record <source_guid>`.
7. When agac joins the records of two actions, it keeps the history and ids of the first action in
   `dependencies` (`classify`); `summarize` adds only its answer and its `lineage` entry.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
