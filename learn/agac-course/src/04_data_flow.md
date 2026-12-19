# 04 · Data flow between actions

**Time:** about 45 minutes. **You need:** notebooks 02 and 03.

**Questions this notebook answers:**

1. How does one action read the answer of another, and what does agac check before the first call?
2. In what order does agac run the actions, and which ones run at the same time?
3. Which parts of a record does the model see, and which parts does it not see?
4. How do you give the prompts reference data, the same for every record or one file per kind of record?
5. Why must every action declare what it reads?

**🔁 Review first:**

1. (Notebook 01) What does exit code 3 of `agac run` mean?
2. (Notebook 02) The project file sets `model_name: a`, the action sets `model_name: c`. Which model
   does the action use?
3. (Notebook 03) A run stopped in the middle of `classify`. What does the next `agac run` send?

<details><summary>Answers</summary>

1. The run finished, and some records failed. 0 means every record succeeded; 1 means refused or
   stopped.
2. `c`: the most specific level that sets a value wins (action, then `defaults:`, then the project file).
3. Only the records of `classify` that have no answer, and then the actions after it. Completed
   actions are skipped, and answered records are carried forward from the checkpoint.
</details>

```python cell
%run ../course_helpers/setup.py
import shutil
from course_helpers.extra import nb04 as here
work = fresh_workspace("04_data_flow")
triage = running_example.stage("first_action", work / "triage")
```

+++
## 1. One action reads another

> **📌 Ask B3 · `{{ action.field }}` references and their preflight check.** You can make an action
> read the answer of another action with a reference, say what agac checks about each reference
> before the first call, and name a wrong reference that it does not find before the run.
>
> **Why this section:** the support team wants a first reply for each ticket, built on the category
> and on a short summary. If a reference is wrong, every reply is wrong or fails, and you pay for it.

The ticket project has one action, `classify`. We add two: `summarize` says in one sentence what the
customer needs, and `draft_reply` writes the first reply. A **field reference** names a field of an
earlier action: `classify.category` in a `context_scope` list, `{{ classify.category }}` in a prompt.
The helper prints every line it adds:

```python cell
here.add_summarize(triage)
here.add_draft_reply(triage)
```

+++
`draft_reply` names `classify` and `summarize` in its prompt and in its `observe` list. We left out
its `dependencies:` line on purpose.

#### 🧪 Experiment 4.1 · An action that reads two others, without dependencies
- **What we test:** whether agac works out by itself which actions `draft_reply` reads.
- **What we do:** we run `agac inspect` on the workflow as it is.
- **What to look at:** the exit code and the message.

> **🤔 Predict first:** the prompt names `classify` and `summarize`. Does agac add them as
> dependencies, or refuse the workflow?

This failure is the result we want.

```python cell
refused = agac("inspect", "-w", "triage", cwd=triage, expect=1, show=False)
for message in refused.find(r"draft_reply: names '\w+' in its context_scope or prompt, but '\w+' is not "
                            r"upstream of it through its dependencies, so [^.]+\."):
    print(message, "\n")
```

+++
**What it means:** agac does not guess dependencies from the prompt or the `observe` list. An
action's **upstream** actions are the actions it reads through `dependencies:`, directly or through
other actions. The message gives two reasons for the rule: without the dependency, the answer of
`classify` is not sure to be on the records that `draft_reply` reads, and `draft_reply` would not run
again when `classify` runs again. We add the line:

```python cell
here.edit(triage, '    intent: "Draft the first reply to the customer"\n',
          '    intent: "Draft the first reply to the customer"\n    dependencies: [classify, summarize]\n')
agac("inspect", "-w", "triage", cwd=triage, expect=0)
```

+++
`draft_reply` is a **fan-in**: an action with two or more dependencies. For each ticket, agac joins
the record of `classify` and the record of `summarize` (they share the `source_guid`) into one record.
Notebook 03 (Experiment 3.7) showed what each parent gives; notebook 14 goes deeper.

The check that `agac inspect` ran is the **preflight**: the checks agac makes when it loads a
workflow, before any record is staged or sent. `agac run` makes the same checks first.

#### 🧪 Experiment 4.2 · Four wrong references
- **What we test:** which wrong references the preflight finds.
- **What we do:** on a copy of the project, we put one wrong reference at a time into the prompt of
  `draft_reply`: a misspelled action, a misspelled field, a field that `classify` only observes, and
  a ticket field that `draft_reply` does not observe.
