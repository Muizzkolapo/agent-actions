# 15 · Branches, includes and loops

**Time:** about 45 minutes. **You need:** notebooks 05 (guards, routes and joins) and 14
(versions and voting).

**Questions this notebook answers:**

1. How do you write a group of actions once and use it in a workflow, once or several times?
2. How do you send only the records whose check failed through the same actions again?
3. What does agac turn a branch or a loop into before the run, and why?
4. What can Jinja do in a workflow file, and where do you see what it rendered?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb15 as here
import json, shutil, yaml
work = fresh_workspace("15_branches_includes_loops")
server = StubModel(here.writer).start()          # a stand-in writer model; stopped at the end
project = here.reply_project(work / "triage", server)
```

+++
**🔁 Review first** (notebooks 12–14):

1. Which file does `agac sandbox check` compare a sandbox run with?
2. Which exit code of `agac run` means that a batch is still open?
3. You add `versions: range: [1, 3]` to `classify`. Why does `{{ classify.category }}` in another
   prompt now fail pre-flight?

<details><summary>Answer</summary>

1. `sandbox_expected.yml` (or `sandbox_expected.<workflow>.yml`): the expected exit code, scenario
   counts, and status and record counts of each action.
2. Exit code 4: the run is paused while a batch is open.
3. No action is named `classify` any more: the instances are `classify_1`, `classify_2` and
   `classify_3`. An action with `version_consumption: merge` reads them, and the others read it.
</details>

+++
## 1. Branch files and includes

> **📌 Ask D4 · Branch files and `- include:` (`as`, `inputs`, `override`, `remove`).** You can
> write a group of actions once in a branch file, put it in a workflow with `- include:`, bind its
> inputs, include it twice with `as:`, and change one copy with `override:` and `remove:`.
>
> **Why this section:** the team wants each reply checked before it goes out, and later sent back
> for a new draft when the check fails. Draft and check belong together: they are one unit.

The project is the ticket project of notebook 04 without `draft_reply`. That action moves into a
**branch file**: a YAML file in `branches/` that holds a group of actions written once. (In notebooks
05 and 14, a branch is a path of actions in the graph; a branch file is a group of actions written
once. The docs use the word for both.)

```python cell
show_file(project / here.BRANCH_FILE, root=project)
```

+++
How to read the branch file:

* `branch` is its name (the same as the file name); `description` says what it does.
* `inputs` are the actions outside the branch that it reads, each with a description.
* `outputs` are the branch actions that the workflow may read. Here only `check_reply`.
* `actions` are ordinary actions. `check_reply` is a tool action (Python code, notebook 06) that
  counts the words of the reply against `max_words: 90` in the team's policy (seed data). Its code
  is in `tools/check_reply.py`. `draft_reply` calls `writer`, a stand-in model on a local server.

**Assumption:** the stand-in `writer` writes 40 words, 140 for a ticket on the enterprise plan and
300 for T-10. When its prompt says "the last reply failed its check" with a number of words, it
writes half as many. A real model fixes a long reply less exactly; we need a writer that reads
its feedback, which the mock does not do.

An **include** is an entry `- include: <branch>` in the `actions:` list. It puts the actions of
the branch in its place. `inputs:` binds each input to an action of the workflow:

```python cell
here.append_to_workflow(project, "  - include: reply_round\n    inputs: {classify: classify, summarize: summarize}\n")
agac("inspect", "-w", "triage", cwd=project, expect=0, tail=5)
```

+++
#### 🧪 Experiment 15.1 · What the load makes of an include
- **What we test:** what the include entry is after the workflow loads.
- **What we do:** run the workflow, then read the **rendered workflow**: the file
  `artefact/rendered_workflows/triage.yml` that `agac run` writes with what it really ran.
- **What to look at:** the names of the actions, and the key `_include` of `draft_reply`.

> **🤔 Predict first:** does the rendered workflow still hold the line `- include: reply_round`?

```python cell
agac("run", "-w", "triage", cwd=project, expect=0, tail=8)
rendered = yaml.safe_load((project / here.RENDERED).read_text())
print("actions in the rendered workflow:", [a["name"] for a in rendered["actions"]])
show_json(next(a for a in rendered["actions"] if a["name"] == "draft_reply")["_include"], title="draft_reply, key _include")
```

+++
**What it means:** the include is gone. The load replaced it with the two branch actions, which
are now ordinary actions of the workflow: they have a status, records in the store and a line in
the run. Only the `_include` key remembers where they came from; `agac inspect` shows it as
`from branch reply_round`.

**Consequence:** everything you know about actions holds for branch actions: retry, reruns,
dispositions. And the workflow file stays short: one entry for the unit "draft, then check".

What did the check find? This is the problem that section 2 solves:

```python cell
first = here.checks(project, "check_reply")
failing = sorted(t for t, (passed, _) in first.items() if not passed)
table([[t, first[t][1], "no"] for t in failing], headers=["ticket", "words in the reply", "passed (limit 90)"],
      title="Replies that failed the check", read="Each of these replies is too long; nothing asks the writer again.")
