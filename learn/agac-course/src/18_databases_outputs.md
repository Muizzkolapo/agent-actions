# 18 · Databases and outputs

**Time:** about 40 minutes. **You need:** notebooks 03 (records and the store) and 06 (tools).

**Questions this notebook answers:**

1. Where can a workflow read its records from, besides the files in `staging/`?
2. What does a run see when the source database changes, and how do you make it read again?
3. How does a workflow write its results to a database table, and what does each write mode keep?
4. Why does a sandbox run write no table, and how do you write the tables again without a model call?

**🔁 Review first** (notebooks 15 to 17):

1. A `- loop:` entry says `max_iterations: 3`. What does agac do with the loop when it loads the workflow?
2. An action has `json_mode: false` and `output_field: summary`. What does it store?
3. Where does agac build the indexes of a `knowledge:` base, and does a search call a model?

<details><summary>Answers</summary>

1. The load expands the loop into ordinary actions, one copy of the branch for each iteration,
   so the graph is fixed before the run and agac can check it and count its calls. The number is
   required (1 to 10).
2. The model's whole reply, as text, in the field `summary`. agac sends no schema and parses no JSON.
3. Under `.agac/knowledge/` in the project, as `keyword` and `fuzzy` indexes. A search is local: no
   model call and no API key.
</details>

```python cell
%run ../course_helpers/setup.py
import shutil, sys
from course_helpers.extra import nb18 as here
work = fresh_workspace("18_databases_outputs")
tickets = running_example.tickets()
```

+++
## 1. Where the records come from

> **📌 Ask B10 · `data_source`: local, api, database; `--refresh-input`.** You can name the three
> places a workflow can read its records from, set each one, and say what `--refresh-input` reads
> again and what it does not.
>
> **Why this section:** the support team keeps its tickets in the helpdesk's database, not in a
> JSON file. A copy in a file is old as soon as the next ticket arrives.

The ticket project reads its records from a file. A **data source** is the place where the first
actions of a workflow get their records; it is set under `defaults:` as `data_source`. Here it is
a local folder, the workflow's `staging/` folder:

```python cell
project = running_example.stage("first_action", work / "files")
show_file(project / here.WORKFLOW_FILE, root=project, lines=(5, 12))
```

+++
The helpdesk keeps the same 24 tickets in a SQLite database, `helpdesk.db`, table `tickets`.
Someone copied them to `staging/tickets.json` this morning. The course writes both:

```python cell
here.helpdesk_db(project / "helpdesk.db", tickets)
print(here.sql(project / "helpdesk.db", "SELECT COUNT(*) FROM tickets"))
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, tail=3)
```

+++
#### 🧪 Experiment 18.1 · A new ticket in the database never reaches the run
- **What we test:** whether a run sees a ticket that arrived in the database after the copy.
- **What we do:** we add T-25 to `helpdesk.db` and run the workflow again.
- **What to look at:** the step line, and whether the store has an answer for T-25.

This failure is the result we want: it shows the problem.

```python cell
here.sql(project / "helpdesk.db", "INSERT INTO tickets VALUES ('T-25', 'chat', 'free', "
         "'Dark mode resets', 'Dark mode turns off after every update.')")
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, tail=3)
answered = store.answers(project, "classify", "category")
print("records:", len(answered), "| T-25 answered:", "T-25" in answered)
```

+++
**What it means:** the run reads `staging/tickets.json`, which did not change, so `classify` is
`already complete`. T-25 is in the database and nowhere in the store.

**Consequence:** with a copy, someone must copy again before each run, and a forgotten copy gives
a run that looks complete and is not.

### Three kinds of data source

| `type` | Settings | Where the records come from | When agac reads the source again |
|---|---|---|---|
| `local` | `folder`, `file_type` | the files of a folder in the project (`staging/` is the default) | each run compares the files; a changed file is read again |
| `api` | `url`, `query`, `headers` | one GET request; the JSON answer is kept in `agent_io/_remote_cache/api/` | only when the url, query or headers change, or when the cache is deleted and the action runs again (Experiment 18.4) |
| `database` | `connection`, `sql`, `files` | the rows of one query, kept in `agent_io/_remote_cache/database/` | only on `agac run --refresh-input`, or when the query or the connection changes |

