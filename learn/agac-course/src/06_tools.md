# 06 · Tools

**Time:** about 45 minutes. **You need:** notebooks 04 and 05.

**Questions this notebook answers:**

1. Which values should code decide instead of a model, and how does a tool action do it?
2. When does a tool need all the records at once, and what happens to a record's id then?
3. How does a tool get its settings, write a file, and keep a sandbox run away from real files?
4. How do you check something that shows only across many records?
5. What does agac check in your tool code before a run, and what can it not see?

```python cell
%run ../course_helpers/setup.py
import runpy
from course_helpers.extra import nb06 as here
work = fresh_workspace("06_tools")
project = running_example.stage("data_flow", work / "triage")
```

+++
## 🔁 Review first

1. You run `agac run -w triage --sandbox` twice, and you change nothing between the runs. What
   does the second run send to the mock?
2. `draft_reply` reads `classify.category`. Which two places in its YAML must name `classify`?
3. A guard has `on_false: filter`, another has `on_false: skip`. What happens to a record whose
   condition is false, in each case?

<details><summary>Answer</summary>

1. Nothing. Each action prints `already complete`: the store holds an answer for every record,
   so agac calls nothing again.
2. `context_scope.observe` (the field) and `dependencies:` (the action). agac does not infer a
   dependency from `observe`; preflight refuses the workflow and names the missing dependency.
3. `filter` removes the record: the later actions do not see it. `skip` does not run the action
   on the record, and the record goes on to the later actions with its content.
</details>

+++
## 1. The team and the deadline

> **📌 Ask E1 · Record tools: `kind: tool`, `impl`, `@udf_tool`.** You can write a Python
> function that agac runs once for each record as a tool action, register it with `@udf_tool`,
> name it in the workflow with `impl`, and say which values belong in a tool and not in a prompt.
>
> **Why this section:** after `classify`, each ticket needs a team and a first-reply deadline.
> The team's policy already fixes both: the team comes from the category, the deadline from the
> plan (`tier`). A model should not guess a rule that is already written down.

The policy is the seed file of notebook 04: read its blocks `teams` and `first_reply_hours`
below. A first attempt asks a model. The LLM action `assign` reads the category, the plan and
the policy. Its schema allows only the four team names of the policy, and a whole number of hours:

```python cell
show_file(project / "seed_data/policy.yml", root=project)
here.add_assign_llm(project)            # the prompt Assign and schema/triage/assignment.yml
show_file(project / "schema/triage/assignment.yml", root=project)
here.set_action(project, """
  - name: assign
    intent: "Pick the team and the first-reply deadline from the policy"
    dependencies: [classify]
    prompt: $triage.Assign
    schema: assignment
    context_scope:
      observe: [classify.category, source.tier, seed.policy]
""")
```

+++
#### 🧪 Experiment 6.1 · A model guesses a written rule
- **What we test:** whether an LLM action gives the team and the deadline that the policy gives.
- **What we do:** a sandbox run, then we compare the 24 answers of `assign` with the policy,
  applied to the same record's category and plan.
- **What to look at:** how many teams and deadlines agree with the policy, and the model calls.

> **🤔 Predict first:** the prompt holds the whole policy. How many of the 24 teams agree with it?

This failure is the result we want: it shows the problem.

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, tail=5)
llm = here.agreement(store.records(project, "assign"))
llm_calls = store.usage(project)["actions"]["assign"]["calls"]
table([[sum(r["team ok"] for r in llm), sum(r["hours ok"] for r in llm), llm_calls]],
      headers=["teams that agree with the policy", "deadlines that agree", "model calls of assign"],
      title="The LLM action assign, 24 records", read="Each count is out of 24. Every answer passed the schema.")
t04 = next(r for r in llm if r["id"] == "T-04")
print(f"T-04 ({t04['category']}, {t04['tier']}): assign said {t04['team']!r} and {t04['hours']} hours;",
      f"the policy says {t04['policy team']!r} and {t04['policy hours']} hours")