check("replies that fail the check", len(failing), 6)
```

+++
#### 🧪 Experiment 15.2 · One branch, two instances
- **What we test:** how one branch file serves twice in one workflow, with a difference.
- **What we do:** in a copy, include `reply_round` twice: without `as:`, then with `as: email` and
  `as: chat`. The chat copy gets another prompt (`override:`) and no check (`remove:`).
- **What to look at:** the message, then the action names that `agac inspect` lists.

This failure is the result we want: two copies with one name would collide.

```python cell
copy = shutil.copytree(project, work / "instances")
here.append_to_workflow(copy, "  - include: reply_round\n    inputs: {classify: classify, summarize: summarize}\n")
twice = agac("inspect", "-w", "triage", cwd=copy, expect=1, show=False)
print(twice.find(r"includes branch 'reply_round' \(branches/reply_round.yml\) twice with the instance name 'reply_round'\. [^.]+\.")[0])
```

+++
```python cell
here.edit(copy, here.WORKFLOW_FILE, "  - include: reply_round\n    inputs: {classify: classify, summarize: summarize}\n\n"
          "  - include: reply_round\n", "  - include: reply_round\n    as: email\n    inputs: {classify: classify, summarize: summarize}\n\n"
          "  - include: reply_round\n    as: chat\n    override:\n      draft_reply: {prompt: $chat.Chat_Reply}\n    remove: [check_reply]\n")
write_files(copy, {"prompt_store/chat.md": "{prompt Chat_Reply}\nWrite a chat reply of one or two sentences to ticket "
                   "{{ source.id }}: {{ summarize.summary }}\n{end_prompt}\n"})
