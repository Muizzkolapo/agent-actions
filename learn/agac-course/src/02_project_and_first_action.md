# 02 · The project and the first action

**Time:** about 45 minutes. **You need:** notebook 01.

**Questions this notebook answers:**

1. Which files make an agac project, and how does agac find them?
2. What does an action need, and where do its settings come from?
3. What does agac refuse before a run, and what does it accept without a word?
4. How do you run a workflow offline and read what it stored?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb02 as here
work = fresh_workspace("02_project_and_first_action")
```

+++
## 1. A new project

> **📌 Ask A1 · `agac init` and its templates; the `agent_actions.yml` marker.** You can create
> a project with `agac init`, say what each template writes, and explain how agac finds the
> project from any folder inside it.
>
> **Why this section:** every command in this course runs inside a project. You must know what
> makes a folder a project before you build the ticket project.

A **project** is a folder with a file named `agent_actions.yml` at its top: the **project
file**. `agac init` writes one. It has four templates; we try each:

```python cell
for template in ["default", "minimal", "full", "sandbox"]:
    agac("init", f"demo_{template}", "--template", template, cwd=work, expect=0, show=False)
rows = [[t, len([f for f in (work / f"demo_{t}").rglob("*") if f.is_file()])]
        for t in ["default", "minimal", "full", "sandbox"]]
table(rows, headers=["template", "files written"], title="What each `agac init` template writes",
      read="Three templates write only the project file and a .gitignore; `sandbox` writes a whole example project.")
```

+++
```python cell
show_file(work / "demo_minimal" / "agent_actions.yml", root=work)
```

+++
How to read the project file:

* `project_name`: a name for people; agac does not look for a folder with this name.
* `schema_path`, `seed_data_path`, `tool_path`: the folders where agac looks for schemas,
  **seed data** (fixed reference data, the same for every record; notebook 04) and Python tools
  (notebook 06).
* `default_agent_config`: settings for every action of every workflow in the project, such
  as the model. Section 3 shows which setting wins when several levels set it.

The `sandbox` template is a complete project (workflow `support_desk`) with its own tests.
Notebook 24 studies it.

> **📌 Ask A2 · `agac example` / `init list` (needs GitHub; local copies in `examples/`).** You
> can find the shipped example projects and say what the two commands do.
>
> **Why this section:** the examples show complete workflows; you will read some of them later.

`agac init list` lists the example projects on GitHub, and `agac init example NAME DIR` copies
one. Both need network access to GitHub. **Not tested here:** this course runs offline, so it
does not run them. The same examples are in this repository's `examples/` folder:

```python cell
examples = sorted(p.name for p in (COURSE.parent.parent / "examples").iterdir() if p.is_dir())
print(len(examples), "example projects:", ", ".join(examples))
```

+++
⚠️ **Docs and code disagree.** `examples/README.md` says "Six workflows"; the folder holds 12
projects (notebook 27 lists the other mistakes of that page).

+++
## 2. The ticket project, file by file

The course writes the ticket project of notebook 01 with `running_example.stage`. We look at
each file in the order agac reads them.

```python cell
triage = running_example.stage("first_action", work / "triage")
tree(triage)
```

+++
```python cell hidden
here.project_diagram();
```

+++
How to read the diagram: each grey box is a file you write; the blue box is the action
`classify`; the purple box is the store that agac writes. An arrow says what a file gives the
action. The project file gives the folders where agac looks for the other files.

Two folders follow a fixed pattern. A **workflow** named `triage` lives in
`agent_workflow/triage/`: its definition is `agent_config/triage.yml`, and its input files go
in `agent_io/staging/`. The **staging** folder holds the input: here `tickets.json`, a list of
24 tickets, each one becomes a record.

```python cell
show_file(triage / here.WORKFLOW_FILE, root=triage)
```

+++
How to read the workflow file, top to bottom:

* `name`, `description`, `version`: the workflow's name (the same as the file name), a sentence
  for people, and your own version number.
* `defaults:`: settings that every action of this workflow inherits. `json_mode: true` asks for
  a JSON answer; `model_vendor` and `model_name` choose the model; `data_source` says where the
  records come from.
* `actions:`: the list of actions. Here there is one, `classify`. Section 4 reads its lines.

#### 🧪 Experiment 2.1 · agac finds the project from any folder inside it
- **What we test:** how agac knows which project a command is about.
- **What we do:** we run `agac inspect` from a subfolder, then from a copy without the project file.
- **What to look at:** the exit code and the line `Project root`.

> **🤔 Predict first:** git finds the repository from any subfolder, because it looks for `.git`
> upward. Does agac do the same with `agent_actions.yml`?

```python cell
agac("inspect", "-w", "triage", cwd=triage / "prompt_store", expect=0, tail=2)
```

+++
This failure is the result we want: a folder without the project file is not a project.

```python cell
import shutil
no_marker = work / "no_marker"
shutil.copytree(triage, no_marker)
(no_marker / "agent_actions.yml").unlink()
agac("inspect", "-w", "triage", cwd=no_marker, expect=1, head=4)
```

+++
**What it means:** agac looks for `agent_actions.yml` in the current folder and then in each
parent folder. The first folder that has it is the **project root**. Without it, agac stops with
`ProjectNotFoundError` and exit code 1.

**Consequence:** you can run commands from any folder of the project, as with git. Two projects
must not be nested, or the inner one hides the outer one from its subfolders.

+++
## 3. Where a setting comes from

> **📌 Ask A3 · Config levels: `default_agent_config` → `defaults:` → action; `schema_path`,
> `tool_path`, seed paths.** You can say which of three levels gives an action its setting,
> and which folders the project file names.
>
> **Why this section:** a project with ten workflows sets the model once, not in every action.
> You must know which value wins when two levels disagree.

The same setting can come from three places: the project file (`default_agent_config`), the
workflow (`defaults:`) and the action itself. `agac inspect action` shows the value the action
gets. We set `model_name` at one, two and three levels:

#### 🧪 Experiment 2.2 · Which level wins?
- **What we test:** the order in which agac resolves a setting.
- **What we do:** we set `model_name` to a different word at each level, one level at a time.
- **What to look at:** the `Model` that `agac inspect action` reports.

> **🤔 Predict first:** the project says `project-level`, the workflow says `workflow-level` and
> the action says `action-level`. Which one does the action use?

```python cell
levels = work / "levels"
running_example.stage("first_action", levels)
write_files(levels, {"agent_actions.yml": running_example.PROJECT_FILE
                     + "default_agent_config:\n  model_name: project-level\n"})
