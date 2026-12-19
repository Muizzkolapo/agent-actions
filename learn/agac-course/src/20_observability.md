# 20 · Observability

**Time:** about 45 minutes. **You need:** notebooks 03 (records and the store) and 10 (failures and retry).

**Questions this notebook answers:**

1. Where does agac write what happened in a run, and how do you choose how much the console shows?
2. What does a trace hold, and how do you find the prompt and the answer of one record?
3. How do you compare two runs of an action, and how do you know that a change is more than chance?
4. What does the dashboard (`agac docs`) show, and how do you read it without a browser?

**🔁 Review first** (notebooks 17 to 19):

1. What does `agac run --refresh-input` read again, and which records does it send to the model?
2. Which three write modes does an `outputs:` entry take, and which one keeps a history?
3. Where does a human review action store its decision for each record?

<details><summary>Answers</summary>

1. The query of a `type: database` source. Only new and changed rows are answered; rows that left
   the query are forgotten. An `api` source is not read again.
2. `merge` (the default), `append` and `replace`. `append` keeps a history: it never changes a row it holds.
3. In the record, under the review action's namespace: `review.hitl_status`, `review.user_comment`
   and `review.timestamp`.
</details>

```python cell
%run ../course_helpers/setup.py
import json, sqlite3
from IPython.display import Image, display
from course_helpers.extra import nb20 as here
work = fresh_workspace("20_observability")
```

+++
## 1. The run log

> **📌 Ask A6 · Logging: `--debug`, `-v`, `-q`, `logging:`, `events.json`, `errors.json`.** You can
> choose how much the console shows with `-q`, `-v` and `--debug` or with the `logging:` block, and
> find what a run did in its log files `events.json` and `errors.json` after the console is gone.
>
> **Why this section:** a failed run prints a short message. To fix the cause you need the details,
> also the next morning.

#### 🧪 Experiment 20.1 · A message that hides its fix
- **What we test:** what the console says when a workflow names a database whose driver is missing.
- **What we do:** the ticket project gets an output table on a Postgres connection (notebook 18). We
  run it as it is, then with `-v` (verbose).
- **What to look at:** the `Problem` line and the `Fix` line, then the same error with `-v`.

This failure is the result we want: it shows what the default console leaves out.

```python cell
logs = running_example.stage("first_action", work / "logs")
write_files(logs, {"agent_actions.yml": running_example.PROJECT_FILE + "connections:\n  warehouse:\n"
                   "    type: postgres\n    host: db.internal\n    dbname: analytics\n    user: loader\n"
                   "    password: ${WAREHOUSE_PASSWORD}\n"})
here.add_to_workflow(logs, "\noutputs:\n  - {action: classify, connection: warehouse, table: ticket_labels}\n")
secret = {"WAREHOUSE_PASSWORD": "not-a-real-one"}
agac("run", "-w", "triage", cwd=logs, env=secret, expect=1, tail=6)
```

+++
```python cell
verbose = agac("-v", "run", "-w", "triage", cwd=logs, env=secret, expect=1, show=False)
print(len(verbose.text.splitlines()), "lines. The part about the error:")
print("Exception Chain" + "\n".join(verbose.text.split("Exception Chain", 1)[1].splitlines()[:7]))
```

+++
**What it means:** the default message shows only the last cause, `No module named 'psycopg'`, and
a general `Fix` line. The verbose output shows the chain of errors: agac's own message says what to
do, `pip install 'agent-actions[postgres]'`. Both runs stopped before any model call (exit code 1).

**Consequence:** when a message does not say what to do, run it again with `-v`. We remove the output
again and look at a run that fails records:

```python cell
here.edit_workflow(logs, "\noutputs:\n  - {action: classify, connection: warehouse, table: ticket_labels}\n", "")
write_yaml(logs, "sandbox.yml", """
seed: 7
actions:
  classify:
    errors: {rate: 0.25, kinds: [rate_limit]}   # the scenario of notebook 01
""")
```

+++
#### 🧪 Experiment 20.2 · Four console levels, one run
- **What we test:** what `-q`, the default, `-v` and `--debug` show, and what the log files keep.
- **What we do:** the same sandbox run with 9 rate-limit failures, four times (with `--fresh`), once per flag.
- **What to look at:** the number of console lines, the progress lines (`Step 1/1`), the failure lines.