agac("inspect", "-w", "triage", cwd=copy, expect=0, tail=5)
agac("inspect", "action", "-w", "triage", "chat__draft_reply", cwd=copy, expect=0, head=5)
```

+++
**What it means:** with `as:`, each include is an **instance** of the branch: the load puts
`<as>__` in front of each action name (`email__draft_reply`, `chat__draft_reply`). Inside the
branch the short names still work: in the instance `chat`, `draft_reply` means `chat__draft_reply`
(the `Names` row). One tool file and one schema serve both instances; the chat copy's prompt
comes from its `override:`.

| Key | What it did here |
|---|---|
| `inputs` | Bound `classify` and `summarize` of the branch to the workflow actions of the same name |
| `as` | Gave each copy its own names: `email__…`, `chat__…` |
| `override` | Replaced the `prompt` of `draft_reply` in the chat copy only |
| `remove` | Left `check_reply` out of the chat copy |

**Consequence:** one change in `branches/reply_round.yml` changes every instance; a difference
between instances is written in the include entry, where a reviewer sees it.

<details><summary>❓ Check: a workflow action reads <code>email__draft_reply.reply</code>. Is that allowed? (click)</summary>

No. A workflow action reads only the `outputs` of a branch, here `check_reply`
(`email__check_reply`). The branch says which of its actions are its interface, like the public
functions of a Python module; `draft_reply` is internal.
</details>

**Not tested here:** the read rule above, and the rules that a branch file holds no Jinja and
includes no other branch, come from `docs/reference/configuration/branches.md`.

+++
> **🎤 Say it in the interview**
> - **The problem:** a group of actions that belongs together (draft, then check) was needed in
>   several places; copies drift apart and their names collide.
> - **Why it happened:** a workflow is a flat list of actions; nothing grouped them.
> - **How agac solves it:** a branch file holds the group once, with declared `inputs` and
>   `outputs`. `- include:` puts it in a workflow; `as:` makes named instances; `override:` and
>   `remove:` change one instance. The load turns all of it into ordinary actions.
> - **The limits I must admit:** a branch file is plain YAML (no Jinja) and cannot include another
>   branch. The final names (`chat__draft_reply`) are long, and the store and the logs use them.

+++
## 2. Loops

> **📌 Ask D5 · `- loop:` (`until`, `feedback`, `max_iterations`).** You can run a branch again
> for the records whose check failed, give each new round the check of the round before, stop a
> record when `until` holds, and bound the rounds with `max_iterations`.
>
> **Why this section:** 6 replies failed the check. Each needs a new draft that knows why the last
> one failed, and the 18 good replies must not be written again.

A **loop** runs a branch again for each record whose condition does not hold yet. Each new round
must read the check of the round before: that is its **feedback**. We add an input `prior` to the
branch and two lines to the prompt:

```python cell
here.edit(project, here.BRANCH_FILE, "  summarize: what the customer needs\n",
          "  summarize: what the customer needs\n  prior: the check of the round before (none in round 1)\n")
here.edit(project, here.BRANCH_FILE, "source.id, source.tier]", "source.id, source.tier, prior.*]")
here.edit(project, "prompt_store/triage.md", "words.\n{end_prompt}", "words.\n" + here.FEEDBACK + "{end_prompt}")
```

+++
Now the include entry becomes a `- loop:` entry:

```python cell
here.edit(project, here.WORKFLOW_FILE, "  - include: reply_round\n    inputs: {classify: classify, summarize: summarize}\n",
          "  - loop: reply_loop\n    include: reply_round\n    max_iterations: 2         # at most 2 rounds per record\n"
          "    inputs: {classify: classify, summarize: summarize}\n    feedback: {prior: check_reply}   # round k reads the check of round k-1\n"
          "    until: check_reply.passed == true   # a record leaves the loop when this holds\n"
          "    result: check_reply       # reply_loop holds the check of the last round\n")
```

+++
#### 🧪 Experiment 15.3 · Only the failed replies go round again
- **What we test:** which records each round answers, and what the loop name holds at the end.
- **What we do:** run the workflow with the loop (`--fresh` clears the run of section 1, notebook 11).
- **What to look at:** the record counts of each round, and T-03 and T-10.

> **🤔 Predict first:** round 1 answers 24 records and 6 fail the check. How many records does
> round 2 answer? T-10 starts at 300 words; does it pass in round 2?

```python cell
calls_before = server.count()
agac("run", "-w", "triage", "--fresh", cwd=project, expect=0, tail=14)
```

+++
How to read the output:

* `reply_loop_iter1__draft_reply 24 records`: round 1 is the branch with its actions renamed
  `reply_loop_iter1__…`.
* `Guard pre-filter for 'reply_loop_iter2__draft_reply': 6 passed … 18 sent elsewhere`: round 2
  has a guard that agac wrote: only a record whose check did not pass goes in. The 18 others are
  sent elsewhere: they skip the round on purpose, and are not lost.
* `reply_loop 24 records`: the action named after the loop gathers, for each record, the check of
  the last round that ran for it.

```python cell
second = here.checks(project, "reply_loop_iter2__check_reply")
final = here.checks(project, "reply_loop")
table([[t, first[t][1], second.get(t, ("—", "—"))[1], final[t][1], final[t][0]] for t in ["T-01", "T-03", "T-10"]],
      headers=["ticket", "words, round 1", "words, round 2", "reply_loop words", "reply_loop passed"],
      title="Three tickets through the loop", read="T-01 passed in round 1 and skipped round 2; T-03 passed in round 2; T-10 did not pass.")
