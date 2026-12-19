# 16 · Dynamic prompts and text mode

**Time:** about 40 minutes. **You need:** notebook 04 (data flow between actions).

**Questions this notebook answers:**

1. How does a prompt print structured data, share text with other prompts, and repeat a block?
2. What does agac do with a model that cannot answer in JSON, and does it still check the answer?
3. How can Python choose the prompt text or the schema for each record?
4. When do you use Jinja in the prompt, a Python function, or separate actions?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb16 as here
work = fresh_workspace("16_dynamic_prompts_text_mode")
project = running_example.stage("data_flow", work / "triage")
here.edit(project, here.WORKFLOW_FILE, "    schema: reply\n", "    schema: reply\n    prompt_debug: true      # print each rendered prompt\n")
```

+++
**🔁 Review first** (notebooks 13–15):

1. Which key lets one action use your own OpenAI-compatible model server?
2. After `versions: range: [1, 3]`, which key gives the next action one record with every answer?
3. Where does agac save the rendered text of a workflow file whose Jinja produced broken YAML?

<details><summary>Answer</summary>

1. An `endpoints:` entry in `agent_actions.yml`, then `model_vendor: <its name>` in the action.
2. `version_consumption: {source: classify, pattern: merge}`.
3. In `.agent-actions/cache/rendered_workflows/<workflow>_failed.yml`, with the line numbers of the
   message. `artefact/rendered_workflows/` holds the last good render.
</details>

+++
## 1. Jinja in prompts

> **📌 Ask C2 · Prompt Jinja: filters, `load_prompt`, macros.** You can print structured data in a
> prompt with filters, put one shared text into several prompts with `load_prompt`, and write a
> repeated block as a macro, and you can say which parts render when the workflow loads and which
> render for each record.
>
> **Why this section:** the reply should name the team that answers it and quote the reply rules.
> Both are in the policy (seed data), which is a nested dict.

A prompt is a Jinja template that agac renders for each record (notebook 02). We print the
policy's `teams` dict as it is, and look at the prompt of the first record (`--record-limit 1`):

This failure is the result we want: it shows what the model would receive.

```python cell
here.edit(project, here.PROMPTS, "At most {{ seed.policy.reply_rules.max_words }} words.\n",
          "At most {{ seed.policy.reply_rules.max_words }} words.\nTeams: {{ seed.policy.teams }}\n")
before = agac("run", "-w", "triage", "--sandbox", "--record-limit", "1", cwd=project, expect=0, show=False)
here.show_prompt(before.text)
```

+++
The `Teams:` line is Python's view of a dict: single quotes, and the model must find the team
itself. A **Jinja filter** is a function written after `|` that changes a value: `tojson` writes
JSON, `default("…")` gives a value when the first one is missing, `upper` and `join(", ")` change
text and lists.

#### 🧪 Experiment 16.1 · Filters, an index and a macro
- **What we test:** the same prompt line with an index, two filters and a macro.
- **What we do:** print only the team of this ticket (`teams[classify.category]`), the reply rules
  with `tojson`, and a signature line from a macro: a small Jinja function defined in the prompt
  (notebook 15 uses macros of `templates/` in workflow files).
- **What to look at:** the rendered prompt of the same record, before and after.

```python cell
here.edit(project, here.PROMPTS, "Teams: {{ seed.policy.teams }}\n",
          '{% set team = seed.policy.teams[classify.category] | default("Support") %}\n'
          "Team: {{ team }}. Reply rules: {{ seed.policy.reply_rules | tojson }}\n"
          '{% macro signature(name) %}Sign the reply as "{{ name | upper }}".{% endmacro %}{{ signature(team) }}\n')