> **🤔 Predict first:** `--debug` promises "source file/line references". How many more lines than
> `-v` does it print?

```python cell
rows = []
for flag in ["-q", None, "-v", "--debug"]:
    result = agac(*([flag] if flag else []), "run", "-w", "triage", "--sandbox", "--fresh", cwd=logs, expect=3, show=False)
    lines = result.text.splitlines()
    rows.append([flag or "(none)", len(lines), sum("Step 1/1" in l for l in lines),
                 sum("(record " in l for l in lines), sum(".py" in l for l in lines)])
table(rows, headers=["flag", "console lines", "progress lines", "failure lines", "lines naming a .py file"],
      title="One failing run, four console levels", read="Every level shows the 9 failures; -v and --debug add the framework's own messages.")
check("-v and --debug print the same number of lines", rows[2][1] == rows[3][1], True)
```

+++
How to read it: `-q` (quiet) shows warnings and errors only, so the progress lines are gone. The
default adds the progress. `-v` (verbose) and `--debug` add more than a thousand lines of the
framework's own messages: paths it checked, prompts it built, traces it wrote.

⚠️ **Docs and code disagree.** `docs/reference/cli/index.md` and `agac --help` say that `--debug`
gives "verbose logging and the source file and line references". In v5.1.0, `--debug` printed as
many lines as `-v` (the table above), and no console line names a `.py` file. The source file and
line of each log line are in `events.json` (below), at every console level.

The console is gone after the run. Each run also writes two log files in `agent_io/logs/`
(`agent_io/sandbox/logs/` for a sandbox run): the **run log** `events.json`, with every event of
every level, and the **error log** `errors.json`, with the errors only. An **event** is one JSON
object per line: what happened, its level, the run id, the action, and where in agac's code.

```python cell
run_logs = logs / "agent_workflow/triage/agent_io/sandbox/logs"
print(sorted(p.name for p in run_logs.iterdir()))
print("events.json:", here.levels(run_logs / "events.json"))
print("errors.json:", here.levels(run_logs / "errors.json"))
first_error = here.events(run_logs / "errors.json")[0]
show_json({k: first_error[k] for k in ("event_type", "level", "message", "logger_name", "source_file", "source_line")}
          | {"run": first_error["meta"]["invocation_id"]}, title="The first event of errors.json")
check("error events in errors.json", len(here.events(run_logs / "errors.json")), 18)
```

+++
**What it means:** the run log kept every event of the last run, also the debug events that the
default console never shows. The error log kept the 18 error events: each of the 9 failed records
is reported twice, once by the action and once when its result is collected. The `source_file`
and `source_line` say where in agac the error was raised. Each new run moves the last run log to
`events.1.json` (by default the 5 runs before the last are kept); `--fresh` removes the old ones
(`agent_actions/logging/core/handlers/json_file.py`, `rotate_run_logs`).

**Consequence:** the console is for a person watching; the run log is for the investigation after.
`grep`, `jq` or the dashboard (section 3) read it.

The `logging:` block of `agent_actions.yml` sets the console level for every command in the project.
We set `WARNING` and, by mistake, a key that agac does not read:

```python cell
write_files(logs, {"agent_actions.yml": (logs / "agent_actions.yml").read_text()
                   + "logging:\n  level: WARNING        # the console level; the run log keeps every level\n"
                   + "  file:\n    path: my_run.log    # not a key agac reads\n"})
quiet = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=logs, expect=3, show=False)
here.key_lines(quiet, r"agent_actions: ignoring logging\.file\.path: .*?max_bytes\)")
print("progress lines:", len(quiet.lines("Step 1/1")), "| failure lines:", len(quiet.lines("(record ")))
```

+++
**What it means:** the console lost its progress lines and kept the warnings and the failures, as
with `-q`. agac read the block when it started and said on stderr that `logging.file.path`
configures nothing. Unlike other unknown keys of `agent_actions.yml` (notebook 02), a wrong key
under `logging:` is reported. A flag on the command line (`-q`, `-v`, `--debug`) wins over the block
(`docs/reference/configuration/index.md`, `logging`).

<details><summary>❓ Check: a nightly job runs <code>agac -q run -w triage</code> and fails. Where do you find the reason of each failed record? (click)</summary>