check("writer calls of the loop (24 + 6)", server.count() - calls_before, 30)
check("records that still fail after 2 rounds", sorted(t for t, (ok, _) in final.items() if not ok), ["T-10"])
```

+++
**What it means:** round 2 wrote only the 6 failed replies, and its prompt held the reason (half the
words: T-03 went from 140 to 70). The writer was called 30 times, not 48. T-10 went from 300 to
150 words and still fails: after `max_iterations`, `reply_loop` holds the last check, with
`passed: false`.

**Consequence:** an action after the loop must read `reply_loop.passed` and treat a record that
never passed (send it to a person, for example). The loop does not hide it.

```python cell hidden
here.loop_diagram();
```

+++
How to read the diagram: a blue box is one round, an LLM action and its check tool (each round's
actions have their own names). The yellow box is the guard that agac wrote for round 2: only the 6
failed records pass it, and round 2 reads their check of round 1 as `prior`. The green box is the
action named after the loop, a tool that agac adds: it keeps, for each record, the check of the
last round that ran.

#### 🧪 Experiment 15.4 · The loop is unrolled before the run
- **What we test:** what the loop is when the workflow loads.
- **What we do:** read `agac inspect`, the detail of the round-2 action, and the rendered workflow.
- **What to look at:** the guard of round 2, and how many actions the rendered workflow holds.

```python cell
agac("inspect", "-w", "triage", cwd=project, expect=0, tail=4)
agac("inspect", "action", "-w", "triage", "reply_loop_iter2__draft_reply", cwd=project, expect=0, head=12)
names = here.rendered_actions(project)
print(len(names), "actions in the rendered workflow:", names)
check("actions after the load", len(names), 7)
```

+++
**What it means:** `agac inspect` shows the loop as one line, but the load **unrolled** it: it
wrote `max_iterations` copies of the branch, one per round, each with ordinary actions. Round 2
depends on the check of round 1, reads it as `prior` (the `Names` row) and has the generated guard
`NOT (reply_loop_iter1__check_reply.passed == true)`. Nothing loops at run time: the graph is fixed,
with 7 actions, before the first call.

#### 🧭 Decision D16 · Why branches and loops unrolled into a static graph?

| Option | What we gain | What it costs |
|---|---|---|
| Copy the actions by hand | Nothing new to learn | Copies drift; each copy's names and references are renamed by hand |
| Jinja macros only (section 3) | Text that writes text; any shape | No scope: a macro must write the full name of every action it reads; a mistake shows as broken YAML |
| **Branch files with includes (agac)** | A unit with declared inputs and outputs, short names inside, instances with `as:`; checked at load | One more file kind; long final names |
| A loop that runs while a condition holds, decided at run time | No limit; no unused rounds | The number of calls is unknown before the run; a round has no name, so no status, no resume, no retry per round |
| **A loop unrolled to `max_iterations` rounds (agac)** | Each round is an ordinary action: checked before the run, counted, resumed and retried like any action; the worst case of calls is known | A hard limit of 10 rounds; the rendered workflow grows with each round; a record that never passes needs its own handling |

**Choice:** branches and unrolled loops, because every guarantee of agac (the check before the run,
the record outcome, resume, retry) is built on a fixed graph of named actions. A loop that the load
unrolls keeps all of them; a run-time loop would lose them.

**In production:** watch how many records reach the last round and still fail. **The sign that
would make us change:** many records use every round, or the job needs more than 10 rounds. Then
the check or the prompt is wrong, or the task needs an agent that decides its own next step, and
you give up the checks before the run (Decision D2, notebook 02).

<details><summary>❓ Check: put the lines in the order agac handles a record that fails round 1 and passes round 2. (click)</summary>

Lines: (a) `reply_loop` stores the check of round 2 · (b) round 1 writes and checks the reply ·
(c) the guard of round 2 lets the record in · (d) round 2 writes a reply that reads `prior`.

**b, c, d, a.** The guard comes from `until` (`NOT (… passed == true)`), the feedback `prior` is the
check of round 1, and the loop name keeps the last check that ran.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** 6 of 24 replies failed a length check, and nothing asked the writer again.
> - **Why it happened:** a workflow runs each action once per record.
> - **How agac solves it:** `- loop:` runs a branch again for the records where `until` does not
>   hold, with the last check as `feedback`, up to `max_iterations`. The load unrolls it into
>   ordinary actions, so the 18 good replies were sent elsewhere and the writer was called 30 times.
> - **The limits I must admit:** at most 10 rounds; a record that never passes leaves the loop
>   with `passed: false`, and the next actions must handle it.

+++
## 3. Jinja in workflow files

> **📌 Ask A5 · Jinja in workflow files: `templates/` macros, `env()`, rendered workflows.** You
> can use `env()` and a macro from `templates/` in a workflow file, say when they render, and find
> what they rendered, also when the render fails.
>
> **Why this section:** T-10 needs a third round. The number of rounds is a setting that should
> change without editing the workflow, and the team writes the same kind of action again and again.

agac renders the workflow file with Jinja when it loads it, before it reads the YAML. `env(name,
default)` reads an environment variable at that moment. We let `REPLY_ROUNDS` set the rounds:

```python cell
here.edit(project, here.WORKFLOW_FILE, "    max_iterations: 2 ", "    max_iterations: {{ env('REPLY_ROUNDS', 2) }} ")
agac("inspect", "-w", "triage", cwd=project, expect=0, tail=2, env={"REPLY_ROUNDS": "3"})
too_many = agac("inspect", "-w", "triage", cwd=project, expect=1, show=False, env={"REPLY_ROUNDS": "11"})
print(too_many.find(r"'max_iterations:' must be a whole number from 1 to 10, got 11")[0])
```

+++
#### 🧪 Experiment 15.5 · A third round for T-10
- **What we test:** what happens to a finished loop when `REPLY_ROUNDS=3` adds a round.
- **What we do:** run with `REPLY_ROUNDS=3`; then answer again from the check of round 3.
- **What to look at:** the records of round 3, and what `reply_loop` holds for T-10.

> **🤔 Predict first:** round 3 is new, and only T-10 still fails. After a plain `agac run`, what
> does `reply_loop` hold for T-10?

This result is a problem, not a wanted failure.

```python cell
three = {"REPLY_ROUNDS": "3"}
calls_before = server.count()
plain = agac("run", "-w", "triage", cwd=project, expect=0, show=False, env=three)
for line in plain.lines("reply_loop_iter3__draft_reply  ") + plain.lines("Step 8/8"):
    print(line.strip())