after = agac("run", "-w", "triage", "--sandbox", "--fresh", "--record-limit", "1", cwd=project, expect=0, show=False)
here.show_prompt(after.text)
```

+++
**What it means:** the index picked one team for the category of this record (`classify.category`
comes from the mock, so it is a fake category). `tojson` wrote real JSON with double quotes, and
the macro wrote the signature line from the team name. All of it rendered for this record.

| Jinja | What it did here |
|---|---|
| `seed.policy.teams[classify.category]` | Took the team of this record's category from the dict |
| `\| default("Support")` | Would give `Support` for a category missing from the dict (all four are in it, so here it changed nothing) |
| `\| tojson` | Wrote the reply rules as JSON |
| `{% macro signature(name) %}` … `\| upper` | A block written once, called with a value, in capitals |

#### 🧪 Experiment 16.2 · One shared text in two prompts
- **What we test:** what `load_prompt` does, and what an edit of the shared text changes.
- **What we do:** write a prompt `Voice` (who we write for), and load it at the top of `Summarize`
  and `Draft_Reply`. Run, then change one word of `Voice` and run again.
- **What to look at:** the prompt that `agac inspect action` shows, and the messages of the second run.

> **🤔 Predict first:** you change one word in `Voice`. Which actions does agac report as edited?

```python cell
here.edit(project, here.PROMPTS, "{prompt Summarize}\n", '{prompt Voice}\nYou write for the support team of a '
          "note-taking app.\n{end_prompt}\n\n{prompt Summarize}\n{{ load_prompt(\"triage.Voice\") }}\n")