```

+++
**What it means:** every answer passed the schema, because a wrong team name is still one of the
four allowed names. Most answers disagree with the policy. Be fair to models: the mock does not
read the prompt's meaning, so these counts say nothing about a real model's accuracy. A real
model would agree far more often. But three things stay true for any model:

* `assign` costs one model call for each record (`agac usage` counted them), for a value that
  a dictionary lookup gives for free.
* "Agrees most of the time" is not "always", and the schema cannot tell a wrong team from a
  right one.
* A sandbox run cannot test the model's answer, only the wiring around it.

**Consequence:** a value that follows from a fixed rule over fields the record already has
belongs in code.

### The same job as a tool action

A **tool action** (`kind: tool`) runs a Python function instead of calling a model. **impl**
names the function. The decorator **@udf_tool** (from `agent_actions`) registers the function
under its name, so agac can find it. A **record tool** is a tool action that agac calls once for
each record, the default.

agac finds tool files in the folders that `tool_path` names in `agent_actions.yml`. The ticket
project does not set it, so agac uses the default, `tools/`, and searches its subfolders too.
This course puts the tools of the workflow `triage` in `tools/triage/`:

```python cell
assign_file = here.write_tool(project, "assign")
show_file(assign_file, root=project)
print("tool_path in agent_actions.yml:", "tool_path" in (project / "agent_actions.yml").read_text())
```

+++
The function gets one record as a dict: one key for each namespace it observes (`classify`,
`source`, `seed`), each holding the observed fields. It returns the output fields, which the
schema checks. It is plain Python, so you can call it without agac, as a unit test would:

```python cell
assign_team = runpy.run_path(str(assign_file))["assign_team"]
one_record = {"classify": {"category": "spam"}, "source": {"tier": "free"}, "seed": {"policy": here.policy()}}
print(assign_team(one_record))
```

+++
Now `assign` becomes a tool action. It keeps its name, its schema and its `context_scope`; it
loses its prompt:

```python cell
here.set_action(project, """
  - name: assign
    kind: tool
    impl: assign_team
    intent: "Pick the team and the first-reply deadline from the policy"
    dependencies: [classify]
    schema: assignment
    context_scope:
      observe: [classify.category, source.tier, seed.policy]
""")
agac("run", "-w", "triage", "--sandbox", "--rerun", "assign", cwd=project, expect=0, tail=5)
```

+++
`--rerun assign` answers the records of `assign` again under its new definition (notebook 11
explains why an edit alone re-runs nothing). `classify` keeps its answers, so both runs judge
the same categories.

```python cell
tool = here.agreement(store.records(project, "assign"))
tool_calls = store.usage(project)["actions"]["assign"]["calls"] - llm_calls   # usage adds up all runs
t04_tool = next(r for r in tool if r["id"] == "T-04")
table([["LLM action", sum(r["team ok"] for r in llm), sum(r["hours ok"] for r in llm), llm_calls, t04["team"]],
       ["tool action", sum(r["team ok"] for r in tool), sum(r["hours ok"] for r in tool), tool_calls, t04_tool["team"]]],
      headers=["assign as", "teams that agree", "deadlines that agree", "model calls", "T-04 team"],
      title="Before and after, the same 24 records", read="The tool agrees with the policy on every record, and calls no model.")