print("T-10, round 3 check:", here.checks(project, "reply_loop_iter3__check_reply", env=three)["T-10"],
      "| T-10 in reply_loop:", here.checks(project, "reply_loop", env=three)["T-10"], "| writer calls:", server.count() - calls_before)
```

+++
Round 3 wrote a new reply for T-10 (one writer call, 75 words, passed). But `reply_loop` was
`already complete`, so it kept the check of round 2: the actions after the loop still see T-10
fail. A rerun from the check of round 3 (a tool: no model call) and the loop name repairs it:

```python cell
calls_before = server.count()
agac("run", "-w", "triage", "--rerun", "reply_loop_iter3__check_reply", cwd=project, expect=0, tail=4, env=three)
print("T-10 in reply_loop:", here.checks(project, "reply_loop", env=three)["T-10"], "| writer calls:", server.count() - calls_before)
check("records that fail after 3 rounds", sorted(t for t, (ok, _) in here.checks(project, "reply_loop", env=three).items() if not ok), [])
```

+++
**What it means:** a round added to a finished loop runs, but the loop name does not gather it:
in v5.1.0 a plain `agac run` leaves `reply_loop` stale. `--rerun reply_loop_iter3__check_reply`
answered the check of round 3 again (no model call) and the loop name below it. `--rerun reply_loop`
would also work, but it answers every round of every record again
(`docs/reference/configuration/loops.md`, "Run a Loop Again").

**Consequence:** after you change `max_iterations`, rerun from the new round (or from its check),
and read the loop name. And every command renders the workflow again: a read command without
`REPLY_ROUNDS=3` sees a loop of 2 rounds, as the next cell shows.

```python cell
for label, env in [("without REPLY_ROUNDS", None), ("with REPLY_ROUNDS=3", three)]:
    report = json.loads(agac("dispositions", "-w", "triage", "--json", cwd=project, expect=0, show=False, env=env).out)
    print(f"agac dispositions {label}: {len(report['actions'])} actions")