- **What to look at:** the exit code of `agac inspect` and its hint.

> **🤔 Predict first:** each ticket has a field `channel`. Which of the four references does the
> preflight miss?

This failure is the result we want, for the first three.

```python cell
wrong = {"{{ clasify.category }}": "{{ classify.category }}", "{{ classify.urgncy }}": "{{ classify.urgency }}",
         "{{ classify.body }}": None, "{{ source.channel }}": None}
rows = []
for bad, good in wrong.items():
    copy = work / "wrong"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(triage, copy)
    here.wrong_reference(copy, bad, good)
    result = agac("inspect", "-w", "triage", cwd=copy, show=False)
    rows.append([bad, result.code, here.first_hint(result)])
table(rows, headers=["reference in the prompt", "exit code of agac inspect", "hint"], title="Four wrong references",
      read="Exit code 1: refused before any record is staged. Exit code 0: the preflight found nothing.")
```

+++
The preflight found the first three, with a hint for each. It found nothing wrong with
`{{ source.channel }}`. The last copy still holds that reference. We run it. **This result is a
problem, not a wanted failure:**

```python cell
missed = agac("run", "-w", "triage", "--sandbox", cwd=copy, expect=1, tail=4)
print(missed.find(r"'source' has no field 'channel' \(it has: [\w, ]+\)")[0])
check("model calls paid before draft_reply failed", here.calls(copy), 48)
```

+++
**What it means:** the preflight checks that each action name exists, that each field is in the
action's schema, and that a namespace the prompt uses is declared in `context_scope`. Nothing compares
a `source` field of the prompt with the `observe` list: the staging check (notebook 03) only asks
whether the staged tickets have the field, and every ticket has `channel`. But at run time the prompt of `draft_reply` sees only the fields it
declares: `tier` (observed) and `id` (passed through). Every record of `draft_reply` failed, after
`classify` and `summarize` had paid 48 calls.

**Consequence:** when you print a new field in a prompt, add it to `observe` in the same change. A
sandbox run finds this mistake for free; a real run finds it after the actions before it have paid.

⚠️ **Docs and code disagree.** `agac inspect context` suggests a reference that the preflight refuses:
it lists `classify` with the fields it only observes, and its last line proposes `{{ classify.body }}`.

```python cell
shown = agac("inspect", "context", "-w", "triage", "draft_reply", cwd=triage, expect=0, show=False)
print("\n".join(line.strip() for line in shown.lines("classify  ") + shown.lines("Use in prompts")))
```

+++
<details><summary>❓ Check: which of these does <code>agac inspect</code> refuse? a) <code>{{ clasify.category }}</code>; b) a prompt that prints <code>{{ source.channel }}</code>, which the action does not observe; c) an action that observes <code>classify.category</code> without <code>dependencies: [classify]</code>. (click)</summary>

**a** and **c**. a) The action `clasify` does not exist; the hint proposes `classify`. c) `classify` is
not upstream of the action, so its answer is not sure to be on the records. **b** passes the
preflight, because every staged ticket has `channel`; each record of the action then fails at run
time (Experiment 4.2).
</details>

> **🎤 Say it in the interview**
> - **The problem:** a step reads the output of another step by name. A typo in that name, or a
>   missing dependency, shows up only when the step runs, after the earlier steps have paid.
> - **Why it happened:** in a script, a reference is a string or a dictionary key, read when the line
>   runs.
> - **How agac solves it:** every reference is declared (`dependencies`, `context_scope`, the prompt),
>   so the preflight checks each action name, each schema field and each dependency before any call,
>   with a hint ("Did you mean 'classify'?").
> - **The limits I must admit:** a `source` field that exists in the data but is not observed passes
>   the preflight and fails every record at run time. I run the sandbox before I pay.

+++
## 2. The graph: levels and parallel runs