here.edit_workflow(levels, "  model_name: mock\n", "")
seen = [["project file only", here.model_shown(levels)]]
```

+++
```python cell
here.edit_workflow(levels, "  model_vendor: agac-provider", "  model_name: workflow-level\n  model_vendor: agac-provider")
seen.append(["project file + workflow defaults", here.model_shown(levels)])
here.edit_workflow(levels, "    schema: classify\n", "    schema: classify\n    model_name: action-level\n")
seen.append(["project file + defaults + action", here.model_shown(levels)])
table(seen, headers=["levels that set model_name", "the model classify uses"],
      title="Three levels, one setting", read="The most specific level that sets the value wins.")
check("the action level wins", seen[-1][1], "action-level")
```

+++
**What it means:** agac uses the action's own value first, then the workflow's `defaults:`,
then the project's `default_agent_config`, then its built-in default. It is like CSS: the most
specific rule wins.

**Consequence:** put shared settings as high as they are true. Put a setting in an action only
when that action really differs, for example a stronger model for one hard action.

+++
> **📌 Ask A4 · Workflow top-level keys (strict: an unknown key is refused).** You can say
> which mistakes in which file agac refuses, and which it ignores.
>
> **Why this section:** a typo in a setting is the most common mistake. You must know where agac
> catches it and where it does not.

#### 🧪 Experiment 2.3 · A typo at each level
- **What we test:** what agac does with an unknown key in the workflow, in an action and in the
  project file.
- **What we do:** we add one wrong key at a time and run `agac inspect`.
- **What to look at:** the exit code and the message.

> **🤔 Predict first:** which of the three files refuses an unknown key?

This failure is the result we want: a typo stops the workflow before any model call.

```python cell
typos = running_example.stage("first_action", work / "typos")
here.edit_workflow(typos, 'version: "0.1.0"', 'version: "0.1.0"\nowner: support-team')
workflow_key = agac("inspect", "-w", "triage", cwd=typos, expect=1, show=False)
print(workflow_key.find(r"unknown workflow key '\w+'; valid workflow keys are [a-z_, ]+")[0])
```

+++
```python cell
running_example.stage("first_action", typos)
here.edit_workflow(typos, "    schema: classify\n", "    schema: classify\n    temprature: 0.2\n")
action_key = agac("inspect", "-w", "triage", cwd=typos, expect=1, show=False)
print(action_key.find(r"actions\.0\.temprature Extra inputs are not permitted")[0])
```

+++
This result is a problem, not a wanted failure: the project file accepts two wrong keys.

```python cell
running_example.stage("first_action", typos)
write_files(typos, {"agent_actions.yml": running_example.PROJECT_FILE + "seed_data_pth: seeds\nownr: me\n"})
project_key = agac("inspect", "-w", "triage", cwd=typos, expect=0, tail=3)
table([["workflow file, top level", "owner", workflow_key.code], ["workflow file, an action", "temprature",
        action_key.code], ["agent_actions.yml", "seed_data_pth, ownr", project_key.code]],
      headers=["where", "wrong key", "exit code"], title="One typo in each place",
      read="Exit code 1 means agac refused the workflow; 0 means it accepted the typo without a word.")