A database source needs a **connection**: a named database in the `connections:` block of
`agent_actions.yml`. The workflow names the connection; the project file says how to reach it. We
make a new project that reads `helpdesk.db` (now 25 tickets) through a connection named `helpdesk`:

```python cell
db_project = running_example.stage("first_action", work / "database")
shutil.copy(project / "helpdesk.db", db_project / "helpdesk.db")
write_files(db_project, {"agent_actions.yml": running_example.PROJECT_FILE + """
connections:
  helpdesk:                # the name a workflow uses
    type: sqlite           # sqlite needs no driver; postgres, mysql, ... need an extra
    path: helpdesk.db      # relative to the project root
"""})
show_file(db_project / "agent_actions.yml", root=db_project)
```

+++
```python cell
here.edit_workflow(db_project, here.LOCAL_SOURCE, """\
  data_source:
    type: database
    connection: helpdesk
    sql: SELECT id, channel, tier, subject, body FROM tickets ORDER BY id
""")
agac("run", "-w", "triage", "--sandbox", cwd=db_project, expect=0, tail=4)
```

+++
Each row of the query became one record; each column is a field of `source`, so the prompt still
reads `{{ source.subject }}`. The rows were not read straight into the action. agac first wrote
them to a file, the **snapshot**: a copy of the query's rows, kept per action and per query:

```python cell
snapshot = next((db_project / "agent_workflow/triage/agent_io/_remote_cache/database").rglob("*.json"))
print(snapshot.relative_to(db_project))
print(snapshot.read_text().splitlines()[24][:110])
first = {r["content"]["source"]["id"]: r for r in store.records(db_project, "classify")}
check("records read from the database", len(first), 25)
```

+++
T-25 is in the snapshot and in the store. Every later run reads the snapshot, not the database.

#### 🧪 Experiment 18.2 · The snapshot keeps the rows it read
- **What we test:** what a run sees after the database changes, and what `--refresh-input` changes.
- **What we do:** in `helpdesk.db` we change the body of T-02, delete T-24 and add T-26. We run,
  then run with `--refresh-input`.
- **What to look at:** the step lines, the number of model calls, and what happens to each changed ticket.

> **🤔 Predict first:** after `--refresh-input`, how many records does `classify` send to the model:
> 25, 26 or 2?

```python cell
here.sql(db_project / "helpdesk.db",
         "UPDATE tickets SET body = body || ' It happened again today.' WHERE id = 'T-02'",
         "DELETE FROM tickets WHERE id = 'T-24'",
         "INSERT INTO tickets VALUES ('T-26', 'email', 'pro', 'Export to CSV fails', 'The export button gives an error.')")
calls_before = here.calls(store.usage(db_project))
agac("run", "-w", "triage", "--sandbox", cwd=db_project, expect=0, tail=3)
```

+++
```python cell
refresh = agac("run", "-w", "triage", "--sandbox", "--refresh-input", cwd=db_project, expect=0, show=False)
here.key_lines(refresh, r"The input files of classify changed since it completed \([^)]*\)",
               r"\d+ record\(s\) of classify are no longer staged", r"✓ classify \d+ records")
after = {r["content"]["source"]["id"]: r for r in store.records(db_project, "classify")}
new_calls = here.calls(store.usage(db_project)) - calls_before
check("model calls of the refresh", new_calls, 2)
```

+++
```python cell
def fate(i):
    if i not in after: return "forgotten: no longer in the query"
    if i not in first: return "answered: a new row"
    same = first[i]["source_guid"] == after[i]["source_guid"]
    return "kept its answer" if same else "answered again: a new record id"
table([[i, change, fate(i)] for i, change in [("T-01", "none"), ("T-02", "body changed"),
       ("T-24", "deleted"), ("T-26", "added")]], headers=["ticket", "change in helpdesk.db", "what agac did"],
      title="Four tickets after --refresh-input", read="Only the changed and new rows cost a call; the record id comes from the row's content.")
```