check("teams that agree, tool", sum(r["team ok"] for r in tool), 24)
```

+++
**What it means:** the tool gives the policy's team and deadline for all 24 records, with no
model call. In the run's output, the line `✓ assign` has no `(agac-provider/mock)`: no model
answered, and the tool run added no call to `agac usage`, which counts only model calls.

**Consequence:** a sandbox run runs a tool's own code. So the sandbox now tests the rule
itself, not only the wiring: if the policy or the code is wrong, the sandbox run shows it.

<details><summary>❓ Check: which values should a tool decide? (click for the answer)</summary>

a) The team of a ticket whose category is known. b) A one-sentence summary of the ticket.
c) The first-reply deadline, from the plan. d) Whether the customer sounds angry.

**a** and **c**: each follows from a written rule over fields the record already has. **b**
and **d** need the meaning of the text, which only a model can read; a tool that guesses them
with keywords is a worse model.
</details>

> **🎤 Say it in the interview**
> - **The problem:** we asked a model for the team and the deadline, although the policy fixes
>   both. Each record cost a call, and nothing could tell a wrong team from a right one.
> - **Why it happened:** a prompt was the only tool we used, so a rule became a guess.
> - **How agac solves it:** a tool action runs a Python function in the same graph, with the same
>   `context_scope`, schema check and outcome per record. `@udf_tool` registers it, `impl` names
>   it, and the sandbox runs its real code, so the rule is tested offline.
> - **The limits I must admit:** the code is mine to maintain and test. A tool cannot read
>   meaning; a keyword tool that guesses a category is a bad model, not a rule.

+++
## 2. Work on all the records at once

> **📌 Ask E2 · FILE tools, `FileUDFResult`, `source_index`, lineage.** You can write a tool
> that reads all the records of a file at once, say with `source_index` which input each output
> belongs to, and explain what that does to a record's id and its lineage.
>
> **Why this section:** the support desk wants the tickets of each team numbered, the shortest
> deadline first, and a count of tickets per team. A record tool sees one ticket, so it can
> neither number nor count them.

The **granularity** of a tool action says how agac calls it: `record` (the default) once for
each record, `file` once for all the records of an input file. A **FILE tool** gets a list
with one item for each record; each item holds the observed fields as flat keys
(`item["team"]`, not `item["assign"]["team"]`).

The first try counts the tickets per team and returns one new dict per team:

```python cell
show_file(here.write_tool(project, "queues_plain"), root=project)
here.set_action(project, """
  - name: team_load
    kind: tool
    impl: team_load
    granularity: file
    intent: "Count the tickets of each team"
    dependencies: [assign]
    schema: {team: string, tickets: integer, ids: string}
    context_scope:
      observe: [assign.team, source.id]
""")
```

+++
#### 🧪 Experiment 6.2 · A new dict has no record behind it
- **What we test:** what agac does with rows that a FILE tool makes from nothing.
- **What we do:** a sandbox run with the tool above.
- **What to look at:** the exit code and the message about `team_load`.

This failure is the result we want.

```python cell
plain = agac("run", "-w", "triage", "--sandbox", cwd=project, expect=1, show=False)
print(plain.find(r"FILE tool 'team_load' returned plain dict .*? with source_index\.")[0])
print(plain.find(r"\d+ completed, \d+ failed")[0], "| exit code", plain.code)
```

+++
**What it means:** agac must know which record each output belongs to: that decides the
output's id and its lineage (the list of actions the record went through, notebook 03).
A plain new dict does not say it, so agac refuses the whole output. No record of `team_load`
succeeded, so the run exits 1.

**FileUDFResult** is the answer: a FILE tool returns a list of outputs, each with its `data`
and its **source_index**, the position of the input it belongs to:

| `source_index` | What agac does with the output |
|---|---|
| a number `i` | It belongs to input `i`: same record id (`source_guid`), lineage extended |
| a list `[i, j]` | Inputs `i` and `j` are folded into one row, which keeps the id of the first |
| `None` | No single input made it: a new record, with a new id and a new lineage |

`team_load` makes new rows, so its `source_index` is `None`. A second FILE tool, `order_queue`,
numbers the tickets of each team and gives each number to the input it belongs to:

```python cell
show_file(here.write_tool(project, "queues"), root=project)
here.set_action(project, """
  - name: order_queue
    kind: tool
    impl: order_queue
    granularity: file
    intent: "Number the tickets of each team, the shortest deadline first"
    dependencies: [assign]
    schema: {queue_position: integer}
    context_scope:
      observe: [assign.team, assign.reply_within_hours, source.id]
""")
```

+++
#### 🧪 Experiment 6.3 · Two FILE tools, two kinds of identity
- **What we test:** what `source_index` does to the id and the lineage of an output.
- **What we do:** a sandbox run, then we compare ticket T-03 at `assign`, its record at
  `order_queue`, and one row of `team_load`.
- **What to look at:** the number of records, the `source_guid`, the length of the lineage.

> **🤔 Predict first:** `team_load` gets 24 records. How many does it store, and does any of them
> keep a ticket's `source_guid`?

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, tail=4)
at = {a: store.records(project, a) for a in ["assign", "order_queue", "team_load"]}
t03 = {a: next(r for r in at[a] if r["content"]["source"]["id"] == "T-03") for a in ["assign", "order_queue"]}
row = at["team_load"][0]
rows = [[a, len(at[a]), r["source_guid"][:8] + "…", len(r["lineage"]), r.get("aggregated_by", "—"), ", ".join(r["content"])]
        for a, r in [("assign", t03["assign"]), ("order_queue", t03["order_queue"]), ("team_load", row)]]
table(rows, headers=["action", "records stored", "source_guid", "lineage length", "aggregated_by", "namespaces in content"],
      title="T-03 at assign and order_queue, and one row of team_load",
      read="order_queue keeps T-03's id and adds one step to its lineage; team_load's row is a new record.")
check("T-03 keeps its id", t03["order_queue"]["source_guid"], t03["assign"]["source_guid"])
```

+++
```python cell hidden
here.lineage_diagram();
```

+++
How to read the table and the diagram:

* **Grey** boxes are records, **green** boxes tool actions that run Python. The **purple** box
  holds the new records that `team_load` stored.
* `order_queue` returned `source_index: i` for each ticket. Each of its 24 records keeps the
  ticket's `source_guid`, and its lineage grows by one step (`classify`, `assign`, `order_queue`).
  Its `content` still holds `source`, `classify` and `assign`, so a later action can read them.
* `team_load` returned `source_index: None`. Its 4 rows are new records: a new `source_guid`, a
  lineage of one step, and `aggregated_by: team_load`. Their `content` holds only `team_load`:
  the tickets' fields differ between the inputs, so no field of one ticket is on the row.

**Consequence:** choose `source_index` by the question "does this output stand for one input?".
A sort, a filter, a number per record: yes, keep the id. A count, a sum, a report: no, `None`.
A FILE tool has one more cost: an error in it fails every record of its file, as Experiment 6.2
showed.

<details><summary>❓ Check: a FILE tool removes duplicate tickets and returns the kept ones, each as an output with <code>source_index</code> = its position. Do the kept tickets keep their ids? (click)</summary>