here.edit(project, here.PROMPTS, "{prompt Draft_Reply}\n", '{prompt Draft_Reply}\n{{ load_prompt("triage.Voice") }}\n')
print(*agac("inspect", "action", "-w", "triage", "summarize", cwd=project, expect=0, show=False).lines("You write for"))
```

+++
```python cell
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=project, expect=0, show=False)
here.edit(project, here.PROMPTS, "the support team of a note-taking app", "the support team of a notes app")
edited = agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, show=False)
print("reported as edited:", sorted(set(edited.find(r"(\w+) was edited since it completed"))))
```

+++
**What it means:** `load_prompt("triage.Voice")` pasted the text of `Voice` into both prompts when
the workflow loaded; `agac inspect action` already shows it. One edit of `Voice` is an edit of each
action that loads it, so agac reports `summarize` and `draft_reply` as edited. As notebook 11
showed, an edit re-runs nothing until you name a rerun.

**Consequence:** a shared text has one place to change, and agac tells you every action it touches.
In the sandbox, a changed prompt text also changes the mock's answers (its answers depend on the
prompt text), so a sandbox comparison after such an edit compares new fake answers.

#### 🧪 Experiment 16.3 · A macro of `templates/` and a per-record value
- **What we test:** what happens when a macro of the project folder `templates/` gets a value that
  comes from the record.
- **What we do:** move `signature` into `templates/voice.j2` and call it with `team`.
- **What to look at:** the message.

This failure is the result we want: agac refuses it before the run.

```python cell
write_files(project, {"templates/voice.j2": '{% macro signature(name) %}Sign the reply as "{{ name | upper }}".{% endmacro %}\n'})
here.edit(project, here.PROMPTS, '{% macro signature(name) %}Sign the reply as "{{ name | upper }}".{% endmacro %}', "")
moved = agac("inspect", "-w", "triage", cwd=project, expect=1, show=False)
print(moved.find(r"it also uses 'signature', a macro of the load, inside a \{% %\} block or beside a per-record name")[0])
```

+++
**What it means:** agac renders a prompt in two moments. When the workflow loads, it renders
the tags that read only load-time names: `load_prompt`, `env()`, and the macros and variables of
`templates/`. For each record, it renders the tags that read the record (`source`, `seed`, an
action's fields). Only data reaches the per-record render, so a `templates/` macro cannot take
`team`, a per-record value. A macro defined in the prompt itself can, as in Experiment 16.1.

```python cell
here.edit(project, here.PROMPTS, "{{ signature(team) }}", '{% macro signature(name) %}Sign the reply as "{{ name | upper }}".{% endmacro %}{{ signature(team) }}')
(project / "templates/voice.j2").unlink()
agac("inspect", "-w", "triage", cwd=project, expect=0, show=False)
print("the prompt-local macro is accepted again")
```

+++
<details><summary>❓ Check: which of these tags renders once, when the workflow loads? (click)</summary>

a) `{{ load_prompt("triage.Voice") }}` b) `{{ source.subject | upper }}` c) `{{ env("TONE", "calm") }}`
d) `{{ seed.policy.reply_rules | tojson }}`

**a** and **c**: they read only load-time names. **b** reads the record. **d** reads seed data,
which is the same for every record but reaches the prompt with the record's data, so it renders per
record.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** a prompt had to quote a nested policy, name one team per record and share a
>   header with other prompts. Printed as is, the dict reached the model as a Python repr.
> - **Why it happened:** a template prints a value with Python's `str()` unless you say otherwise.
> - **How agac solves it:** prompts are Jinja: filters (`tojson`, `default`), indexes, macros,
>   and `load_prompt` for shared text. agac checks at load which tags render then and which per
>   record, and refuses a load-time macro that gets record data.
> - **The limits I must admit:** the two render moments are a rule to learn; a shared text edit
>   marks every action that loads it as edited, and logic in Jinja is hard to test.

+++
## 2. Text mode: a model that cannot write JSON

> **📌 Ask C4 · Non-JSON mode (`json_mode: false`, `output_field`).** You can run an action whose
> model answers in plain text, store the text under one field with `output_field`, and say which
> checks still apply to it.
>
> **Why this section:** small local models often cannot keep to a JSON schema. The team wants to
> classify tickets with one of them.

`here.text_model` stands in for such a model: it answers with one word and no JSON. **Assumption:**
it gives the correct category for each ticket, but writes `Billing.` for T-01 and T-06, as a small
model might. An `endpoints:` entry (notebook 13) accepts only JSON mode (pre-flight refuses
`json_mode: false`, `docs/reference/configuration/endpoints.md`), so we point agac's `openai`
vendor at the local server with `base_url`. No request leaves the machine.

This failure is the result we want: a text answer in JSON mode.

```python cell
server = StubModel(here.text_model).start()
text = running_example.stage("first_action", work / "text")
here.use_server(text, server, "  model_vendor: openai\n  model_name: small-local\n  base_url: {url}\n  api_key: STUB_KEY\n")
key = {"STUB_KEY": "not-a-real-key"}          # api_key names an environment variable; the stand-in ignores it
json_run = agac("run", "-w", "triage", cwd=text, expect=1, show=False, env=key)
print(json_run.find(r"Action .classify. produced 0 successful records — all 24 active input item\(s\) failed or exhausted \(\d+ failed, \d+ exhausted\)")[0])
```

+++
Every answer failed to parse: the model wrote `technical`, not a JSON object. In **text mode**
(`json_mode: false`), agac sends no schema and stores the whole answer as text under one field, the
**output field**. One action gives one field:

```python cell
here.edit(text, here.WORKFLOW_FILE, "  json_mode: true\n", "  json_mode: false\n")
here.edit(text, here.WORKFLOW_FILE, "    schema: classify\n", "    output_field: category   # the whole answer goes here\n")
here.edit(text, here.PROMPTS, "Give the category (billing, technical, account or spam) and the urgency (low, normal\nor high). A ticket that blocks the customer's work is high.",
          "Answer with the category only: billing, technical, account or spam. Nothing else.")
agac("run", "-w", "triage", "--fresh", cwd=text, expect=0, tail=3, env=key)
stored = store.answers(text, "classify", "category", sandbox=False)
print({t: stored[t] for t in ["T-01", "T-02", "T-04", "T-06"]})
```

+++
#### 🧪 Experiment 16.4 · Does agac check a text answer?
- **What we test:** whether a schema and an `expect:` rule (notebook 07) apply to a text answer.
- **What we do:** add the schema `classify` back next to `output_field`, and a rule that the
  category is one of the four values.
- **What to look at:** the warnings, the dispositions, and the verdict on T-01.

> **🤔 Predict first:** `Billing.` is not one of the four values. Does the schema stop it, does the
> rule catch it, or does agac store it without a word?

```python cell
here.edit(text, here.WORKFLOW_FILE, "    output_field: category   # the whole answer goes here\n",
          "    output_field: category   # the whole answer goes here\n    schema: classify\n    expect:\n      repair: none\n"
          "      expectations:\n        - {id: known_category, type: accepted_values, field: category,\n"
          "           params: {values: [billing, technical, account, spam]}}\n")