+++
**What it means:** the plain run said `already complete`: it read the snapshot, which did not
change. `--refresh-input` read the query again and compared the rows with the snapshot. The record
id comes from the content (notebook 03), so T-02 with a new body is a new record, and the old T-02
and T-24 were forgotten. The model answered 2 records, not 25.

**Consequence:** a run is repeatable until you ask for new rows. A run that pauses (a batch,
notebook 13) and resumes the next day sees the rows it started with. The cost: the store is as
old as the last refresh, so a scheduled job must pass `--refresh-input`.

#### 🧪 Experiment 18.3 · A query that writes is refused

This failure is the result we want: a data source must only read.

```python cell
here.edit_workflow(db_project, "sql: SELECT id, channel, tier, subject, body FROM tickets ORDER BY id",
                   "sql: DELETE FROM tickets WHERE tier = 'free'")
agac("run", "-w", "triage", "--sandbox", "--refresh-input", cwd=db_project, expect=1, tail=2)
print("rows in tickets:", here.count(db_project / "helpdesk.db", "tickets"))
here.edit_workflow(db_project, "sql: DELETE FROM tickets WHERE tier = 'free'",
                   "sql: SELECT id, channel, tier, subject, body FROM tickets ORDER BY id")
```

+++
**What it means:** agac refused the `DELETE` before it reached the database (exit code 1), and the
25 rows are still there. It also opens SQLite read-only. A credential has a rule too: a
`password` typed into `agent_actions.yml` is refused; it must be `${NAME}`, read from the
environment. We try it on a Postgres connection:

```python cell
write_files(db_project, {"agent_actions.yml": (db_project / "agent_actions.yml").read_text() + """\
  warehouse:
    type: postgres
    host: db.internal
    dbname: analytics
    user: loader
    password: hunter2
"""})
here.edit_workflow(db_project, "connection: helpdesk", "connection: warehouse")
agac("run", "-w", "triage", "--sandbox", "--refresh-input", cwd=db_project, expect=1, tail=2)
```

+++
```python cell
text = (db_project / "agent_actions.yml").read_text().replace("hunter2", "${WAREHOUSE_PASSWORD}")
write_files(db_project, {"agent_actions.yml": text})
agac("run", "-w", "triage", "--sandbox", "--refresh-input", cwd=db_project,
     env={"WAREHOUSE_PASSWORD": "not-a-real-one"}, expect=1, tail=2)
here.edit_workflow(db_project, "connection: warehouse", "connection: helpdesk")
```

+++
**What it means:** the typed password is refused before anything connects. With `${WAREHOUSE_PASSWORD}`
the next check speaks: Postgres needs a driver, installed as an extra. Both refusals came before
any model call.

**Not tested here:** a real Postgres, MySQL or cloud warehouse. This course installs no driver
and has no network; SQLite needs neither.

#### 🧪 Experiment 18.4 · An API is called once
- **What we test:** when an `api` source sends its request, and what makes it send it again.
- **What we do:** a small web API on this machine (port 0, a free port) serves 6 tickets. We point a
  project at it and run five times: plain, with `--refresh-input`, with `--fresh`, then twice
  after we delete the cache folder (plain, then `--fresh`).
- **What to look at:** how many requests the API got after each run.

> **🤔 Predict first:** which of the five runs send a request to the API?

```python cell
api = here.TicketAPI(tickets[:6]).start()
api_project = running_example.stage("first_action", work / "api")
here.edit_workflow(api_project, here.LOCAL_SOURCE,
                   f"  data_source:\n    type: api\n    url: {api.url}\n    query: {{status: open}}\n")
cache = api_project / "agent_workflow/triage/agent_io/_remote_cache/api"
```