> **📌 Ask B2 · The DAG, levels, `-e auto/parallel/sequential`, `--concurrency-limit`.** You can say in
> which order agac runs the actions of a workflow, which actions run at the same time, and what the
> execution mode and the concurrency limit change.
>
> **Why this section:** `classify` and `summarize` do not read each other. Running them one after the
> other wastes time; running too much at once hits the provider's rate limit.

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=0, tail=9)
```

+++
```python cell hidden
here.levels_diagram();
```

+++
How to read it: the grey box is the input; blue boxes are LLM actions; an arrow between two actions is a dependency, with
the fields that go along it. The actions and their dependencies form a **DAG** (a directed acyclic
graph): arrows in one direction, never in a circle. agac sorts the DAG into **levels** before the run:
a level holds the actions whose dependencies are all in earlier levels
(`agent_actions/workflow/parallel/action_executor.py`). The output above shows them: `Step 1/2 2
actions: summarize, classify`, then `Step 2/2 draft_reply`.

The **execution mode** (`-e`) says how agac runs a level: `sequential` runs one action at a time,
`parallel` runs the actions of a level at the same time, and `auto` (the default) uses `parallel` when
some level holds more than one action. The **concurrency limit** (`--concurrency-limit`, default 5)
is the largest number of actions that run at the same time.

#### 🧪 Experiment 4.3 · One level, two actions: sequential or parallel?
- **What we test:** what the execution mode and the concurrency limit change in the run time.
- **What we do:** the mock waits 60 ms before each answer (a scenario); we run the workflow three
  times from the start (`--fresh`).
- **What to look at:** the run time that agac prints on its last line.

> **🤔 Predict first:** level 0 has two actions of 24 calls each. How much faster is `parallel`?

```python cell
timing = shutil.copytree(triage, work / "timing")
write_yaml(timing, "sandbox.yml", "defaults:\n  latency_ms: 60   # the mock waits 60 ms before each answer\n")
seconds = {}
for flags in (["-e", "sequential"], ["-e", "parallel"], ["-e", "parallel", "--concurrency-limit", "1"]):
    result = agac("run", "-w", "triage", "--sandbox", "--fresh", *flags, cwd=timing, expect=0, show=False)
    seconds[" ".join(flags)] = here.run_seconds(result)
table([[flags, s] for flags, s in seconds.items()], headers=["flags of agac run", "run time (s)"],
      title="The same workflow in three modes", read="Compare each line with the first one.")
check("parallel is faster than sequential", seconds["-e parallel"] < seconds["-e sequential"], True)
```

+++
**What it means:** in `parallel` mode, `classify` and `summarize` waited for their answers at the same
time; `draft_reply` waited for both in every mode. With `--concurrency-limit 1`, only one action runs
at a time, so `parallel` is about as slow as `sequential`. The answers are the same in every mode: the
mock decides from the action, the record and the attempt, not from the order of the calls
(`docs/guides/sandbox.md`, "Each Decision Is Per Record").

**Consequence:** a wide graph runs faster in parallel, and it also sends more requests at once. If the
provider answers with rate limits, lower `--concurrency-limit`. **Estimate:** the times change from
machine to machine; read the ratio, not the seconds. **Not tested here:** `record_concurrency`, which
lets one action send several records at once (notebook 13).

<details><summary>❓ Check: you add an action <code>translate</code> with <code>dependencies: [summarize]</code>. Which level is it in, and with which action does it run at the same time? (click)</summary>

Level 1, with `draft_reply`: its only dependency, `summarize`, is in level 0. In `parallel` mode the
two actions of level 1 run at the same time. `translate` does not wait for `classify`, but it still
waits for the whole level 0 to finish, because agac runs the workflow level by level.
</details>

+++
## 3. What the model sees

> **📌 Ask B4 · `context_scope`: `observe`, `passthrough`, `drop` (required).** You can say what each
> directive puts into the request and into the stored record, and why agac requires a
> `context_scope` on every action.
>
> **Why this section:** a reply should be built on the category and the summary, not on everything
> the record holds. Each field you send costs tokens, and it can lead the model away.

The three directives of `context_scope`:

* **observe** lists the fields the action may read: they fill the prompt's placeholders, and the
  ones the prompt does not print go into the context block (notebook 02). A **wildcard** such as
  `source.*` observes every field of a namespace.
* **drop** removes fields from what `observe` selected, usually after a wildcard.
* **passthrough** names fields that go to the action's output without going into the context block.

An action without `context_scope` is refused (notebook 02, Experiment 2.4).

#### 🧪 Experiment 4.4 · Three scopes for one record
- **What we test:** which fields of T-01 reach the request of `draft_reply` under three scopes.
- **What we do:** on a copy, we run with the scope as written, then with `source.*` in place of
  `source.tier`, then with `source.*` and a `drop`.
- **What to look at:** the context block of T-01 (from `agac traces`), and the namespaces of its
  stored record.

```python cell
scope = shutil.copytree(triage, work / "scope")
wide = "      observe: [classify.category, classify.urgency, summarize.summary, source.*]\n"
rows = []
for label, observe in [("as written", None), ("source.*", wide), ("source.* and drop", wide + "      drop: [source.body, source.subject]\n")]:
    if observe:
        here.set_observe(scope, observe)
    agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=scope, expect=0, show=False)
    t01 = here.record_of(store.records(scope, "draft_reply"), "T-01")
    rows.append([label, here.context_of(scope, "draft_reply", t01["source_guid"]), ", ".join(t01["content"])])