```

+++
#### 🧪 Experiment 15.6 · A macro from `templates/`, and a render that fails
- **What we test:** how a macro of `templates/` writes an action, and what agac keeps when the
  rendered text is not valid YAML.
- **What we do:** write a macro `ticket_action` and call it for `classify`; then forget the
  `| indent(2)` filter.
- **What to look at:** the message, and where the rendered text is saved.

A **macro** is a Jinja function that returns text. Every file in `templates/` is loaded, and its
macros can be called in a workflow file without an import:

```python cell
write_files(project, {"templates/triage.j2": """{# An LLM action that reads the ticket: the team writes many. #}
{% macro ticket_action(name, intent, prompt, schema) -%}
- name: {{ name }}
  intent: "{{ intent }}"
  prompt: $triage.{{ prompt }}
  schema: {{ schema }}
  context_scope:
    observe: [source.subject, source.body]
{%- endmacro %}
"""})
```

+++
```python cell
here.edit(project, here.WORKFLOW_FILE, '  - name: classify\n    intent: "Give each ticket a category and an urgency"\n'
          "    prompt: $triage.Classify\n    schema: classify\n    context_scope:\n      observe: [source.subject, source.body]\n",
          '  {{ ticket_action("classify", "Give each ticket a category and an urgency", "Classify", "classify") | indent(2) }}\n')