+++
```python cell
steps = [([], False), (["--refresh-input"], False), (["--fresh"], False), ([], True), (["--fresh"], True)]
hits = []
for extra, delete_cache in steps:
    if delete_cache and cache.exists():
        shutil.rmtree(cache)
        print("(deleted agent_io/_remote_cache/api/)")
    result = agac("run", "-w", "triage", "--sandbox", *extra, cwd=api_project, expect=0, show=False)
    here.key_lines(result, r"✓ classify \d+ records", r"classify — already complete", r"--refresh-input reads .*? refreshed\.")
    hits.append(len(api.hits))
api.stop()
print("the request the API got:", api.hits[0])
```

+++
```python cell
table([[" ".join(["agac run --sandbox", *e]), "yes" if d else "no", h] for (e, d), h in zip(steps, hits)],
      headers=["command", "cache deleted before", "requests so far"], title="Five runs on one API source",
      read="Only the first run and the last one sent a request.")
check("requests after the five runs", hits, [1, 1, 1, 1, 2])
```

+++
**What it means:** the first run sent one GET request (with the query `status=open`) and kept the
answer in `agent_io/_remote_cache/api/`. `--refresh-input` reads only a database source again; for
the API, agac printed that nothing is refreshed. `--fresh` cleared the store but read the kept
answer. Only a deleted cache *and* a run that answers `classify` again sent a new request. The 6
tickets fit in one answer; agac sends one request and reads no next page.

⚠️ **Docs and code disagree.** `docs/reference/configuration/index.md` ("Input Source") says: "To
call the API again with the same settings, delete `agent_io/_remote_cache/api/`." In v5.1.0 a
deleted cache is fetched again only when the first action runs again: while `classify` is
complete, the next plain run sends no request (run 4 above). Delete the cache and run with
`--fresh`; `--fresh` alone reads the kept answer (run 3).

<details><summary>❓ Check: the helpdesk deleted T-07 from its database yesterday. Today you run <code>agac run -w triage</code>. Is T-07 still in the store? (click)</summary>

a) No, agac reads the database on each run. b) Yes, until a run with `--refresh-input`.
c) Yes, forever: agac never forgets a record.

**b** is right. A plain run reads the snapshot, which still holds T-07. `--refresh-input` reads the
query again, and a row that the query no longer returns is forgotten (Experiment 18.2: T-24).
**a** is what a live query would do; agac keeps the snapshot so that a run is repeatable. **c** is
wrong: a refresh forgets the rows that left the query.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** our tickets live in a database. A JSON copy was old at once: a new ticket
>   never reached the run, and the run still said complete.
> - **Why it happened:** the copy and the run were two steps, and nothing linked them.
> - **How agac solves it:** `data_source: {type: database}` names a connection and a read-only
>   query. agac reads the rows once into a snapshot, so every run and every resume sees the same
>   rows. `--refresh-input` reads again, and because a record's id comes from its content, only new
>   and changed rows cost a model call (2 of 25 here).
> - **The limits I must admit:** the store is only as new as the last refresh; someone must pass
>   `--refresh-input`. An `api` source is fetched once; neither `--refresh-input` nor `--fresh`
>   fetches it again.
>   The read-only check catches the usual writing statements, not a function that writes.

+++
## 2. Results in a database table

> **📌 Ask J8 · `connections:`, `outputs:` and `agac export`.** You can declare an output table for
> an action, choose its write mode and key, say why a sandbox run writes no table, and write the
> tables again with `agac export` after a failed write.
>
> **Why this section:** the support team's dashboard reads SQL tables. The labels are in the store,
> where no SQL tool can read them.

The store is a SQLite file, so we try to read the labels with SQL first.

This failure is the result we want: it shows why the store is not a table for other tools.

```python cell
sandbox_store = db_project / "agent_workflow/triage/agent_io/store/triage.sandbox.db"
print(here.sql(sandbox_store, "SELECT action_name, record_count, typeof(data) FROM target_data"))
print("tables of the store:", here.tables(sandbox_store))
```