table(rows, headers=["scope", "context block of T-01", "namespaces of the stored record"], title="One record, three scopes",
      read="The context block changes with the scope; the stored record does not.")
```

+++
**What it means:** as written, the context block is empty (`{}`): the prompt prints all four observed
fields, so they are in the prompt and not sent twice. `source.*` added the four ticket fields that the
prompt does not print (`tier` is printed). `drop` removed `body` and `subject` again. The stored
record holds the same namespaces in all three runs: the scope decides what the model sees, not what
the store keeps.

What does `passthrough: [source.id]` do here? In v5.1.0 a record keeps the namespaces of every action
above it, and `source` with all its fields, so the stored record has `source.id` with or without the
passthrough (a run without it, outside this notebook, stored the same namespaces and fields). The
visible effect is in the prompt: a passed-through field is in the template's
namespace, so the prompt may print it, and then the model receives it:

```python cell
here.edit(scope, "Plan: {{ source.tier }}\n", "Plan: {{ source.tier }}\nTicket: {{ source.id }}\n", relative=here.PROMPTS)
here.set_observe(scope, "      observe: [classify.category, classify.urgency, summarize.summary, source.tier]\n")
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=scope, expect=0, show=False)
t01 = here.record_of(store.records(scope, "draft_reply"), "T-01")
prompt = next(t["compiled_prompt"] for t in here.traces(scope, "draft_reply") if t["source_guid"] == t01["source_guid"])
print([line for line in prompt.splitlines() if line.startswith("Ticket:")])
```

+++
⚠️ **Docs and code disagree.** `docs/reference/context/context-scope.md` says that passthrough fields
"never go into the LLM context" and go "around the LLM, not through it". The preflight accepts a prompt
that prints a passed-through field, and the request then holds it (`Ticket: T-01` above); only the
context block leaves it out. `docs/reference/context/seed-data.md` also says that a passthrough of a
seed field stores that value; in a run outside this notebook, `passthrough: [seed.policy.first_reply_hours]`
left `content.seed` empty in every stored record.

> **📌 Ask B6 · `context_block: auto/all/none`.** You can say what each setting sends after the
> prompt, and choose one for an action that observes a long field.
>
> **Why this section:** the context block is sent with every request. It can repeat what the prompt
> already says, or hide a field the model needs.

#### 🧪 Experiment 4.5 · auto, all, none
- **What we test:** what each `context_block` setting sends.
- **What we do:** `draft_reply` also observes `source.body`, which its prompt does not print. We run
  once with each setting.
- **What to look at:** the characters sent for the 24 requests (prompt and context block), and the
  context block of T-01.

> **🤔 Predict first:** with which setting does the model never see the ticket's body?

```python cell
block = shutil.copytree(triage, work / "block")
here.set_observe(block, "      observe: [classify.category, classify.urgency, summarize.summary, source.tier, source.body]\n")
sent = {}
for setting in ["auto", "all", "none"]:
    here.set_context_block(block, setting)
    agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=block, expect=0, show=False)
    t01 = here.record_of(store.records(block, "draft_reply"), "T-01")
    sent[setting] = [here.characters_sent(block, "draft_reply"), here.context_of(block, "draft_reply", t01["source_guid"])]
table([[s, *v] for s, v in sent.items()], headers=["context_block", "characters sent (24 requests)", "context block of T-01"],
      title="Three settings, the same prompt", read="Compare the characters with the auto line.")