Yes. A number names the input the output belongs to, so each kept ticket keeps its
`source_guid` and its lineage, and later actions can still read its earlier fields. A dropped
ticket is named by no output: agac stores it as `unprocessed`, with the reason
`tool_missing_record` (`docs/reference/tools/index.md`, "Record Identity and Lineage").
</details>

**Not tested here:** the reason `tool_missing_record` and the list form `[i, j]` come from the
docs page and the code (`registry.py`, `FileUDFResult`), not from a run in this notebook.

+++
## 3. Settings, side effects and sandbox runs

> **📌 Ask E3 · `args:` and `terminal: true` sinks.** You can give a tool its settings from the
> workflow with `args:`, mark a tool that exists for its side effect with `terminal: true`, and
> say what agac refuses about each.
>
> **Why this section:** the support desk reads a queue file, `queue/queue.json`. A tool must
> write it, and the folder must be a setting, not a path inside the code.

**args** is a mapping in a tool action; agac passes each entry to the function as a keyword
argument. A **sink** is a tool action that exists for its side effect (a file, a message); you
mark it `terminal: true`. A terminal action has no schema, passes its records on unchanged, and
no action may depend on it. Here is the sink, with a mistake in `args` on purpose:

```python cell
show_file(here.write_tool(project, "export"), root=project)
here.set_action(project, """
  - name: export_queue
    kind: tool
    impl: export_queue
    granularity: file
    terminal: true
    intent: "Write the queue file for the support desk"
    dependencies: [order_queue]
    args: {output_folder: queue}
    context_scope:
      observe: [source.id, assign.team, assign.reply_within_hours, order_queue.queue_position]
""")
```

+++
#### 🧪 Experiment 6.4 · `args` must fit the function
- **What we test:** whether agac checks `args` against the function's parameters.
- **What we do:** `agac inspect` with `output_folder`, then with `output_dir`, then a run.
- **What to look at:** the exit code, the message, and the file the run writes.

This failure is the result we want.

```python cell
wrong = agac("inspect", "-w", "triage", cwd=project, expect=1, show=False)
print(wrong.find(r"Action 'export_queue': args names .*?It takes: \w+\.")[0])
here.edit_workflow(project, "args: {output_folder: queue}", "args: {output_dir: queue}")
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, tail=4)
print("written:", sorted(str(p.relative_to(project)) for p in (project / "queue").glob("*")))
here.set_action(project, here.AFTER_EXPORT)       # an action that reads the sink (see below)
print(agac("inspect", "-w", "triage", cwd=project, expect=1, show=False).find(r"Action 'after_export' depends on [^.]+\.")[0])
here.remove_action(project, "after_export")
```

+++
**What it means:** preflight compared `args` with the parameters of `export_queue` and refused
the name `output_folder` before any call. With `output_dir`, the sink wrote `queue/queue.json`.
A relative path in `args` is relative to the folder you run `agac` in, here the project root.
The last line comes from a test: we added an action `after_export` with
`dependencies: [export_queue]`, and preflight refused it, because a sink passes on no output of
its own. Then we removed it.

> **📌 Ask E7 · `is_sandbox_run()`.** You can explain why a tool that writes its own files can
> spoil real data in a sandbox run, and make it write elsewhere with `is_sandbox_run()`.
>
> **Why this section:** agac keeps its own output of a sandbox run apart (notebook 02), but not a
> file that a tool writes itself. The queue file is such a file.

To see the danger, the project needs a real run with real answers. A real run on the mock would
give the same answers as the sandbox, so we cannot see what changes. `StubModel` (notebook 01)
stands in for a good model: `here.gold_answer` gives `classify` the correct labels of the 24
tickets. A run without `--sandbox` uses it; a sandbox run still uses the mock.

```python cell
server = StubModel(here.gold_answer).start()
here.use_local_model(project, server)
agac("run", "-w", "triage", cwd=project, expect=0, tail=3)
real_before = here.queue_rows(project)["T-01"]
print("queue/queue.json after the real run, T-01:", real_before)
```

+++
#### 🧪 Experiment 6.5 · A sandbox run overwrites the real queue file
- **What we test:** what a sandbox run does to a file that a tool writes itself.
- **What we do:** a sandbox run after the real run, then we read `queue/queue.json` again.
- **What to look at:** the team of T-01 ("Charged twice this month", a billing ticket) in the file.

> **🤔 Predict first:** the sandbox keeps its store and its logs apart. Does the queue file keep
> the real run's rows?

This failure is a problem, not a wanted result.

```python cell
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=project, expect=0, tail=3)
sandbox_after = here.queue_rows(project)["T-01"]
table([["after the real run", real_before["team"], real_before["queue_position"]],
       ["after the sandbox run", sandbox_after["team"], sandbox_after["queue_position"]]],
      headers=["queue/queue.json", "T-01 team", "T-01 queue_position"], title="The same file, two runs",
      read="The sandbox run replaced the real row with a row built from the mock's category.")
check("the sandbox run changed T-01's team", sandbox_after["team"] != real_before["team"], True)
```