+++
**What it means:** the store keeps all records of an action and file in one compressed `blob`.
SQL sees one row with a blob, not 25 rows with a category. The store is agac's own work file; its
tables can change between versions.

⚠️ **Docs and code disagree.** `docs/reference/data-io/index.md` lists six framework tables plus
`workflow_metadata`. The store also has a table `run_label`, where agac keeps the label of a run
(`agac run --label`, notebook 20). The page does not mention it.

An **output** is an entry of `outputs:` at the top level of the workflow: it writes the records of
one action to one table of a connection, after the run. Each answered record becomes one row:
`source_guid`, the `carry` fields from `source`, then the action's own fields. We declare three
outputs of `classify`, one for each write mode:

```python cell
here.add_to_workflow(db_project, """
outputs:
  - {action: classify, connection: helpdesk, table: labels_merge, carry: [id], key: [id]}  # mode: merge is the default
  - {action: classify, connection: helpdesk, table: labels_append, carry: [id], mode: append}
  - {action: classify, connection: helpdesk, table: labels_replace, carry: [id], mode: replace}
""")
```

+++
The three **write modes**:

* **merge** (the default): the table keeps its rows; a row whose **key** is already there is
  replaced. The key is the set of columns that names a row: here `id`, carried from the source. The
  default key is `source_guid`.
* **append**: a row whose key is not in the table yet is added; a row already there is never
  changed. Here the key is the default, `source_guid`.
* **replace**: the table becomes exactly the rows the store holds now.

#### 🧪 Experiment 18.5 · The same `outputs:` in a sandbox run and in a real run
- **What we test:** which run writes the tables.
- **What we do:** a sandbox run, then `agac export`, then a run without `--sandbox` on the mock
  vendor (`agac-provider`, offline, notebook 02).
- **What to look at:** the last lines of each command, and the tables in `helpdesk.db`.

> **🤔 Predict first:** the sandbox run has 25 answers. How many rows does `agac export` write after it?

```python cell
here.key_lines(agac("run", "-w", "triage", "--sandbox", cwd=db_project, expect=0, show=False),
               r"classify — already complete", r"SANDBOX: the outputs the workflow declares are not written\.")
here.key_lines(agac("export", "-w", "triage", cwd=db_project, expect=0, show=False), r"Wrote \d+ rows to \w+")
print("tables in helpdesk.db:", here.tables(db_project / "helpdesk.db"))
```

+++
```python cell
read_at = snapshot.stat().st_mtime_ns
here.key_lines(agac("run", "-w", "triage", cwd=db_project, expect=0, show=False), r"✓ classify \d+ records", r"Wrote \d+ rows to \w+")
check("the real run read the database again", snapshot.stat().st_mtime_ns != read_at, False)
print("tables in helpdesk.db:", here.tables(db_project / "helpdesk.db"))
rows = here.sql(db_project / "helpdesk.db", "SELECT * FROM labels_merge ORDER BY id LIMIT 3", show=False)
table(rows, headers=["source_guid", "id", "category", "urgency"], title="labels_merge, the first 3 rows",
      read="One row per answered record: its id from the store, the carried source field, the action's fields.")
check("rows in labels_merge", here.count(db_project / "helpdesk.db", "labels_merge"), 25)
```

+++
**What it means:** the sandbox run said `SANDBOX: the outputs the workflow declares are not
written`. `agac export` has no `--sandbox`: it reads only the real store, which was empty, so it
wrote 0 rows and made no table. The real run on the mock vendor answered the same 25 records into
`triage.db` and wrote 25 rows to each table. It read the snapshot that the sandbox runs had
written (the file did not change): the snapshot is not part of the sandbox output, so the two
modes answer the same rows.

**Consequence:** fake answers never reach a table that people read. To test the write path offline,
run without `--sandbox` on `agac-provider` against a scratch database, as here.

#### 🧪 Experiment 18.6 · Three modes, one change
- **What we test:** what each mode keeps after rows change, appear and disappear.
- **What we do:** we change T-03, delete T-05 and add T-27 in `helpdesk.db`, then run with
  `--refresh-input` (a real run, so the tables are written).