check("all sends more than auto, auto more than none", sent["all"][0] > sent["auto"][0] > sent["none"][0], True)
```

+++
**What it means:** `auto` (the default) sent only `source.body`, the one observed field the prompt does
not print. `all` sent every observed field again, so the printed fields went twice. `none` sent an empty
block: the action observes `source.body`, but the model never saw it.

**Consequence:** keep `auto`. Use `all` only when the model must see the fields as JSON too, and
`none` only when the prompt prints every field the model needs.

#### 🧭 Decision D3 · Why must every action declare its context, and why check it before the run?

| Option | What we gain | What it costs |
|---|---|---|
| Every action sees the whole record | Nothing to write | Every request carries every field (`source.*` added four fields in Experiment 4.4); the model reads data it should not; nothing can check a reference, because anything may be read |
| agac infers what an action reads from its prompt | Less YAML | A field the model needs but the prompt does not print cannot be inferred; dependencies stay hidden, so agac cannot order or re-run actions safely (Experiment 4.1) |
| **Each action declares `dependencies` and `context_scope` (agac)** | The preflight checks every action name, field and dependency before any call (Experiment 4.2); the request holds only the declared fields (Experiments 4.4, 4.5); `agac inspect` shows what each action reads | More YAML for each action. One mistake still passes the preflight: an unobserved `source` field in the prompt (48 calls paid in Experiment 4.2) |
| Check each reference only when the record is rendered | Simple | Every mistake costs the calls of the actions before it, as `{{ source.channel }}` did |

**Choice:** declare and check, because a workflow is paid record by record, and a mistake found before
the first call costs nothing. The declaration also gives agac the graph it needs to order the actions,
run a level in parallel and re-run what depends on a change.

**In production:** the YAML grows with each action, and a scope can be wider than needed (`source.*`).
**The sign that would make us change it:** many actions observe whole namespaces with wildcards. Then
the declaration no longer limits anything; narrow the scopes, or split the record.

> **🎤 Say it in the interview**
> - **The problem:** a step that sees the whole record sends too much, and nothing can tell before the
>   run whether its references are right.
> - **Why it happened:** a script passes a dictionary around; what a step reads is known only when its
>   line runs.
> - **How agac solves it:** every action declares its dependencies and its `context_scope` (`observe`,
>   `drop`, `passthrough`). agac builds the graph from them, checks each reference before any call,
>   and sends only the declared fields; `context_block: auto` sends each field once.
> - **The limits I must admit:** more YAML; the preflight misses an unobserved `source` field; a
>   passed-through field still reaches the model if the prompt prints it.

<details><summary>❓ Check: an action observes <code>source.*</code> and drops <code>source.body</code>. Its prompt prints <code>{{ source.subject }}</code>. Under <code>context_block: auto</code>, which ticket fields are in the context block? (click)</summary>

`id`, `channel` and `tier`. The wildcard selects the five ticket fields, `drop` removes `body`, and
`auto` leaves out `subject`, because the prompt prints it.
</details>

+++
## 4. Seed data, for every record or chosen per record

> **📌 Ask B8 · Seed data and `select_by`.** You can give every prompt the same reference file with
> `context_scope.seed`, choose one file per record with `select_by`, and say what agac does with a
> record that has no file.
>
> **Why this section:** every reply must follow the team's rules, and the promised answer time depends
> on the customer's plan.

Seed data (notebook 02) is a file in `seed_data/`, read once per run and the same for every record.
We give `draft_reply` the team's rules: `defaults: context_scope: seed:` declares the file for every
action, and the prompt reads `{{ seed.policy.reply_rules.tone }}`:

```python cell
here.add_seed(triage)
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, tail=3)
check("files that differ from the data_flow stage", here.differences_from_stage(triage), [])
```

+++
The project is now the stage `data_flow` that later notebooks start from (the check compares every
file). A **selected seed** gives each record one file, chosen by a field of the record:
`select_by: source.tier` with one file per plan.

#### 🧪 Experiment 4.6 · One promise per plan, and a plan with no file
- **What we test:** that each record gets the file of its plan, and what agac does with a plan that has
  no file.
- **What we do:** on a copy, three files `sla_free.md`, `sla_pro.md`, `sla_enterprise.md`, a selected
  seed on `draft_reply`, and the prompt prints it. Then we give T-07 the plan `trial`.
- **What to look at:** the `Plan:` line of three prompts; then the exit code and the model calls.

```python cell
sla = shutil.copytree(triage, work / "sla")
here.write_sla_files(sla)
here.edit(sla, "      passthrough: [source.id]\n", "      passthrough: [source.id]\n      seed:\n        sla:\n"
          "          select_by: source.tier\n          files: {free: $file:sla_free.md, pro: $file:sla_pro.md, enterprise: $file:sla_enterprise.md}\n")