checked = agac("run", "-w", "triage", "--fresh", cwd=text, expect=0, tail=3, env=key)
warnings = checked.find(r"Schema validation warning for 'classify': Missing required fields: \w+")
print(len(warnings), "schema warnings, for example:", warnings[0])
server.stop()
```

+++
```python cell
verdicts = {r["content"]["source"]["id"]: r["content"]["classify"] for r in store.records(text, "classify", sandbox=False)}
table([[t, verdicts[t]["category"], verdicts[t]["expect"]["overall_pass"], ", ".join(verdicts[t]["expect"]["failed"]) or "—"]
       for t in ["T-01", "T-02", "T-06"]], headers=["ticket", "stored text", "rule passed", "failed rules"],
      title="The rule reads the text answer", read="The rule caught Billing. on T-01 and T-06; the text is stored with the verdict.")
check("records that failed their checks", store.dispositions(text, sandbox=False)["classify"]["failed_checks"], 2)
```

+++
**What it means:** in text mode the schema is not sent and not enforced: it only printed a warning
per record (the answer has no `urgency`), and no record failed because of it. The `expect:` rule did run on
the output field: it failed `Billing.` on T-01 and T-06, and with `repair: none` agac stored the
text with the failed verdict (disposition `failed_checks`).

⚠️ **Docs and code disagree.** `docs/guides/non-json-mode.md` says in its table (line 22) that text
mode has no validation ("None (the framework stores the raw text)"), and six lines above (line 16)
that a rule on the `output_field` reads that text. The code does the second: `expect:` rules run,
and a schema gives only warnings.

| | JSON mode (`json_mode: true`) | Text mode (`json_mode: false`) |
|---|---|---|
| The model must | write JSON that fits the schema | write any text |
| Fields per action | as many as the schema | one, `output_field` |
| A wrong value | fails the record (schema) | stored; only an `expect:` rule catches it |
| Use it when | the model can keep to JSON | a small or local model cannot |

**Consequence:** in text mode, every check you need is an `expect:` rule on the output field, and
the prompt must ask for the bare answer ("the category only, nothing else").

<details><summary>❓ Check: you need a category and an urgency from a model that cannot write JSON. What do you build? (click)</summary>

Two actions in text mode, each with its own `output_field` (`category`, `urgency`) and an
`accepted_values` rule; the next action reads both. One text-mode action cannot give two fields.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** a small model answered `technical` instead of JSON, so all 24 records failed
>   to parse.
> - **Why it happened:** JSON mode asks for an object that fits the schema; the model cannot write one.
> - **How agac solves it:** `json_mode: false` stores the whole answer under one `output_field`,
>   and `expect:` rules still check it: they caught `Billing.` on 2 records.
> - **The limits I must admit:** one field per action, no schema enforcement, and the docs page
>   contradicts itself on validation. An `endpoints:` vendor cannot run text mode.

+++
## 3. Python picks the prompt or the schema: `dispatch_task`

> **📌 Ask C5 · `dispatch_task`: Python picks the prompt or the schema per record.** You can call a
> Python function from a prompt to write part of its text for each record, choose the output schema
> for each record from `schema_options`, and say when to use this instead of Jinja or separate actions.
>
> **Why this section:** a spam ticket should get a short note for the team, not a reply, and each
> category needs other instructions. One prompt and one schema cannot do both.

For this section `classify` gives the correct label (`here.gold_classifier`, a stand-in on an
`endpoints:` entry), so the spam tickets are really T-04, T-11 and T-19. The problem first: with one
schema, every ticket gets a reply.

```python cell
server = StubModel(here.gold_classifier).start()
picks = running_example.stage("data_flow", work / "dispatch")
write_files(picks, {"agent_actions.yml": running_example.PROJECT_FILE + server.endpoint_yaml()})
here.edit(picks, here.WORKFLOW_FILE, "    schema: classify\n", "    schema: classify\n    model_vendor: local\n    model_name: classifier\n", quiet=True)
agac("run", "-w", "triage", cwd=picks, expect=0, show=False)
before = {r["content"]["source"]["id"]: r["content"]["draft_reply"] for r in store.records(picks, "draft_reply", sandbox=False)}
print("T-04 (spam), draft_reply:", before["T-04"])
```

+++
A **dispatch function** is a Python function in `tools/<name>.py` that agac calls for each record
with the record's context as a JSON string. In a prompt, `dispatch_task('name')` is replaced by the
text it returns. As `schema:`, it returns the name of a schema, which must be in `schema_options`:

```python cell
write_files(picks, {"schema/triage/spam_note.yml": "name: spam_note\nfields:\n  - {id: reason, type: string, required: true}\n",
                    "tools/pick_reply_schema.py": "import json\n\nfrom agent_actions import udf_tool\n\n\n@udf_tool()\n"
                    "def pick_reply_schema(context_json):\n    category = json.loads(context_json)[\"classify\"][\"category\"]\n"
                    "    return \"spam_note\" if category == \"spam\" else \"reply\"\n"})