+++
**What it means:** the real run put T-01 in the `Billing desk`, as its category `billing` says.
The fresh sandbox run wrote the same path from the mock's answers, so the file the support desk
reads now holds mock data. agac moved its own output to `agent_io/sandbox/` and the sandbox
store, but it does not know where a tool writes.

The function **is_sandbox_run** from `agent_actions` returns `True` in `agac run --sandbox`,
`agac retry --sandbox` and `agac sandbox check`, and `False` in a real run. The sink asks it,
and writes beside the real file in a sandbox run:

```python cell
show_file(here.write_tool(project, "export_safe"), root=project)
agac("run", "-w", "triage", "--rerun", "export_queue", cwd=project, expect=0, show=False)
agac("run", "-w", "triage", "--sandbox", "--rerun", "export_queue", cwd=project, expect=0, show=False)
real, mock = here.queue_rows(project)["T-01"], here.queue_rows(project, "queue/sandbox")["T-01"]
table([["queue/queue.json (real run)", real["team"]], ["queue/sandbox/queue.json (sandbox run)", mock["team"]]],
      headers=["file", "T-01 team"], title="After the fix: a real run, then a sandbox run",
      read="The real file keeps the real run's team; the sandbox run writes its own file.")
check("the real file keeps T-01 at the Billing desk", real["team"], "Billing desk")
server.stop()
```

+++
**Consequence:** a tool that writes outside agac's folders must ask `is_sandbox_run()`, or a
test run can replace real data. The other way is to not run the tool at all in a sandbox run:
`stub: true` for the action in `sandbox.yml` (notebook 12). Then the test does not cover the
tool's code.

<details><summary>❓ Check: why did the real run on the mock (no <code>--sandbox</code>) not show this problem? (click)</summary>

A run on `agac-provider` without `--sandbox` gets the mock's answers too: the same action, the
same prompt text and the same attempt give the same answer. Its queue file would hold the same
rows as the sandbox run's, so an overwrite changes nothing you can see. The danger appears with
a real model, whose answers differ from the mock's. That is why this section used `StubModel`.
</details>

> **🎤 Say it in the interview**
> - **The problem:** a sink wrote the queue file at a fixed path. A sandbox run, meant as a safe
>   test, replaced the real file with rows built from mock answers.
> - **Why it happened:** agac keeps its own outputs apart in a sandbox run, but it cannot know
>   which files a tool writes itself.
> - **How agac solves it:** `args:` keeps the path in the workflow, preflight checks `args`
>   against the function, `terminal: true` marks a side effect that nothing may read, and
>   `is_sandbox_run()` lets the tool write elsewhere in a test.
> - **The limits I must admit:** the safety is the tool author's job: agac does not stop a tool
>   from writing anywhere. A relative path depends on the folder agac runs in.

+++
## 4. Checks across records

> **📌 Ask E4 · Check tools: `agac.check_distinct`, `check_distribution`, `check_length_spread`.**
> You can add a shipped check that measures one field across all the records of a file, read its
> `passed`, `value` and `limit`, and say what happens to the records when it fails.
>
> **Why this section:** a broken prompt can send every ticket to one category. Each answer alone
> is valid, so no schema notices; only the whole file shows it.

We make the mock answer `billing` for every ticket. In the scenario file, `pin` sets a field of
an action's answer to one fixed value (notebook 12 explains scenarios):

```python cell
write_yaml(project, "sandbox.yml", """
seed: 7
actions:
  classify:
    pin: {category: billing}     # a broken prompt: every ticket is billing
""")
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=project, expect=0, tail=3)
categories = store.answers(project, "classify", "category")
print(sum(c == "billing" for c in categories.values()), "of", len(categories), "tickets are billing")
teams = store.answers(project, "assign", "team")
print(sum(t == "Billing desk" for t in teams.values()), "of", len(teams), "tickets went to the Billing desk")
```

+++
The run exits 0: every answer passed the schema, and every ticket went to the Billing desk.

A **check tool** is a FILE tool that agac ships: it measures one field across the records of a
file and writes `passed`, the measured `value` and the `limit` on each record. You write no
code: `impl` names the check and `args` gives its settings. `assign` now depends on the check,
so it runs only on records that passed. agac refuses a dependency that `context_scope` does not
use, so `assign` also observes `category_mix.passed`:

```python cell
here.set_action(project, """
  - name: category_mix
    kind: tool
    impl: agac.check_distribution
    granularity: file
    intent: "No category holds more than half of the tickets"
    dependencies: [classify]
    args: {field: classify.category, max_share: 0.5}
    context_scope:
      observe: [classify.category]
""")
here.edit_workflow(project, "dependencies: [classify]\n    schema", "dependencies: [classify, category_mix]\n    schema")
here.edit_workflow(project, "seed.policy]", "seed.policy, category_mix.passed]")
```