agac("inspect", "-w", "triage", cwd=project, expect=0, tail=4)
```

+++
The macro writes the same six lines as before. Now the same call without `| indent(2)`. This
failure is the result we want:

```python cell
here.edit(project, here.WORKFLOW_FILE, ' | indent(2) }}', ' }}')
broken = agac("inspect", "-w", "triage", cwd=project, expect=1, head=8)
print("your file, line 18:", (project / here.WORKFLOW_FILE).read_text().splitlines()[17].strip()[:40], "…")
saved = sorted(str(p.relative_to(project)) for p in project.rglob("*_failed.yml"))
print("saved render:", saved, "| files in artefact/rendered_workflows/:", sorted(p.name for p in (project / "artefact/rendered_workflows").glob("*")))
print("saved render, lines 18-19:", [line.strip() for line in (project / saved[0]).read_text().splitlines()[17:19]])
```

+++
**What it means:** without `indent(2)`, the second line of the macro starts at column 2, not 4,
and the YAML breaks. The message shows the lines of the rendered text (`- name: classify` at
line 18, `intent:` at line 19), not of your file, where line 18 holds the macro call. agac saved
the rendered text in `.agent-actions/cache/rendered_workflows/triage_failed.yml`, with the same
line numbers. The
`artefact/rendered_workflows/` copy is the one of the last good run.

⚠️ **Docs and code disagree.** `docs/reference/execution/artifacts.md` (line 23) says
`artefact/rendered_workflows/` holds the "Partial rendered configs saved when preflight render
fails". The failed render goes to `.agent-actions/cache/rendered_workflows/<workflow>_failed.yml`
(the templates page, `reference/configuration/templates.md`, says so correctly).

**Consequence:** when a template breaks, open the saved render, not your file; when it works,
read `artefact/rendered_workflows/` to see what really ran.

```python cell
here.edit(project, here.WORKFLOW_FILE, ' }}\n', ' | indent(2) }}\n')
agac("inspect", "-w", "triage", cwd=project, expect=0, show=False)
server.stop()
```

+++
<details><summary>❓ Check: which of these can a workflow file do with Jinja, and which can a branch file do? (click)</summary>

a) `{{ env('REPLY_ROUNDS', 2) }}` b) call a macro of `templates/` c) `{% for %}` to write actions.

A workflow file can do all three: it is rendered when it loads. A branch file can do none: it is
plain YAML and agac does not render it (`reference/configuration/branches.md`). A value that differs
between instances goes in the include entry (`override:`), not in the branch.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** a setting (the number of rounds) had to change per run, and the team writes
>   the same kind of action many times.
> - **Why it happened:** YAML has no variables and no functions.
> - **How agac solves it:** the workflow file is a Jinja template rendered at load: `env()` reads
>   the environment, macros in `templates/` write repeated actions, and the rendered workflow in
>   `artefact/rendered_workflows/` shows what ran. A broken render is saved for you to read.
> - **The limits I must admit:** every command renders again, so read commands need the same
>   environment; a round added to a finished loop needs a rerun; a macro has no scope, so it must
>   name every action it reads.

+++
## Key points

1. A branch file holds a group of actions with declared `inputs` and `outputs`; `- include:` puts
   it in a workflow, `as:` makes instances (`chat__draft_reply`), `override:` and `remove:` change
   one instance.
2. A `- loop:` runs a branch again for the records where `until` does not hold, with `feedback`
   from the round before, up to `max_iterations` (1 to 10). Here round 2 wrote 6 replies, not 24.
3. The load unrolls includes and loops into ordinary actions (7 here, with a generated guard on
   round 2), so the graph is fixed and every round is checked, counted, resumed and retried.
4. A workflow file is rendered with Jinja at load (`env()`, `templates/` macros). The result is in
   `artefact/rendered_workflows/`; a failed render is in `.agent-actions/cache/rendered_workflows/`.

+++
## 🧠 Test yourself

1. Why does a branch declare `outputs`?
2. You include `reply_round` twice without `as:`. What does agac say?
3. In the instance `chat`, what does the short name `draft_reply` mean?
4. Round 1 passes 18 replies. What happens to them in round 2, and what does `reply_loop` hold?
5. Why does round 2's prompt use `{% if prior %}`?
6. A record never passes `until`. What does the action after the loop see?
7. Give one gain and one cost of unrolling a loop at load.
8. A template breaks, and the message points at a line of the workflow. Which file do you open?

<details><summary>Answers</summary>

1. They are the only branch actions the workflow may read: the branch's interface.
2. It refuses: the branch is included twice with the instance name `reply_round`; give each
   include its own name with `as:`.
3. `chat__draft_reply`.
4. They are sent elsewhere: the generated guard keeps them out, and they are not lost.
   `reply_loop` holds their check of round 1.
5. In round 1 there is no previous round, so `prior` is none.
6. `reply_loop` with the last check, `passed: false`.
7. Gain: each round is an ordinary action (checked, counted, resumed, retried) and the worst case
   of calls is known. Cost: at most 10 rounds, a larger graph, long names.
8. `.agent-actions/cache/rendered_workflows/triage_failed.yml`: the line numbers of the message
   are those of the rendered text, not of your file.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