```

+++
**What it means:** the workflow file is strict: agac refuses an unknown key at the top level and
in an action, and names the valid keys. The project file is not strict: agac ignored
`seed_data_pth` and `ownr`. A misspelled optional key there falls back to its default without a
warning. (A misspelled `schema_path` is caught, but only because `schema_path` is required.)

**Consequence:** after you edit `agent_actions.yml`, check the effect, for example with
`agac inspect action`, because agac will not tell you about a typo.

<details><summary>❓ Check: you write <code>defaults: {modle_name: big}</code> in the workflow file. What happens? (click)</summary>

agac refuses it. The `defaults:` block is strict, like the rest of the workflow file: the
message names `modle_name` and lists the keys the block accepts (`docs/reference/configuration/defaults.md`,
"Every defaultable key is declared"). Only `agent_actions.yml` ignores unknown keys.
</details>

**Not tested here:** the `defaults:` typo in the check above comes from the docs page, not from a run.

+++
## 4. The action

> **📌 Ask B1 · Action fields: `name`, `intent`, `kind`, `dependencies`, `prompt`, `schema`.**
> You can name what each field of an action does, and which ones agac requires.
>
> **Why this section:** the action is the unit of every workflow; each later notebook adds to it.

```text
  - name: classify                       # unique in the workflow; other actions use it as a namespace
    intent: "Give each ticket a category and an urgency"   # required: what the action is for
    prompt: $triage.Classify             # the prompt Classify in prompt_store/triage.md
    schema: classify                     # the file schema/triage/classify.yml
    context_scope:
      observe: [source.subject, source.body]   # the only fields the prompt may read
```

Two fields are not in this action:

* `kind`: what does the work. The default is `llm` (a model call). `tool` runs your Python code
  (notebook 06), `hitl` asks a person (notebook 19), and `mcp` calls a tool of an MCP server
  (notebook 22).
* `dependencies`: the actions whose output this action reads. `classify` reads only the input,
  so it has none (notebook 04).

A **namespace** is the name in front of a field: `source.subject` is the field `subject` of the
input record; `classify.category` is the field `category` that `classify` wrote.

#### 🧪 Experiment 2.4 · What an action cannot leave out
- **What we test:** whether agac runs an action without `intent`, or without `context_scope`.
- **What we do:** we remove one field at a time and run `agac inspect`.
- **What to look at:** the exit code and the line that names the missing field.

This failure is the result we want.

```python cell
fields = running_example.stage("first_action", work / "fields")
here.edit_workflow(fields, '    intent: "Give each ticket a category and an urgency"\n', "")
no_intent = agac("inspect", "-w", "triage", cwd=fields, expect=1, show=False)
print(no_intent.find(r"actions\.0\.intent Field required")[0])
```

+++
```python cell
running_example.stage("first_action", fields)
here.edit_workflow(fields, "    context_scope:\n      observe: [source.subject, source.body]\n", "")
no_scope = agac("inspect", "-w", "triage", cwd=fields, expect=1, show=False)
print(no_scope.find(r"Hint: Add context_scope [^.]+\.")[0])
```

+++
**What it means:** agac refuses an action without `intent` (the configuration check says "Field
required") and an action without `context_scope` (the static check gives a hint). Both are
refused before any model call.

agac does not send the `intent` to the model. It is for people: the generated documentation
site shows it (`agent_actions/tooling/docs/parser.py` reads it). It makes the author say in one
sentence what the action is for; an action that needs two sentences is often two actions.

+++
> **📌 Ask C1 · The prompt store, inline prompts, `prompt_debug`.** You can write a prompt in the
> prompt store or inline, and see the exact text agac sends.
>
> **Why this section:** the prompt is the part of an action you will change most often. You
> must see what the model really receives.

The **prompt store** is the folder `prompt_store/`. Each `.md` file holds named prompts between
`{prompt Name}` and `{end_prompt}`. `prompt: $triage.Classify` means: the file `triage.md`, the
prompt `Classify`. The `{{ source.subject }}` tags are **Jinja** placeholders: agac fills them
for each record.

```python cell
show_file(triage / "prompt_store" / "triage.md", root=triage)
```

+++
A prompt can also be **inline**: the text written in the workflow file under `prompt:`.
`prompt_debug: true` prints the prompt that agac sends for each record.

#### 🧪 Experiment 2.5 · See what the model receives
- **What we test:** the exact request of an inline prompt for one record.
- **What we do:** we replace the store prompt by a short inline one that prints only the
  subject, set `prompt_debug: true`, and run in the sandbox.
- **What to look at:** the prompt for T-01 and the part called `Context Data Preview`.

```python cell
debug = running_example.stage("first_action", work / "debug")
here.edit_workflow(debug, "    prompt: $triage.Classify\n", "    prompt: |\n"
                   "      Sort this ticket. Subject: {{ source.subject }}\n    prompt_debug: true\n")