- **What to look at:** the row count of each table, and the rows of T-03, T-05 and T-27.

> **🤔 Predict first:** each table holds 25 rows now. Which table ends with 25, 26 and 27 rows?

```python cell
here.sql(db_project / "helpdesk.db",
         "UPDATE tickets SET body = body || ' Please hurry.' WHERE id = 'T-03'",
         "DELETE FROM tickets WHERE id = 'T-05'",
         "INSERT INTO tickets VALUES ('T-27', 'chat', 'pro', 'Password reset mail', 'The reset mail never arrives.')")
here.key_lines(agac("run", "-w", "triage", "--refresh-input", cwd=db_project, expect=0, show=False),
               r"✓ classify \d+ records", r"Wrote \d+ rows to \w+")
```

+++
```python cell
helpdesk = db_project / "helpdesk.db"
def rows_of(name, i): return here.count_where(helpdesk, name, i)
modes = [("labels_merge", "merge, key id"), ("labels_append", "append, key source_guid"), ("labels_replace", "replace")]
table([[name, mode, here.count(helpdesk, name), rows_of(name, "T-03"), rows_of(name, "T-05"), rows_of(name, "T-27")]
       for name, mode in modes], headers=["table", "mode", "rows", "T-03 rows", "T-05 rows", "T-27 rows"],
      title="The three tables after the change", read="Read each row: what one mode kept of a changed (T-03), deleted (T-05) and new (T-27) ticket.")
check("rows: merge, append, replace", [here.count(helpdesk, n) for n, _ in modes], [26, 27, 25])
```

+++
**What it means:**

* `merge` replaced T-03's row (same `id`), added T-27 and kept T-05: a merge never removes a row.
* `append` kept the old T-03 row and added the new one beside it: the new body gave a new
  `source_guid`, so a new key. It is a history.
* `replace` holds exactly the 25 records of the store: T-05 is gone.

**Consequence:** choose the mode for the reader of the table. A dashboard of current labels wants
`merge` on the ticket's own id; an audit wants `append`; a mirror of the store wants `replace`.
With `merge` and the default key, a changed row would also stay twice, so carry the row's own id.

#### 🧪 Experiment 18.7 · A failed write, then `agac export`
- **What we test:** what happens to the answers when a table write fails.
- **What we do:** the dashboard team made its own table `ticket_board` with a column `owner` that
  must not be null. We add a fourth output into it and run.
- **What to look at:** the exit code and the message; then the model calls of the repair.

This failure is the result we want.

```python cell
here.sql(helpdesk, "CREATE TABLE ticket_board (source_guid TEXT, id TEXT, category TEXT, urgency TEXT, owner TEXT NOT NULL)")
here.add_to_workflow(db_project, "  - {action: classify, connection: helpdesk, table: ticket_board, carry: [id], key: [id]}\n")
calls_before = here.calls(store.usage(db_project, sandbox=False))
failed = agac("run", "-w", "triage", cwd=db_project, expect=1, show=False)
print(failed.find(r"Every action finished, but writing the outputs failed\. .*? agac export -w triage")[0])
print(failed.find(r"Problem: NOT NULL constraint failed: [\w.]+")[0])
```

+++
The answers are safe in the store. We give `owner` a default, then write the tables again:

```python cell
here.sql(helpdesk, "ALTER TABLE ticket_board DROP COLUMN owner",
         "ALTER TABLE ticket_board ADD COLUMN owner TEXT NOT NULL DEFAULT 'unassigned'")
here.key_lines(agac("export", "-w", "triage", cwd=db_project, expect=0, show=False), r"Wrote \d+ rows to \w+")
check("model calls of the repair", here.calls(store.usage(db_project, sandbox=False)) - calls_before, 0)
check("rows in ticket_board", here.count(helpdesk, "ticket_board"), 25)
```