a) Nowhere: `-q` dropped it. b) In the console output and in `agent_io/logs/errors.json`. c) Only in
`agent_io/logs/events.json` with `--debug`.

**b** is right. `-q` keeps warnings and errors, so the failures are in the console (Experiment 20.2),
and the error log keeps every error event of the run whatever the console level. **a** is wrong: `-q`
hides only the progress and info lines. **c** is wrong: `events.json` keeps every level on every run;
`--debug` changes only the console.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** a failed run gave a short message that hid its fix, and the console was gone by
>   the next morning.
> - **Why it happened:** the console is tuned for a person watching: it shows progress and the last
>   cause, not the framework's own details.
> - **How agac solves it:** every run writes a run log (`events.json`, every level, with the source file
>   and line) and an error log (`errors.json`); `-q`, `-v` or `logging: level:` choose only what the
>   console shows, and `-v` shows the chain of errors.
> - **The limits I must admit:** `--debug` adds nothing to `-v` on the console in v5.1.0; the logs keep
>   only the last runs (5 before the last by default), and `--fresh` removes them.

+++
## 2. A trace for every call

> **📌 Ask J3 · Traces, labels, `--diff`, `--stats`, `compare:`, `@compare_metric`.** You can read the
> trace of one record (its prompt, context and answer), label runs, compare two runs record by record
> (`--diff`), decide with `--stats` whether a change is more than chance, set the comparison in a
> `compare:` block, and add a metric of your own with `@compare_metric`.
>
> **Why this section:** the team changes a prompt and wants to know two things: what changed for each
> record, and whether the change is real or luck.

We need answers that follow the prompt, so the mock will not do. `here.definitions_model` runs behind
a local model server (`StubModel`, notebook 01): it guesses a category from the first word it knows,
unless the prompt defines the categories; then it uses the definitions. `classify` also observes
`source.id`, which its prompt does not print, so the id goes to the context block (notebook 02).

```python cell
project = running_example.stage("first_action", work / "traces")
model = StubModel(here.definitions_model).start()
here.use_local_model(project, model)
here.edit_workflow(project, "observe: [source.subject, source.body]", "observe: [source.subject, source.body, source.id]")
agac("run", "-w", "triage", "--label", "baseline", cwd=project, expect=0, tail=3)
```

+++
The team asks: "why did T-01, a double charge, get `technical`?" The store has the answer, but not
the question that produced it.

This failure is the result we want: the record alone cannot answer it.

```python cell
t01 = next(r for r in store.records(project, "classify", sandbox=False) if r["content"]["source"]["id"] == "T-01")
show_json({"source_guid": t01["source_guid"], "classify": t01["content"]["classify"]}, title="The stored record of T-01")
```

+++
A **trace** is the row that agac writes for each call: the prompt it built, the context block, the
response, the model and the run, written before the call goes out. `agac traces` reads them:

```python cell
agac("traces", "-w", "triage", "-A", "classify", "--record", t01["source_guid"], cwd=project, expect=0)
```

+++
The prompt names only the four categories; the model's guess came from the word "plan" in the
message. Now we can fix the prompt for a reason. `agac traces` has no `--limit`; `--list` prints one
line per trace instead of the text:

```python cell
agac("traces", "-w", "triage", "-A", "classify", "--list", cwd=project, expect=0, tail=3)
```

+++
A **label** is a name you give a run with `--label`. We add the definitions to the prompt, then
answer `classify` again with the label `definitions` (an edit alone re-runs nothing, notebook 11):

```python cell
prompt_file = project / "prompt_store" / "triage.md"
prompt_file.write_text(prompt_file.read_text().replace("Give the category", here.DEFINITIONS + "Give the category"))
show_file(prompt_file, root=project)
agac("run", "-w", "triage", "--rerun", "classify", "--label", "definitions", cwd=project, expect=0, tail=3)
agac("traces", "-w", "triage", "--runs", cwd=project, expect=0)
```

+++
#### 🧪 Experiment 20.3 · Two runs, record by record
- **What we test:** what changed between the two labelled runs.
- **What we do:** `--diff baseline definitions` with `--stat` (the summary), then for T-01 alone.
- **What to look at:** how many of the 24 answers changed, and the prompt and answer of T-01.