agac("run", "-w", "triage", "--sandbox", cwd=debug, expect=0, head=13)
```

+++
**What it means:** the prompt line holds the subject of T-01. The `Context Data Preview` holds
`source.body`, which the prompt does not print. The **context block** is the part of the request
after the prompt: the observed fields as JSON. By default a field that the prompt prints is not
sent again there; `source.body` is observed but not printed, so it goes in the context block.

**Consequence:** `observe` decides what the model can see, even when the prompt does not print
it. Notebook 04 shows how to control this.

+++
> **📌 Ask C3 · Schemas: shorthand, JSON Schema, inline.** You can write a schema in each of its
> forms and say what each form can and cannot say.
>
> **Why this section:** notebook 01 showed that the schema check stops a wrong answer. That works
> only if the schema says what is allowed.

The ticket project uses the **fields format**: a list of fields with a type, the allowed values
(`enum`) and `required`. A schema can also be a **JSON Schema** file, or **inline shorthand** in
the workflow file (`field: type`). `agac inspect action` shows the JSON schema agac builds and
sends with the request.

#### 🧪 Experiment 2.6 · One schema, three forms
- **What we test:** whether the three forms give the model the same schema.
- **What we do:** we write the schema as a fields file, as a JSON Schema file and as inline
  shorthand, and read the schema agac sends each time.
- **What to look at:** the allowed values of `category` and the required fields.

> **🤔 Predict first:** which form loses the four allowed categories?

```python cell
forms = running_example.stage("first_action", work / "forms")
sent = {"fields format": here.schema_sent(forms)}
write_yaml(forms, "schema/triage/classify.yml", """
name: classify
type: object
properties:
  category: {type: string, enum: [billing, technical, account, spam]}
  urgency: {type: string, enum: [low, normal, high]}
required: [category, urgency]
""")
sent["JSON Schema file"] = here.schema_sent(forms)
```

+++
```python cell
here.edit_workflow(forms, "    schema: classify\n", "    schema:\n      category: string\n      urgency: string\n")
sent["inline shorthand"] = here.schema_sent(forms)
rows = [[form, s["properties"]["category"].get("enum", "(any text)"), s.get("required", [])]
        for form, s in sent.items()]
table(rows, headers=["form", "allowed categories", "required fields"], title="The schema agac sends",
      read="The two file forms send the same schema; the shorthand keeps only the types.")