+++
#### 🧪 Experiment 6.6 · A check sees what no single record shows
- **What we test:** whether `agac.check_distribution` stops a file where one category holds
  every ticket.
- **What we do:** a sandbox run with the same scenario, then one with the `happy` scenario.
- **What to look at:** the exit code, the check's message, and what happens to `assign`.

This failure is the result we want.

```python cell
pinned = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=project, expect=1, show=False)
print(pinned.find(r"CheckFailedError: (agac\.check_distribution .*?outside the limit)")[0])
print(*pinned.lines("○ assign"), sep="\n")
pinned_counts = store.dispositions(project)["category_mix"]
print("category_mix:", pinned_counts["failed"], "failed of", pinned_counts["total"])
agac("run", "-w", "triage", "--sandbox", "--fresh", "--scenario", "happy", cwd=project, expect=0, tail=2)
mix = store.records(project, "category_mix")[0]["content"]["category_mix"]
table([["pin: billing", pinned.find(r"is ([\d.]+) of them")[0], pinned.code, "skipped"],
       ["happy (the mock's own answers)", mix["value"], 0, f"{len(store.records(project, 'assign'))} records"]],
      headers=["scenario", "share of the most common category", "exit code", "assign"],
      title="The same check, two scenarios", read="max_share is 0.5: above it, the check fails every record of the file.")
```

+++
**What it means:** the check counted the most common category over the 24 records. With the
pin, the share was 1.00, above `max_share: 0.5`, so the check failed every record of the file.
No record of `category_mix` succeeded, so the run exits 1, and `assign`, which depends on it,
was skipped. With the mock's own answers, the share stays under the limit and the check passes.

The two other check tools measure the replies. We add them, read the three verdicts, and run:

```python cell
for name, impl, args in [("reply_openers", "agac.check_distinct", "{field: draft_reply.reply, first_words: 2, min_ratio: 0.7}"),
                         ("reply_lengths", "agac.check_length_spread", "{field: draft_reply.reply, max_ratio: 3}")]:
    here.set_action(project, f"""
  - name: {name}
    kind: tool
    impl: {impl}
    granularity: file
    intent: "The replies differ in their openings and lengths"
    dependencies: [draft_reply]
    args: {args}
    context_scope:
      observe: [draft_reply.reply]
""")
agac("run", "-w", "triage", "--sandbox", "--scenario", "happy", cwd=project, expect=0, tail=2)
```

+++
```python cell
verdicts = [[a, impl, *[store.records(project, a)[0]["content"][a][k] for k in ("value", "limit", "passed")]]
            for a, impl in [("category_mix", "check_distribution"), ("reply_openers", "check_distinct"),
                            ("reply_lengths", "check_length_spread")]]
table(verdicts, headers=["action", "check", "value", "limit", "passed"], title="Three checks on the mock's answers",
      read="distribution: the largest share (at most the limit); distinct: the share of distinct openings (at least); spread: longest / shortest (at most).")
```

+++
How to read the three checks (`agent_actions/utils/udf_management/checks.py`):

* `check_distribution` fails when one value holds more than `max_share` of the records.
* `check_distinct` fails when fewer than `min_ratio` of the records hold a distinct value; with
  `first_words: 2` it compares only the first two words, so it finds replies that all open the
  same way.
* `check_length_spread` fails when the longest value is more than `max_ratio` times the
  shortest (in words, or `unit: chars`).
* `on_fail: fail` is the default. `on_fail: warn` logs a warning, writes `passed: false` and
  passes the records on, so a guard such as `category_mix.passed == true` can filter them.

**Not tested here:** `on_fail: warn`; the line above comes from the code (`_verdict` in
`checks.py`).

**Consequence:** a check tool measures what a schema or a per-record rule cannot: the shape of
the whole file. It measures only the records that reach it; a record that failed earlier is not
counted (`docs/reference/tools/index.md`, "Check Tools").

<details><summary>❓ Check: the check fails with <code>on_fail: fail</code>. You run <code>agac retry</code>. What happens? (click)</summary>

The check fails again. `agac retry` measures the same stored answers, so the share is the same.
The fix is upstream: change the action that writes the field (for example the prompt of
`classify`), then answer its records again with `agac run --rerun classify`
(`docs/reference/tools/index.md`, "Check Tools").
</details>

+++
## 5. What agac reads in your tool code

> **📌 Ask E5 · `list-udfs`, `validate-udfs`, the DAG-fit preflight.** You can list the tools agac
> finds, check that every `impl` names a registered function, and explain which mistakes in tool
> code preflight catches before a run, and which it cannot see.
>
> **Why this section:** a tool is code that agac did not write. A typo or a missing field in it
> should stop the run before the first model call, not after.