show_file(picks / "tools/pick_reply_schema.py", root=picks)
```

+++
```python cell
write_files(picks, {"tools/reply_instructions.py": """import json

from agent_actions import udf_tool

STEPS = {"billing": "Name the charge and say how the refund works.", "technical": "Give one step to try first.",
         "account": "Say which setting to open.", "spam": "Say in one sentence why this is spam."}


@udf_tool()
def reply_instructions(context_json):
    return STEPS[json.loads(context_json)["classify"]["category"]]
"""})
```

+++
#### 🧪 Experiment 16.5 · One action, a prompt and a schema per record
- **What we test:** what each record gets when the prompt and the schema come from Python.
- **What we do:** put `dispatch_task('reply_instructions')` in the prompt, set
  `schema: dispatch_task('pick_reply_schema')` with `schema_options: [reply, spam_note]`, and rerun
  `draft_reply` with `prompt_debug: true`.
- **What to look at:** the instruction line and the output of three tickets.

```python cell
here.edit(picks, here.PROMPTS, "Rules: {{ seed.policy", "dispatch_task('reply_instructions')\nRules: {{ seed.policy")
here.edit(picks, here.WORKFLOW_FILE, "    schema: reply\n", "    schema: dispatch_task('pick_reply_schema')\n"
          "    schema_options: [reply, spam_note]   # every schema the function may return\n    prompt_debug: true\n")
picked = agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=picks, expect=0, show=False)
prompts = here.debug_prompts(picked.text)
table([[p.splitlines()[2], p.splitlines()[-2]] for p in prompts[:3]], headers=["category line of the prompt", "the line dispatch_task wrote"],
      title=f"Three of the {len(prompts)} rendered prompts", read="The text after the category line comes from reply_instructions, chosen by the category.")
```

+++
```python cell
records = {r["content"]["source"]["id"]: r["content"] for r in store.records(picks, "draft_reply", sandbox=False)}
table([[t, records[t]["classify"]["category"], ", ".join(sorted(before[t])), ", ".join(sorted(records[t]["draft_reply"]))]
       for t in ["T-01", "T-02", "T-04"]], headers=["ticket", "category", "fields before", "fields after"], title="What each record got",
      read="Before, every ticket got a reply. After, the spam ticket T-04 got the spam_note schema (a reason).")
check("records with a spam_note", sum("reason" in c["draft_reply"] for c in records.values()), 3)
```

+++
**What it means:** for each record, agac called both functions: the text of `reply_instructions`
replaced the `dispatch_task` call in the prompt, and the name from `pick_reply_schema` chose the
schema the model got and the answer was checked against. The three spam tickets
got a `spam_note` with a `reason`; the 21 others got a `reply`. One action, two shapes.

#### 🧪 Experiment 16.6 · What agac checks about a schema dispatch
- **What we test:** a dispatch without `schema_options`, and a function that returns a name that is
  not in the list.
- **What we do:** remove `spam_note` from `schema_options`, then remove the key.
- **What to look at:** when each mistake is caught, and how many records it costs.

This failure is the result we want.

```python cell
here.edit(picks, here.WORKFLOW_FILE, "schema_options: [reply, spam_note]", "schema_options: [reply]")
narrow = agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=picks, expect=3, show=False)
print(narrow.find(r"returned 'spam_note', which is not in schema_options \[reply\]")[0], "| failed:",
      store.dispositions(picks, sandbox=False)["draft_reply"]["failed"])