```python cell
stat = agac("traces", "-w", "triage", "-A", "classify", "--diff", "baseline", "definitions", "--stat", cwd=project, expect=0)
check("answers that changed", stat.find(r"(\d+) answer changed")[0], "12")
agac("traces", "-w", "triage", "-A", "classify", "--diff", "baseline", "definitions", "--record",
     t01["source_guid"], cwd=project, expect=0, head=24)
```

+++
**What it means:** the diff paired the records of the two runs by `source_guid` (the id from the
content, notebook 03) and found 24 changed prompts and 12 changed answers. For T-01 it shows the
added definitions and the answer that moved from `technical` to `billing`.

**Consequence:** a prompt change is no longer a guess about "better". You see each record it moved,
in both directions. You do not yet know whether 12 changed answers is more than luck.

A trace is written for every call, also for a tool action. We add a small tool `route` (notebook 06)
that names the team of each category:

```python cell
write_files(project, {"tools/route.py": """
    from agent_actions import udf_tool

    TEAMS = {"billing": "Billing desk", "technical": "Engineering support", "account": "Account services", "spam": "none"}


    @udf_tool()
    def route_ticket(data):
        return {"team": TEAMS[data["classify"]["category"]]}
    """, "schema/triage/route.yml": "name: route\nfields:\n  - {id: team, type: string, required: true}\n"})
```

+++
```python cell
here.add_to_workflow(project, """
  - name: route
    kind: tool
    impl: route_ticket
    intent: "Send each ticket to its team"
    dependencies: [classify]
    schema: route
    context_scope:
      observe: [classify.category]
""")
agac("run", "-w", "triage", cwd=project, expect=0, tail=2)
agac("traces", "-w", "triage", "--vendor", "tool", "--list", cwd=project, expect=0, tail=2)
agac("traces", "-w", "triage", "-A", "route", "--record", t01["source_guid"], cwd=project, expect=0)
```

+++
⚠️ **Docs and code disagree.** `docs/guides/troubleshooting.md` ("Debugging with Prompt Traces")
says: "Prompt traces exist only for LLM actions. Tool actions do not generate prompt traces." In
v5.1.0 the tool `route_ticket` wrote 24 traces, with vendor `tool` and the tool's name as the
model, as `docs/reference/data-io/prompt-traces.md` says. Its "prompt" is a fixed placeholder; the
context and the response hold the tool's input and output.

#### 🧪 Experiment 20.4 · Is the change real?
- **What we test:** which of the measured changes are more than chance.
- **What we do:** `--diff baseline definitions --stats`.
- **What to look at:** the `change` column, and the `corrected` p-value of each metric.

> **🤔 Predict first:** 12 of the 24 answers changed. Will `--stats` call the change of
> `field.category` significant? And the change of `answer.length`?

```python cell
agac("traces", "-w", "triage", "-A", "classify", "--diff", "baseline", "definitions", "--stats", cwd=project, expect=0)
```

+++
How to read the table:

* A **pair** is one record in both runs. Each **metric** gets one value per pair: `answer.length`,
  `answer.empty`, `answer.parse_error`, and `field.<name>` for each schema field.
* `A` and `B` are the rate, the mean or the most common value in each run. `effect` is the change,
  with its 95% interval (none for a label).
* `p` is the chance of a change this large if the prompt changed nothing. Many metrics are tested at
  once, so agac corrects the p-values (Benjamini-Hochberg). A change is named (`up`, `down`, `better`,
  `worse`) only when the **corrected p-value** is below 0.05.

**What it means:** `field.category` moved (`up`): its shares of values changed by more than chance.
But "up" says nothing about right or wrong; agac does not know the correct labels. `answer.length`
also moved, by about one character: significant and meaningless. A test says that a change is
unlikely to be chance, not that it is better.

We tell agac what "better" means with a metric of our own. A function decorated with
**`@compare_metric`** in the tools folder scores one record: here, whether the category is the one a
person gave. It reads the id from the context block that the trace stored:

```python cell
gold = {ticket: label["category"] for ticket, label in running_example.gold().items()}
write_files(project, {"tools/gold_labels.json": gold, "tools/metrics.py": """
    import json
    from pathlib import Path

    from agent_actions import compare_metric

    GOLD = json.loads((Path(__file__).parent / "gold_labels.json").read_text())


    @compare_metric(kind="boolean", description="The category is the one a person gave", direction="higher_is_better")
    def correct(record):
        return record["answer"]["category"] == GOLD[record["context"]["source"]["id"]]
    """})
```

+++
The action's **`compare:` block** names the metric and sets the rules of the comparison: here a margin
of 5 points for every rate with a direction, and a gate that fails when a metric gets worse:

```python cell
here.edit_workflow(project, "      observe: [source.subject, source.body, source.id]\n",
                   "      observe: [source.subject, source.body, source.id]\n"
                   "    compare:\n      metrics:\n        - name: metric.correct\n"
                   "      margin: 0.05          # a rate may move 5 points the bad way\n"
                   "      fail_on: worse        # exit 1 when a metric with a direction gets worse\n")
better = agac("traces", "-w", "triage", "-A", "classify", "--diff", "baseline", "definitions", "--stats",
              cwd=project, expect=0, show=False)
print("\n".join(line for line in better.text.splitlines() if "metric" in line or "margin" in line))
check("metric.correct, A and B", better.find(r"metric\.correct boolean 24 \S+ (\S+) (\S+)")[0], ("58.3%", "95.8%"))
```

+++
`metric.correct` went from 58.3% to 95.8% right: `better`, with a corrected p-value of 0.0117,
below 0.05, and `non-inferior` (the whole interval is on the good side of the margin). The same gate in the other
direction is a CI check that catches a regression:

This failure is the result we want: a change that makes the labels worse must stop the job.

```python cell
worse = agac("traces", "-w", "triage", "-A", "classify", "--diff", "definitions", "baseline", "--stats",
             cwd=project, expect=1, show=False)
print("\n".join(line for line in worse.text.splitlines() if "metric.correct" in line or "fail-on" in line))
few = agac("traces", "-w", "triage", "-A", "classify", "--diff", "baseline", "definitions", "--stats",
           "--grep", "billing", "--grep-in", "response", cwd=project, expect=2, show=False)
print(few.find(r"\d+ pairs: too few for a test \(at least \d+\)")[0], "|", few.find(r"Error: [^\n]*?at least \d+")[0])
```

+++
**What it means:** with the runs swapped, `metric.correct` is `worse` (and `inferior`: the whole
interval is past the margin), and the gate exits 1. With a
filter that keeps only the pairs whose answer mentions `billing`, 8 pairs are left: under 20 pairs
agac shows the effects without a test, and the gate exits 2, because a gate that judged nothing must
not pass. 24 tickets is just above that floor.

**Consequence:** "better" is defined in code you review (the metric and its direction), the decision
is a statistic over pairs, and a CI step can run it on every prompt change.

The mock has a trace too. Two sandbox runs of the same prompt, one labelled `mock-1`, one `mock-2`:

```python cell
agac("run", "-w", "triage", "--sandbox", "--label", "mock-1", cwd=project, expect=0, show=False)
agac("run", "-w", "triage", "--sandbox", "--rerun", "classify", "--label", "mock-2", cwd=project, expect=0, show=False)
agac("traces", "-w", "triage", "-A", "classify", "--sandbox", "--diff", "mock-1", "mock-2", "--stat", cwd=project, expect=0)
```

+++
⚠️ **Docs and code disagree.** `docs/reference/cli/traces.md` ("Is the Change Real?") says: "A
sandbox run answers at random, so its statistics test the connections, not the prompt." The mock is
not random: the two sandbox runs gave the same 24 answers (`24 unchanged`), because its answer depends
on the action, the prompt text and the attempt. The conclusion stands: its statistics test the
wiring, not the prompt.

The labels live in the store, in the table `run_label` that notebook 18 found missing from the docs:

```python cell
with sqlite3.connect(project / "agent_workflow/triage/agent_io/store/triage.db") as db:
    print(db.execute("SELECT run_id, label FROM run_label ORDER BY created_at").fetchall())
```

<details><summary>❓ Check: a teammate says "the new prompt is better: --stats shows <code>field.category</code> went <code>up</code>". What do you answer? (click)</summary>