`agac list-udfs -u tools` lists the functions that `@udf_tool` registered under a folder:

```python cell
agac("list-udfs", "-u", "tools", cwd=project, expect=0)
```

+++
It lists the four tools of the project, with their module (`triage.assign`) and the first line
of their docstring. The shipped check tools are not in it.

`agac validate-udfs` checks that every `impl` of a workflow names a registered function. We
misspell `assign_team` on purpose (this failure is the result we want):

```python cell
here.edit_workflow(project, "impl: assign_team", "impl: assign_teams")
agac("validate-udfs", "-w", "triage", "-u", "tools", cwd=project, expect=1, head=4)
here.edit_workflow(project, "impl: assign_teams", "impl: assign_team")
```

+++
The **DAG-fit preflight** is the part of the check before the run that reads each tool's source
code and compares the keys it returns with the required fields of its schema. It runs in
`agac inspect`, `run`, `retry` and `validate-udfs`.

#### 🧪 Experiment 6.7 · Preflight reads the tool's code
- **What we test:** whether preflight catches a tool that leaves out a required field on one path.
- **What we do:** we change `assign_team` so that a spam ticket gets no team: first in the
  function itself, then hidden in a helper function. Each time, `agac inspect`, then a run.
- **What to look at:** which version preflight refuses, and what the other one costs.

> **🤔 Predict first:** the schema requires `team`. Which of the two versions does preflight see?

This failure is the result we want.

```python cell
show_file(here.write_tool(project, "assign_branch"), root=project)
branch = agac("inspect", "-w", "triage", cwd=project, expect=1, show=False)
print(branch.find(r"assign: output schema requires 'team' .*? at run time\.")[0])
```

+++
Now the same `if`, moved into a helper function (this failure is a problem: preflight misses it):

```python cell
show_file(here.write_tool(project, "assign_helper"), root=project)
helper = agac("inspect", "-w", "triage", cwd=project, expect=0, show=False)
hidden = agac("run", "-w", "triage", "--sandbox", "--rerun", "assign", "--scenario", "happy", cwd=project, expect=3, tail=3)
missing = store.dispositions(project)["assign"]["failed"]
print("the reason:", hidden.find(r"Output schema validation failed for UDF 'assign_team' at root: '\w+' is a required property")[0])
spam = sum(c == "spam" for c in store.answers(project, "classify", "category").values())
table([["`if` in the tool", branch.code, "refused before any call", "—"],
       ["`if` in a helper", helper.code, f"exit {hidden.code}", f"{missing} (the mock's {spam} spam tickets)"]],
      headers=["version", "agac inspect", "agac run", "records that failed"], title="One bug, two places",
      read="Preflight follows the returned dict inside the tool only; a dict built by a helper is checked record by record at run time.")
check("failed records = spam tickets", missing, spam)
```

+++
**What it means:** preflight read `assign_team`, saw the dict start as a literal, and saw that
`team` is set only inside an `if`. It refused the workflow before any call and named the line.
When a helper builds the dict, preflight cannot follow it and makes no claim. The schema check
still catches each bad record at run time, but only after the calls before it were paid for.

**Consequence:** write tools so that preflight can read them: build the returned dict as a literal
in the tool, and set every required field on every path.

<details><summary>❓ Check: <code>agac validate-udfs</code> passes. Can a tool action still fail every record at run time? (click)</summary>

Yes. `validate-udfs` checks that each `impl` names a registered function, that names are unique,
that files import, and the same preflight as `inspect`. It does not run the function: a
`KeyError` on a missing field, a wrong policy key, or a dict built by a helper (Experiment 6.7)
shows only when records run (`docs/reference/cli/tools.md`, "Limitation").
</details>

We put the correct tool back:

```python cell
here.write_tool(project, "assign")
agac("run", "-w", "triage", "--sandbox", "--rerun", "assign", "--scenario", "happy", cwd=project, expect=0, tail=2)
```

+++
```python cell hidden
here.tools_diagram();
```

+++
How to read the diagram: the **blue** box is the LLM action `classify`. The **pink** box is the
check tool: it reads all 24 records at once, and the arrow `passed` says that `assign` runs only
on records that passed it. The **green** boxes are tool actions: `assign` runs once for each
record, `order_queue` and `team_load` once for the whole file, and `export_queue` is the sink
that writes `queue/queue.json`. No green box calls a model.

> **🎤 Say it in the interview**
> - **The problem:** tool code is code agac did not write: a typo in `impl` or a field missing on
>   one path would fail records after paid calls.
> - **Why it happened:** a tool is plain Python; only reading its source can show what it returns.
> - **How agac solves it:** `list-udfs` shows what was registered, `validate-udfs` checks every
>   `impl`, and the DAG-fit preflight reads each tool's returned dict and refuses a required field
>   set only on some paths. Check tools measure what no single record shows.
> - **The limits I must admit:** preflight follows only a dict built as a literal in the tool; a
>   helper, a loop over unknown names or a spread hides it. Then only the run-time schema check
>   catches the bad records.