check("the shorthand has no enum", "enum" in sent["inline shorthand"]["properties"]["category"], False)
```

+++
**What it means:** the fields format and the JSON Schema file give the same result. The inline
shorthand says only "a string": no allowed values, and no required field.

**Consequence:** with the shorthand, the answer `refund` of notebook 01 would pass the check. Use
the shorthand for a quick test, and a schema file with `enum` and `required` for real work.

+++
> **🎤 Say it in the interview**
> - **The problem:** a typo in a setting, a missing field or a loose schema shows up only after
>   paid calls, or never.
> - **Why it happened:** a script reads its settings while it runs, so a mistake waits for the
>   line that uses it.
> - **How agac solves it:** agac reads the whole workflow first. The workflow file is strict
>   (unknown keys, a missing `intent` or `context_scope` are refused with exit 1), and the schema
>   becomes a JSON schema that every answer must pass.
> - **The limits I must admit:** the project file `agent_actions.yml` ignores unknown keys, so a
>   typo there is silent. The inline shorthand schema checks only types.

+++
## 5. Run offline and read the results

> **📌 Ask H1 · `--sandbox` and the mock vendor.** You can run a workflow offline, say where its
> output goes, and say what the mock's answers prove and do not prove.
>
> **Why this section:** you test every change in the sandbox before you pay for a real model.

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=0)
```

+++
How to read the output:

* `SANDBOX run: no model was called`: the mock answered; the output goes to
  `agent_io/sandbox/` and `agent_io/store/triage.sandbox.db`.
* `Discovering tools in ./tools`: agac looked for Python tools; there are none yet.
* `Step 1/1 classify` and `✓ classify 24 records`: the one action processed the 24 records.
* `1 completed` and exit code 0: every record succeeded.

> **📌 Ask J4 · `records`, `preview`, `status`, `schema`, `inspect`.** You can choose the command
> that answers a question about a workflow or its results.
>
> **Why this section:** you will read results after every run in this course.

`agac status` gives the state of each action; `agac preview` counts the records and shows them:

```python cell
agac("status", "-w", "triage", "--sandbox", cwd=triage, expect=0, head=6)
agac("preview", "-w", "triage", "--sandbox", "-A", "classify", cwd=triage, expect=0, head=14)
```

+++
`agac records` prints the stored records as JSON. `--field` picks one value from each record,
with its full path in the record:

```python cell
agac("records", "-w", "triage", "--sandbox", "-A", "classify", "--field", "content.classify",
     cwd=triage, expect=0, head=9)
```

+++
`agac schema` shows what each action reads and writes, without a run:

```python cell
agac("schema", "-w", "triage", cwd=triage, expect=0, head=8)
```

+++
How to read it: `Input` lists the fields `classify` must get (`source.body`, `source.subject`).
`Output` lists the schema's fields (`category`, `urgency`) and, by name only, the fields the action
observed (`body`, `subject`). In the stored record, `body` and `subject` stay under `source`; only
`category` and `urgency` are under `classify`:

```python cell
show_json(store.records(triage, "classify")[0]["content"], title="One stored record: its content")
```

+++
```python cell
table([["Did every action finish?", "agac status"], ["How many records, and what do they hold?", "agac preview"],
       ["What exactly did an action store?", "agac records"], ["What does each action read and write?", "agac schema"],
       ["Is the workflow valid? What does one action get?", "agac inspect, agac inspect action"],
       ["What was the outcome of each record?", "agac dispositions (notebook 01, 03)"]],
      headers=["question", "command"], title="Which command answers which question",
      read="Add --sandbox to the commands that read results, to read the sandbox output.")
```

+++
#### 🧪 Experiment 2.7 · What the mock's answers are worth
- **What we test:** whether the mock's categories are correct.
- **What we do:** we compare the 24 stored categories with the correct labels a person wrote
  (`running_example.gold()`).
- **What to look at:** how many of 24 match.

> **🤔 Predict first:** four categories are possible. How many of 24 do you expect a fake model
> to get right?

```python cell
mock = store.answers(triage, "classify", "category")
gold = running_example.gold()
right = sum(mock[t] == gold[t]["category"] for t in gold)
print(right, "of 24 categories match the correct label")
check("mock categories that match", right, 6)
table([[t, mock[t], gold[t]["category"]] for t in ["T-01", "T-02", "T-04"]],
      headers=["ticket", "mock answer", "correct label"], title="Three records",
      read="The mock's answer fits the schema, but it does not come from the ticket's meaning.")
```

+++
**What it means:** about one in four, as a guess among four values would get. The mock's answers
fit the schema, and they are the same for the same action, prompt text and attempt, so a run is
repeatable. They do not come from the meaning of the ticket.

**Consequence:** the sandbox tests the **wiring**: files, references, schemas, the order of actions,
failures and retries. It does not test the quality of the answers. Quality needs a real model or a
stand-in that follows the prompt (notebooks 08 and 21).

+++
### Two offline modes