`up` says only that the shares of the categories moved by more than chance; `field.category` has no
direction, because agac does not know which category is right. "Better" needs a metric with a
direction, such as `metric.correct` from a `@compare_metric` function that compares with labels a
person gave. Here that metric did go `better` (58.3% to 95.8%), so the teammate is right for another
reason than the one given.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** we changed a prompt and could not say why one answer was wrong, what the change
>   moved, or whether 12 changed answers out of 24 was luck.
> - **Why it happened:** the store keeps answers, and an answer without its prompt cannot be audited;
>   a single accuracy number hides which records moved and how sure we are.
> - **How agac solves it:** a trace row for every call (LLM and tool) with its prompt, context, answer
>   and config; labelled runs; `--diff` pairs the records of two runs by `source_guid`; `--stats` runs a
>   paired test per metric with a correction; `compare:` and `@compare_metric` say what "better" means
>   and turn it into a CI gate.
> - **The limits I must admit:** a test needs at least 20 pairs; significant is not better
>   (`answer.length` moved by one character); the metric is only as good as the labels behind it;
>   traces store the prompts, so they hold whatever personal data the prompts hold.

+++
## 3. The dashboard

> **📌 Ask J7 · The dashboard: `agac docs`.** You can build and serve the dashboard of a project, say
> what it shows, and read its data without a browser.
>
> **Why this section:** the CLI answers one question at a time; a team lead wants one page with the
> workflows, the runs and the comparison of two runs.

The **dashboard** is a web site that `agac docs` builds from the project and serves on `127.0.0.1`. We
start it on a free port, in the background:

```python cell
docs = here.DocsServer(project).start()
catalog = json.loads((project / "artefact" / "catalog.json").read_text())
print("artefact/:", sorted(p.name for p in (project / "artefact").iterdir()))
print("catalog.json holds:", ", ".join(sorted(catalog)))
```

+++
`agac docs` wrote `artefact/catalog.json` (the workflows, actions, prompts, schemas, tools, a part of
the run logs) and `artefact/runs.json` (the run history), then served the site. The site reads these
files, and asks the server for one thing it cannot read from a file: the comparison of two runs, at
`/api/compare`. We call it with plain HTTP:

```python cell
report = docs.get("/api/compare?workflow=triage&action=classify&a=baseline&b=definitions")
def shown(v): return round(v, 3) if isinstance(v, float) else v
table([[m["name"], m["kind"], shown(m["a"]), shown(m["b"]), round(m["p_corrected"], 4), m["change"], m["verdict"]] for m in report["metrics"]],
      headers=["metric", "kind", "A", "B", "corrected p", "change", "verdict"], title="/api/compare, baseline → definitions",
      read="The same numbers as agac traces --diff --stats: the CLI and the dashboard share one computation.")
cli = json.loads(agac("traces", "-w", "triage", "-A", "classify", "--diff", "baseline", "definitions", "--stats", "--json",
                      cwd=project, expect=0, show=False).out)
check("the dashboard and the CLI agree", [m["p_corrected"] for m in report["metrics"]], [m["p_corrected"] for m in cli["metrics"]])
```

+++
A person sees it in a browser. A headless Chromium, driven by Playwright from Node.js, clicks
**Runs**, then **Compare runs**, picks the action and compares (the default runs are `previous` and
`current`, here `baseline` and `definitions`):

```python cell
picture = here.screenshot_compare(docs, "classify", work / "compare_runs.png")
if picture:
    display(Image(filename=str(picture), width=900))
docs.stop()
model.stop()
```

+++
How to read the picture: one row per metric, as in the CLI table; the dot and bar show the effect and
its 95% interval around zero (the thin line); the badges are the `change` and the margin `verdict`. A
click on a row lists the records whose value changed. The left menu leads to the other views: the
workflows and their graph, the runs, the data, the prompts and schemas, and the logs (the events of
the run logs).

**Not tested here:** the other views were not opened; `agac docs test` (browser tests that need
their scripts in the project) was not run.

<details><summary>❓ Check: you put a copy of the dashboard (the site and its <code>artefact/</code> files) on a plain web server. Which view stops working? (click)</summary>

The Compare runs view (and the Tuning view). The other views read `catalog.json` and `runs.json`,
which are files. The comparison is computed by the `agac docs` server at `/api/compare`, from the
store; a copy served another way shows a note in place of the table
(`docs/reference/cli/utilities.md`, "Compare runs"). **Not tested here:** we did not serve a copy.
</details>