+++
**What it means:** the actions finished and the store kept every answer; only the write failed, so
`agac run` ended with exit code 1 and named `agac export`. The export read the store and wrote the
four tables with no model call. `merge` and `replace` written twice give the same table, and
`append` adds nothing it already holds, so an export is safe to repeat.

**Consequence:** the store is the place of record, and a table is a view of it. A broken table
costs a fix and an export, never the model calls again.

```python cell hidden
here.data_path_diagram();
```

+++
How to read the diagram: grey boxes are data outside agac (the helpdesk database and its tables)
and the snapshot; the blue box is the LLM action; purple is the store. The first arrow happens on
the first run and on `--refresh-input` only. The last arrow happens at the end of a real run, or
when you call `agac export`; a sandbox run stops at the store.

+++
#### 🧭 Decision D18 · Why a database snapshot, three output modes, and no tables from a sandbox run?

| Option | What we gain | What it costs |
|---|---|---|
| Query the database on every run | Always the newest rows | A resumed run, or a batch collected the next day, sees other rows than it started with; the database is asked on every run |
| **Read the query once into a snapshot; read again only on `--refresh-input` (agac)** | Repeatable runs; sandbox and real runs read the same rows; a refresh costs calls only for new and changed rows (2 of 25 in 18.2) | The store is as old as the last refresh; someone must ask for new rows; a copy on disk |
| One write mode for every table (always replace) | Nothing to choose | No history for an audit; a merge on the ticket's id is impossible |
| **Three modes: merge, append, replace (agac)** | Each reader gets its shape: current label per id, a history, a mirror (26, 27 and 25 rows in 18.6) | You must choose the mode and the key; a wrong key keeps a changed row twice |
| Write tables from sandbox runs too | The write path is tested offline | Fake answers land in tables that people and dashboards read |
| **No table from a sandbox run; `agac export` reads only the real store (agac)** | A mock answer never reaches a real table | The write path needs a real run; offline, a run on `agac-provider` against a scratch database (18.5) |

**Choice:** a snapshot, three modes and no sandbox tables, because the store is the place of
record. The input that a run answered must stay the same until you ask for new rows, and a table
is a view of the store that you can always write again (18.7) without paying for answers.

**In production:** schedule `agac run --refresh-input` (for example in cron) so that nobody
forgets it, and point the outputs of test runs at a scratch connection. **The sign that would make
us change:** the source changes faster than the runs, so a snapshot is always old; or the query
returns more rows than a snapshot should copy. Then filter the query (for example by date), spread
the rows over several snapshot files (`files:`), or move to an event-driven pipeline.

+++
> **🎤 Say it in the interview**
> - **The problem:** the dashboard needs SQL tables, but the store keeps records as compressed
>   blobs, and a sandbox run must never put fake labels in front of people.
> - **Why it happened:** the store is agac's work file, built for resume and retry, not for readers.
> - **How agac solves it:** `outputs:` writes an action's answered records to a table after a run
>   that finished: `merge` on a key, `append` as a history, or `replace` as a mirror. A sandbox run
>   writes nothing, and `agac export` writes the tables again from the store with no model call.
> - **The limits I must admit:** a table's column types come from the first values written;
>   `merge` never deletes a row; the default key `source_guid` changes when a row changes. Only
>   SQLite ran here; the other databases need drivers.

<details><summary>❓ Check: which output keeps a ticket that the helpdesk deleted? (click)</summary>

`merge` and `append` keep it: neither ever removes a row. `replace` removes it, because the table
becomes the rows of the store, and the refresh forgot the deleted row (18.6: T-05).
</details>

```python cell
my_answer = None    # the mode for an audit table that must keep every answer ever written
check_answer("Mode for an audit table", my_answer, "append",
             "append never changes a row it holds, and a changed source row gets a new source_guid, so it is added beside the old one.")
```

+++
## 3. The shipped example

`examples/ticket_triage_warehouse` uses all of this with two tool actions (notebook 06). Its
README says to run `python seed_warehouse.py` first, which writes `warehouse.db`. We copy the
example and run it without the seed:

This failure is the result we want: a read-only connection does not create a missing database file.