here.edit(sla, "Plan: {{ source.tier }}\n", "Plan: {{ source.tier }}. {{ seed.sla }}", relative=here.PROMPTS)
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=sla, expect=0, tail=2)
prompts = {t["source_guid"]: t["compiled_prompt"] for t in here.traces(sla, "draft_reply")}
for ticket in ["T-01", "T-02", "T-03"]:
    guid = here.record_of(store.records(sla, "draft_reply"), ticket)["source_guid"]
    print(ticket, [line for line in prompts[guid].splitlines() if line.startswith("Plan:")][0])
```

+++
> **🤔 Predict first:** T-07 now has the plan `trial`, and no file is named for it. Does T-07 fail
> alone, get no promise, or stop the run?

This failure is the result we want.

```python cell
calls_before = here.calls(sla)
here.set_tier(sla, "T-07", "trial")
stopped = agac("run", "-w", "triage", "--sandbox", cwd=sla, expect=1, show=False)
print(stopped.find(r"Seed 'sla' in action 'draft_reply': [^)]+\)")[0])
check("new model calls", here.calls(sla) - calls_before, 0)
```

+++
**What it means:** each record got the file of its plan. A value with no file stopped the whole run
before any call: a staging check (notebook 03) tests every record against every selected seed. There
is no default file, so a new plan can never get another plan's promise without a word. The message
names the file and the record; `record 6` counts from 0, so it is T-07 (the helper printed its
position).

**Consequence:** when a new plan appears in the data, add its file first. To give a plan a default on
purpose, name a file for it in `files:`.

> **🎤 Say it in the interview**
> - **The problem:** every prompt needs the team's rules, and the answer time depends on the
>   customer's plan.
> - **Why it happened:** copying the rules into each prompt repeats them; choosing the text in code
>   hides the choice.
> - **How agac solves it:** seed files are declared in `context_scope.seed`, read once per run, and
>   checked by the preflight; `select_by` picks one file per record from a field, and a value with no
>   file stops the run before any call.
> - **The limits I must admit:** a seed in `defaults:` belongs to every action, even one that does not
>   print it (outside this notebook, a selected seed in `defaults:` stopped the run in the name of
>   `classify`). agac does not track the content of a seed file: after you edit it, run with `--rerun` or
>   `--fresh` (`docs/reference/execution/artifacts.md`).

+++
## Key points

1. An action reads another through `dependencies:` and references (`classify.category`); agac never
   infers a dependency. The preflight refuses a wrong action name, a field outside the schema and a
   missing dependency before any call; it misses an unobserved `source` field in the prompt.
2. The actions form a DAG, sorted into levels. `-e parallel` runs the actions of a level at the same
   time, up to `--concurrency-limit`; `auto` chooses it when a level holds several actions.
3. `observe` decides what the model can read, `drop` removes fields from it, and `passthrough` names
   output fields outside the context block. `context_block: auto` sends each observed field once;
   `none` hides fields the prompt does not print.
4. `context_scope.seed` gives every prompt the same file; `select_by` chooses one file per record, and
   a value with no file stops the run before any call.
5. Declared context lets agac check references before paying, send less, and order and re-run actions
   correctly. The cost is more YAML.

+++
## 🧠 Test yourself

1. `draft_reply` prints `{{ summarize.summary }}` but has `dependencies: [classify]` only. What happens?
2. Which wrong reference passes the preflight, and what does it cost?
3. The workflow has the levels `[a, b, c]` and `[d]`. With `--concurrency-limit 2`, how many actions
   run at the same time at most?
4. An action observes `source.*` and its prompt prints nothing from `source`. What is in the context
   block under `auto`, and under `none`?
5. Why does a passthrough of `source.id` not change the stored record of `draft_reply`?
6. A ticket has a plan that `select_by` does not name. What does agac do, and when?
7. Give one cost of declaring the context of every action.

<details><summary>Answers</summary>

1. The preflight refuses the workflow (exit code 1): `summarize` is not upstream of `draft_reply`.
2. A `source` field that exists in the data but is not observed. The preflight passes; every record of
   the action fails at run time, after the actions before it have paid (48 calls in Experiment 4.2).
3. Two: the limit counts actions, so `a`, `b` and `c` do not all run at once.
4. Under `auto`, every ticket field, because the prompt prints none of them. Under `none`, nothing.
5. The record already keeps the `source` namespace with all its fields; a passthrough adds only fields
   that are not there.
6. It stops the whole run before any call, with a message that names the seed, the value and the
   record. There is no default file.
7. More YAML for each action; or: a wildcard scope sends more than needed; or: some mistakes still pass
   the preflight.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