A run **without** `--sandbox` on `model_vendor: agac-provider` also uses the mock, and also costs
nothing. The difference is where the results go.

#### 🧪 Experiment 2.8 · Sandbox run and real run on the mock
- **What we test:** which files each mode writes.
- **What we do:** we run the same project without `--sandbox`, and list the store files.
- **What to look at:** the store file each run wrote, and which command reads it.

```python cell
agac("run", "-w", "triage", cwd=triage, expect=0, tail=2)
stores = sorted(p.name for p in (triage / "agent_workflow/triage/agent_io/store").glob("*.db"))
print("store files:", stores)
check("two separate stores", stores, ["triage.db", "triage.sandbox.db"])
```

+++
```python cell
table([["agac run --sandbox", "triage.sandbox.db, agent_io/sandbox/", "add --sandbox", "testing changes; never touches real results"],
       ["agac run on agac-provider", "triage.db, agent_io/logs/", "no flag", "lessons that need real output tables (notebook 18)"]],
      headers=["mode", "writes", "read it with", "use it for"], title="The two offline modes",
      read="Both modes use the mock; they write to different files, so a sandbox run never changes real results.")
```

+++
#### 🧭 Decision D2 · Why is an action one unit of outcome, with a required `intent`, in a static graph?

| Option | What we gain | What it costs |
|---|---|---|
| A step is any code: it may call the model many times and decide the next step while it runs | Full freedom | Nothing outside the step knows its inputs, its outputs or its outcome per record, so a failure inside it cannot be retried alone |
| **An action: one declared job per record, with named inputs (`context_scope`), a schema and an `intent`; the actions form a graph fixed before the run (agac)** | Each record has one outcome at each action, so retry and reruns can be exact. agac checks every reference, schema and key before the first call | A multi-step task becomes several actions. A loop or a branch must be declared in advance (notebook 15) |
| A graph that grows while it runs (an agent that picks its next tool) | Adapts to each input | You cannot check it, count its calls or test it before it runs |

**Choice:** a fixed graph of declared actions, because a job that agac can read before it runs
can be refused early, shown, tested in the sandbox and repaired record by record. The required
`intent` keeps each action to one job a person can name.

**In production:** some jobs need the model to choose its next step. **The sign that would make
us change:** you declare branches and loops for many cases that never happen, or the graph changes
for each input. Then an agent loop fits better, and you lose the checks before the run.

+++
## Key points

1. A project is a folder with `agent_actions.yml`; agac finds it from any subfolder. A workflow
   is `agent_workflow/<name>/agent_config/<name>.yml`, with its input in `agent_io/staging/`.
2. An action needs a `name`, an `intent`, a `prompt` and a `context_scope`; a `schema` says what
   an answer may hold. A setting comes from the action, else `defaults:`, else `default_agent_config`.
3. agac refuses an unknown key in the workflow file and a missing `intent` or `context_scope`
   before any call. It ignores unknown keys in `agent_actions.yml`, and the inline shorthand
   schema checks only types.
4. `agac run --sandbox` uses the mock and writes apart from real results; read with `status`,
   `preview`, `records`, `schema` and `inspect`. The mock tests the wiring, not the quality.

+++
## 🧠 Test yourself

1. You run `agac status -w triage` from `prompt_store/`. Does it work? Why?
2. The project file sets `model_name: a`, `defaults:` sets `b`, and the action sets nothing.
   Which model does the action use?
3. You misspell `tool_path` as `tool_pth` in `agent_actions.yml`. What does agac say?
4. Why does agac require an `intent` if it never sends it to the model?
5. Which schema form loses the allowed values of a field?
6. The mock got 6 of 24 categories right. Is the workflow broken?
7. Where does a sandbox run write its store, and how do you read it?

<details><summary>Answers</summary>

1. Yes. agac looks for `agent_actions.yml` in the folder and its parents, and finds the project root.
2. `b`: the workflow's `defaults:` is more specific than the project's `default_agent_config`.
3. Nothing. The project file ignores unknown keys, so agac uses the default tool folder.
4. It is for people and the generated documentation: it states the action's one job, and it
   makes the author notice an action that does two jobs.
5. The inline shorthand (`category: string`): it keeps the type only.
6. No. The mock's answers are fake; the sandbox tests the wiring, not the quality.
7. In `agent_io/store/triage.sandbox.db` and `agent_io/sandbox/`. Add `--sandbox` to the read commands.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