```python cell
example = work / "ticket_triage_warehouse"
shutil.copytree(COURSE.parent.parent / "examples" / "ticket_triage_warehouse", example)
agac("run", "-w", "ticket_triage_warehouse", cwd=example, expect=1, tail=2)
```

+++
```python cell
run(sys.executable, "seed_warehouse.py", cwd=example, expect=0)
here.key_lines(agac("run", "-w", "ticket_triage_warehouse", cwd=example, expect=0, show=False), r"Wrote \d+ rows to \w+")
show_file(example / "agent_workflow/ticket_triage_warehouse/agent_config/ticket_triage_warehouse.yml",
          root=example, lines=(43, 56))
```

+++
How to read the outputs: `route` (a tool) goes to `ticket_routing` with `merge` on the ticket's
own `ticket_id`; `classify` goes to `triage_log` as a history (`append`); `digest`, a tool with
`granularity: File` that counts the tickets per team, goes to `routing_digest` with `replace`, so
the table always holds one row. Its README then adds a refund ticket:

```python cell
here.sql(example / "warehouse.db", "INSERT INTO tickets VALUES (6, 'Refund', 'I want a refund')")
here.key_lines(agac("run", "-w", "ticket_triage_warehouse", "--refresh-input", cwd=example, expect=0, show=False), r"Wrote \d+ rows to \w+")
print(here.sql(example / "warehouse.db", "SELECT ticket_id, team, escalation FROM ticket_routing ORDER BY ticket_id"))
print(here.sql(example / "warehouse.db", "SELECT tickets, teams FROM routing_digest"))
```

+++
**What it means:** the tool `route_ticket` adds the optional field `escalation` for a refund. The
table had no such column; the write added it, and the earlier rows hold null in it. `routing_digest`
still has one row, now counting 6 tickets.

+++
## Key points

1. A workflow reads its records from a `local` folder (the default `staging/`), one `api` GET
   request, or a `database` query through a named connection in `agent_actions.yml`.
2. A database query is read once into a snapshot; every run reads the snapshot until
   `agac run --refresh-input`, which answers only new and changed rows and forgets deleted ones.
   An `api` answer is kept too; `--refresh-input` and `--fresh` do not fetch it again.
3. `outputs:` writes an action's answered records to a table after a run that finished: `merge` on
   a key (default), `append` (a history) or `replace` (a mirror of the store).
4. A sandbox run writes no table, and `agac export` reads only the real store. After a failed
   write, fix the table and run `agac export`: no model call.

+++
## 🧠 Test yourself

1. Where does the `data_source` key go, and which three types does it take besides the default staging folder?
2. You add a row to the database and run `agac run -w triage`. Does `classify` answer it? Why?
3. After `--refresh-input`, T-02 has a new body. Why is it answered again, and what happens to its old answer?
4. Your `sql:` starts with `UPDATE`. What does agac do?
5. Why does `agac run --sandbox` write no output table?
6. A table write failed at the end of a run. What did you lose, and what do you run?
7. With `mode: merge` and the default key, a source row changes. How many rows does the table hold for it?

<details><summary>Answers</summary>

1. Under `defaults:` of the workflow. `local`, `api` and `database`.
2. No. The run reads the snapshot, which has not changed, so `classify` is `already complete`.
   Run with `--refresh-input` to read the query again.
3. Its record id comes from its content, so the changed row is a new record and is answered. The
   old record is no longer in the query, so it is forgotten.
4. It refuses the source before it reaches the database: a data source query must read (`SELECT`,
   `WITH`, `VALUES` or `TABLE`).
5. Its answers are the mock's fake answers, and a table is read by people and tools. The sandbox
   keeps its results in the sandbox store; `agac export` does not read it.
6. Nothing: every answer is in the store. Fix the cause, then `agac export -w triage` writes the
   tables with no model call.
7. Two: the changed row has a new `source_guid`, a new key, and `merge` never removes the old row.
   Carry the row's own id and set `key` to it.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