here.edit(picks, here.WORKFLOW_FILE, "    schema_options: [reply]   # every schema the function may return\n", "")
print(agac("inspect", "-w", "triage", cwd=picks, expect=1, show=False).find(r"declares no schema_options\. [^.]+\.")[0])
server.stop()
```

+++
**What it means:** a missing `schema_options` is refused before the run: the list is the contract
of every shape the action can write, and pre-flight loads each schema in it. A name outside the list
is caught only at run time, and fails only its own records (the 3 spam tickets).

Three ways to vary a prompt or a schema by record:

| Way | Good for | What it costs |
|---|---|---|
| Jinja in the prompt (`{% if %}`, an index) | Small choices of text, visible in the prompt | Logic in a template is hard to test; it cannot change the schema |
| **`dispatch_task`** | Logic in Python you can unit-test; the schema per record | The choice is hidden in a tool; the graph shows one action |
| A guard or a route to separate actions (notebook 05) | Each shape is its own action, visible in the graph, with its own retry and counts | More actions; a join if they meet again |

**Consequence:** use Jinja for a line of text, `dispatch_task` when the rule is code or the schema
changes, and separate actions when the shapes need their own checks, counts or models.

<details><summary>❓ Check: why must <code>schema_options</code> list every schema the function can return? (click)</summary>

So agac can check the action before the run: it loads each schema in the list and refuses a missing
file, and the next actions and tools know every shape they may read. A name outside the list fails
that record at run time.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** spam tickets got a full reply, and every category got the same instructions.
> - **Why it happened:** one action had one prompt text and one schema for all records.
> - **How agac solves it:** `dispatch_task('fn')` calls Python per record: in a prompt it writes
>   text, as `schema:` it picks a name from `schema_options`. Here 3 spam tickets got a `spam_note`.
> - **The limits I must admit:** the choice lives in code that the workflow file does not show; a
>   wrong name fails at run time; separate actions are easier to see and count.

+++
## Key points

1. Prompts are Jinja: filters (`tojson`, `default`, `upper`), indexes and macros render per record;
   `load_prompt`, `env()` and `templates/` macros render at load, and a load-time macro cannot get
   record data. One edit of a shared prompt marks every action that loads it.
2. A model that cannot write JSON fails every record in JSON mode. `json_mode: false` stores the
   whole answer under one `output_field`; the schema is not enforced, but `expect:` rules still run.
3. `dispatch_task('fn')` calls Python per record: in a prompt it writes text, as `schema:` it picks a
   name from `schema_options`, which pre-flight checks.
4. Use Jinja for small text choices, `dispatch_task` for testable logic or a schema per record, and
   separate actions when each shape needs its own checks and counts.

+++
## 🧠 Test yourself

1. What does `{{ seed.policy.teams }}` print without a filter, and how do you fix it?
2. When does `{{ load_prompt("triage.Voice") }}` render, and what happens when you edit `Voice`?
3. Why can a `templates/` macro not take `classify.category`?
4. What does `output_field` do, and how many fields can a text-mode action write?
5. In text mode, which checks still apply to the answer?
6. What does a prompt dispatch function receive, and what must it return?
7. Your dispatch function returns a schema name that is not in `schema_options`. What happens?

<details><summary>Answers</summary>

1. Python's repr of the dict (single quotes). Use `| tojson`, or index the value you need.
2. At load: it pastes the text into the prompt. Every action that loads `Voice` is reported as edited.
3. Only data reaches the per-record render; the macro renders at load, before any record exists.
   Define the macro in the prompt instead.
4. It names the field that holds the whole text answer. One field per action.
5. `expect:` rules on the output field. The schema is not sent and gives only warnings.
6. The record's context (the observed namespaces) as a JSON string; it returns a string, which
   replaces the call in the prompt.
7. That record fails at run time with "not in schema_options"; the others go on.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