+++
#### 🧭 Decision D8 · Why let code decide what code can decide, and why two tool granularities?

| Option | What we gain | What it costs |
|---|---|---|
| Every decision in a prompt | One mechanism; the model can weigh anything | A call per record for a dictionary lookup; a wrong value passes the schema (Experiment 6.1); the sandbox cannot test the logic |
| Code outside agac: a script reads the store after the run | Any code, any library | Not in the graph: no outcome per record, no retry, no lineage, no schema check, and the sandbox does not run it |
| **Tool actions in the graph, at two granularities (agac)** | The rule is exact, free and tested in the sandbox (6.1); the same schema check, outcome per record and preflight as an LLM action (6.7); `file` granularity adds cross-record work and check tools, with explicit identity (6.3, 6.6) | Python to maintain; preflight reads only simple tool code; a FILE tool sees only the records that reach it, and one error fails its whole file (6.2) |
| One granularity only | A smaller API | `record` only cannot number, count or compare records; `file` only makes every tool manage ids, and one bad record fails all |

**Choice:** tool actions at two granularities, because a value that follows from a written rule
should be exact, cost nothing and be tested offline, and because some rules need one record while
others need them all. `record` is the default: its failures stay small. `file` must say, with
`source_index`, what each output stands for, so ids and lineage stay true.

**In production:** tools grow as the rules grow, and some of them call services. **The sign that
would make us change:** most actions of a workflow become tools, or tools need many stubs and
`is_sandbox_run()` branches to test. Then the workflow is really a program with a few model calls,
and a code-first pipeline that calls the model fits it better.

+++
## Key points

1. A value that follows from a written rule over fields the record already has (the team, the
   deadline) belongs in a tool action: `kind: tool`, `impl`, a function with `@udf_tool` in
   `tools/`. It is exact, calls no model, and the sandbox runs its real code (24 of 24 here).
2. `granularity: file` gives a tool all the records of a file. It returns `FileUDFResult`, and
   `source_index` says what each output stands for: a number keeps that input's id and lineage,
   `None` makes a new record. A plain new dict is refused.
3. `args:` gives a tool its settings, checked against the function before the run.
   `terminal: true` marks a sink that nothing may read. A tool that writes its own files must
   ask `is_sandbox_run()`, or a sandbox run replaces real data with mock data.
4. Check tools (`agac.check_distribution`, `check_distinct`, `check_length_spread`) measure one
   field across the file; with `on_fail: fail` they fail every record of the file, and the actions
   that depend on them do not run.
5. `list-udfs` shows the registered tools, `validate-udfs` checks every `impl`, and the DAG-fit
   preflight refuses a required field set on only some paths, when the dict is a literal in the
   tool. A dict built by a helper is checked only at run time.

+++
## 🧠 Test yourself

1. Give two reasons to compute the team in a tool rather than ask a model, even a good one.
2. What does a record tool receive, and how does it read the plan of the ticket?
3. A FILE tool returns `[{"team": "Billing desk", "tickets": 6}]`. What does agac do, and what
   should the tool return?
4. What is the difference between `source_index: 3` and `source_index: None`?
5. Why must a terminal action have no readers?
6. A sink writes `report.csv` at the project root. What goes wrong in a sandbox run, and what is
   the fix?
7. `agac.check_distribution` fails with `on_fail: fail`. What happens to the records, and to the
   actions that depend on the check?
8. Preflight passed, but 5 records of a tool failed with "'team' is a required property". How can
   that be?

<details><summary>Answers</summary>

1. Any two of: it is exact (the policy is the rule); it costs no model call; the schema cannot tell
   a wrong team from a right one; the sandbox runs the tool's code, so the rule is tested offline.
2. One dict with a key for each observed namespace; the plan is `data["source"]["tier"]`.
3. agac refuses it ("returned plain dict"): every record of the action fails. Return
   `FileUDFResult` with `source_index: None` for each new row.
4. `3`: the output belongs to input 3 and keeps its id and lineage. `None`: a new record, with a
   new id, a lineage of one step and `aggregated_by`.
5. It passes on no output of its own (it has no schema), so there is nothing to read; preflight
   refuses an action that depends on it.
6. The sandbox run writes the same file from mock answers and replaces the real one. Make the tool
   write elsewhere when `is_sandbox_run()` is true, or stub it in `sandbox.yml`.
7. Every record of the file fails at the check; the actions that depend on it are skipped for those
   records. If no record of the check passed, the run exits 1.
8. The tool sets `team` only on some paths, and a helper builds the dict, so preflight could not
   read it. The run-time schema check failed the records that took the other path.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