+++
#### 🧭 Decision D20 · Why a trace for every call, labelled runs, and a statistical comparison?

| Option | What we gain | What it costs |
|---|---|---|
| Log only errors and counts | Little storage; nothing personal in the logs | "Why did T-01 get `technical`?" has no answer: the prompt is gone |
| **A trace row for every call, LLM and tool, with prompt, context, answer and config (agac)** | Any answer can be audited (Experiment 20.3); two runs can be compared later with no model call; the dashboard and the CLI read the same rows | Store space (kept compressed, with retention); the prompts' personal data is stored too |
| Compare two runs by eye, or by one accuracy number | Quick | 12 changed answers look like progress; one number hides which records moved and how sure we are |
| **Labelled runs, paired by `source_guid`, a test per metric with a correction, metrics you define, a gate (agac)** | Each record is its own control, so ticket-to-ticket noise cancels; "more than chance" is a number; "better" is your code (`metric.correct`: 58.3% → 95.8%); CI can stop a regression (exit 1) | At least 20 pairs; significant is not better (`answer.length`); a metric needs correct labels; the sandbox's statistics test only the wiring |

**Choice:** traces for every call and a paired statistical comparison, because an LLM workflow
changes by prompt edits, and each edit needs two answers: what it moved, record by record, and whether
the movement is real. Both need the old prompt and answer, so agac keeps them.

**In production:** save the baseline run to a file (`--save-run baseline.json.gz`) and run the gate
in CI on every prompt change; keep the `compare:` block in the workflow, so the gate needs no flags.
**The sign that would make us change:** the store grows faster than retention cleans it, or the
prompts hold data that must not be kept. Then shorten retention, keep traces for a sample, or send
traces to a system with access control.

+++
## Key points

1. Each run writes `events.json` (every event, every level) and `errors.json` (errors only) in
   `agent_io/logs/`; the console level comes from `-q`, `-v`, `--debug` or `logging: level:`. `-v`
   shows the chain of errors that the default hides; `--debug` printed the same as `-v`.
2. A trace is written for every call, LLM and tool: prompt, context, response, model, run.
   `agac traces --record` shows one record's; `--list` and `--runs` list them.
3. `--label` names a run; `--diff A B` pairs the records of two runs by `source_guid`; `--stats` tests
   each metric over the pairs (20 pairs at least) and corrects for many tests; `compare:` and
   `@compare_metric` define "better" and a gate (exit 1 worse, exit 2 too few pairs).
4. `agac docs` builds `artefact/catalog.json` and `runs.json` and serves the dashboard; its Compare
   runs view uses `/api/compare`, the same computation as `agac traces --stats`.

+++
## 🧠 Test yourself

1. A run failed with a message that does not say what to do. What do you try first?
2. What is the difference between `events.json` and `errors.json`, and which one depends on `-q`?
3. Where do you find the exact prompt that produced one record's answer?
4. Why does `--diff` pair records by `source_guid` and not by their position?
5. `--stats` says `answer.length` went `down` with a corrected p-value of 0.004. Is the new prompt better?
6. What does a `@compare_metric` function receive, and what must it never do?
7. Your CI gate exits 2. What does it mean?
8. Name one cost of keeping a trace for every call.

<details><summary>Answers</summary>

1. Run it again with `-v`: the verbose output shows the chain of errors, where agac's own message
   (here the `pip install` hint) sits.
2. `events.json` keeps every event of every level; `errors.json` keeps the errors only. Neither
   depends on `-q`: the flags change only the console.
3. In its trace: `agac traces -w triage -A classify --record <source_guid>`.
4. The id comes from the record's content, so the same ticket has the same id in both runs; a
   position changes when the input order or a filter changes.
5. Not from this line. The test says the change is unlikely to be chance, not that it is good.
   Define "better" with a metric and a direction (for example `metric.correct`).
6. The parsed answer and the context block of one record. It must be pure: no model call, the same
   value every time.
7. Too few pairs to judge (under 20, or under `min_pairs`): a gate that judged nothing must not pass.
8. Store space; or: the prompts' personal data is kept in the store.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
