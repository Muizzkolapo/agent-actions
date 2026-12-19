# 27 · Appendix: where the docs and the code disagree

**Time:** about 40 minutes. **You need:** notebook 02.

**Questions this notebook answers:**

1. Where do the docs, the skills and the messages of v5.1.0 say something the code does not do?
2. How do you check a claim of the docs against the code yourself?
3. Which of the known cases are fixed in v5.1.0, and which still hold?

```python cell
%run ../course_helpers/setup.py
import json, shutil, yaml
from course_helpers.extra import nb27 as here
work = fresh_workspace("27_appendix_docs_vs_code")
triage = running_example.stage("first_action", work / "triage")
```

+++
**🔁 Review first** (notebooks 24 to 26):

1. How many expectations of `agac sandbox check` does the starter project (`support_desk`) pass,
   and what does `sandbox check` compare?
2. Capstone B asks you to design a workflow for a new domain. Which method gives the steps?
3. Which decision answers "why does an edit of a prompt re-run nothing?"

<details><summary>Answers</summary>

1. 58 of 58. It compares a sandbox run with `sandbox_expected.yml`: the exit code, the scenario
   counts, and the status and record counts of each action.
2. The 9-step design method of the `agac-workflow-design` skill (notebook 23).
3. D12: a rerun must be named (`--rerun`), so a run never pays again for records by surprise.
</details>

+++
## How to read this appendix

**Docs drift** is a docs page, a skill or a message that no longer says what the code does. Each
section below is one case, numbered as in `PLAN.md` section 9. Its Markdown says what the docs
claim and why it matters; its code cell shows what the code does:

* `here.claim(path, words, line)` finds the claim by its words, prints its path and line, and
  checks the line number, so a changed page stops the build of this notebook. A path that starts
  with `agent_actions/` is the installed code (v5.1.0, in `.venv`).
* Then a run shows the real behavior, or, when a run is not possible, a short quote of the code.
* `here.record(...)` keeps the status of the case for the summary table at the end.

The rule of the whole course: when the docs and the code disagree, the code wins.

+++
## Case 1 · The mock's answers "do not depend on the prompt"

**The docs say** in five places that a sandbox tuning cannot find a better prompt because the
mock's answers do not depend on the prompt. **Why it matters:** `--accept --sandbox` is right to
refuse, but for the wrong reason. The mock follows the prompt's *text*, not its meaning, so a
sandbox score of a new prompt moves by chance (notebook 21, Experiment 21.4).

```python cell
here.claim("docs/reference/cli/tune.md", "The answers of the mock do not depend on the prompt", 164)
here.claim("docs/guides/prompt-tuning.md", "do not depend on the prompt, so a sandbox tuning", 151)
here.claim("agent_actions/skills/agac-agent-skills/references/prompt-engineering.md", "do not depend on the prompt", 71)
here.claim("agent_actions/cli/tune.py", "do not depend on the prompt", 26)
here.claim("agent_actions/tune/proposal.py", "do not depend on the prompt", 114)
here.claim("agent_actions/llm/providers/agac/client.py", 'seed_key = f"{action}:{prompt}"')
```

+++
#### 🧪 Experiment 27.1 · One line more in the prompt
- **What we test:** whether the mock's answers change when the prompt text changes.
- **What we do:** a sandbox run; then one line added to the prompt and `--rerun classify`; then
  the line removed and `--rerun classify` again.
- **What to look at:** how many of the 24 answers change each time.

> **🤔 Predict first:** if the answers did not depend on the prompt, how many would change?

```python cell
answers = here.answers                       # {ticket: (category, urgency)} of the stored answers
line, extra = "A ticket that blocks the customer's work is high.", "\nLow urgency: praise, spam, and questions that do not block work."
agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=0, show=False)
prompt_a = answers(triage)
here.edit(triage, line, line + extra, "prompt_store/triage.md")
agac("run", "-w", "triage", "--sandbox", "--rerun", "classify", cwd=triage, expect=0, show=False)
prompt_b = answers(triage)
here.edit(triage, line + extra, line, "prompt_store/triage.md")
agac("run", "-w", "triage", "--sandbox", "--rerun", "classify", cwd=triage, expect=0, show=False)
changed, back = [sum(prompt_a[t] != other[t] for t in prompt_a) for other in (prompt_b, answers(triage))]
table([["A → B (one line added)", changed], ["B → A (line removed)", back]], headers=["change", "answers that differ from A (of 24)"],
      title="The mock and the prompt text", read="A new text gives new answers; the old text gives the old ones back.")
here.record("1", "mock 'does not depend on the prompt'", "docs/reference/cli/tune.md:164", changed > 0, "21")
```

+++
**What it means:** one line changed 23 of 24 answers, and the old text brought every old answer
back. The mock seeds its answers with the action name and the rendered prompt text
(`seed_key` above).

**Consequence:** the five places should say "the mock's answers do not follow the prompt's
meaning". The wrong sentence makes a reader expect a sandbox tuning to stay `unchanged`; it can
report a higher sample score by chance.

+++
## Case 2 · The skill says the mock "answers at random"

**The docs say** (the `agac-workflow-design` skill, three files) that the mock answers at random.
**Why it matters:** "at random" means that two runs cannot be compared. They can: the same action
and prompt text give the same answers, which is what lets `sandbox_expected.yml` pin the counts
of a run. A new prompt text or a later attempt (case d) changes an answer; a new run does not.

```python cell
here.claim("agent_actions/skills/agac-workflow-design/SKILL.md", "The offline mock answers at random", 173)
here.claim("agent_actions/skills/agac-workflow-design/references/building-blocks.md", "the mock answers at random", 77)
here.claim("agent_actions/skills/agac-workflow-design/references/worked-example.md", "The mock answers at random", 237)
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, show=False)
same = sum(prompt_a[t] == answer for t, answer in answers(triage).items())
print("the same answer in a --fresh run:", same, "of 24")
here.record("2", "skill: the mock 'answers at random'", "agac-workflow-design/SKILL.md:173", same == 24, "22")
```

+++
## Case 3 · The install page shows v3.0.0

**The docs say** that `agac --version` prints `v3.0.0`. **Why it matters:** a reader who compares
the output with the page thinks the install is wrong, or keeps an old version.

```python cell
here.claim("docs/installation.md", "Agent Actions CLI v3.0.0", 55)
version = agac("--version", cwd=triage, expect=0)
here.record("3", "the install page shows v3.0.0", "docs/installation.md:55", "v3.0.0" not in version.text, "00")
```

+++
## Case 4 · The knowledge guide names a step that does not exist

**The docs say** that the starter project's help search runs as the step
`reply_round_iter1__draft_reply__help`, and show `agac records` for it. **Why it matters:** the
documented command fails. The search belongs to the action `answer_card`, not to `draft_reply` in
the loop, so its step is `answer_card__help`.

```python cell
here.claim("docs/guides/knowledge.md", "Its step in the first round is `reply_round_iter1__draft_reply__help`", 591)
agac("init", "starter", "--template", "sandbox", cwd=work, expect=0, show=False)
starter = work / "starter"
agac("run", "-w", "support_desk", "--sandbox", "--wait", cwd=starter, expect=0, tail=2)
agac("records", "-w", "support_desk", "--sandbox", "-A", "reply_round_iter1__draft_reply__help", cwd=starter, expect=1, tail=1)
steps = list(store.dispositions(starter, workflow="support_desk"))
print("steps that end in __help:", [s for s in steps if s.endswith("__help")])
here.record("4", "a retrieve step name that does not exist", "docs/guides/knowledge.md:591", "answer_card__help" in steps, "17")
```

+++
## Case 5 · "Tool actions do not generate prompt traces"

**The docs say** that only LLM actions write traces, so you debug a tool without them. **Why it
matters:** a tool action's trace (vendor `tool`) holds what the tool got and what it returned,
record by record: the first place to look when a tool misbehaves. The cell adds a tool action
`mark` to a copy of the ticket project.

```python cell
here.claim("docs/guides/troubleshooting.md", "Tool actions do not generate prompt traces", 325)
tools = running_example.stage("first_action", work / "tools")
write_files(tools, {"tools/mark.py": "from agent_actions import udf_tool\n\n\n@udf_tool()\ndef mark(data: dict, **kwargs) -> dict:\n    return {'processed': True}\n",
                    "schema/triage/processed.yml": "name: processed\nfields:\n  - {id: processed, type: boolean, required: true}\n"})
here.edit(tools, "      observe: [source.subject, source.body]\n", "      observe: [source.subject, source.body]\n"
          "  - name: mark\n    kind: tool\n    impl: mark\n    intent: \"Mark each ticket\"\n    schema: processed\n"
          "    context_scope:\n      observe: [source.subject]\n")
agac("run", "-w", "triage", "--sandbox", cwd=tools, expect=0, show=False)
traced = agac("traces", "-w", "triage", "--sandbox", "--vendor", "tool", "--count", cwd=tools, expect=0, head=1)
here.record("5", "tool actions write no traces", "docs/guides/troubleshooting.md:325", int(traced.out.split()[0]) > 0, "20")
```

+++
## Case 6 · `inspect` lists a `dependencies` drill-down

**The docs say** that `agac inspect` has three drill-downs: `dependencies`, `action` and
`context`. **Why it matters:** the documented command is a usage error (exit 2). `inspect` has
two drill-downs; `agac inspect -w W` itself lists the actions.

```python cell
here.claim("docs/reference/cli/index.md", "the `dependencies`, `action` and `context` drill-downs", 176)
missing = agac("inspect", "dependencies", "-w", "triage", cwd=triage, expect=2, tail=1)
commands = agac("inspect", "--help", cwd=triage, expect=0, show=False).text.split("Commands:")[1]
print("the drill-downs of inspect:", [line.split()[0] for line in commands.splitlines() if line.strip()])
here.record("6", "an inspect drill-down that does not exist", "docs/reference/cli/index.md:176", missing.code == 2, "02")
```

+++
## Case 7 · "Each skill names the other four"

**The docs say** that each skill names the other four. **Why it matters:** a small slip, but a
reader looks for a fifth skill. There are four, and each names the three others under "Related
skills".

```python cell
here.claim("docs/guides/skills/index.md", "Each skill names the other four", 33)
named = {skill.name: len(here.related_skills(skill.name)) for skill in sorted((here.PACKAGE / "skills").glob("agac-*"))}
print(len(named), "skills; the others each one names:", named)
here.record("7", "'each skill names the other four'", "docs/guides/skills/index.md:33", set(named.values()) == {3}, "22")
```

+++
## Case 8 · `--use-tools` is stored and never read

**The docs say** that `agac run --use-tools` lets actions use tools. **Why it matters:** a reader
thinks that tool actions need the flag. They run without it (case 5 ran a tool action without
it). The cell lists every line of the code that names `use_tools`: the flag travels from the
command to the runner, which stores it as `self.use_tools` (`workflow/runner.py:104`), and no line
reads it again.

```python cell
here.claim("docs/reference/cli/run.md", "| `--use-tools` |", 53)
for found in here.lines_with("use_tools"):
    print(found)
readers = [found for found in here.lines_with("self.use_tools") if "= use_tools" not in found]
here.record("8", "--use-tools does nothing", "docs/reference/cli/run.md:53", readers == [], "06")
```

+++
## Case 9 · `return_last` of `retry:` and of `expect:` mixed up

**The docs say** two different things about a record that used all its retries: the lifecycle
page says it "carries the result of the last attempt"; the retry page says agac "keeps no
response". **Why it matters:** a reader expects a best-effort answer to flow downstream after the
retries. There is none: the record is `exhausted` with an empty output, and `agac retry` is the way
to get an answer. The lifecycle page describes `return_last` of `expect:`, which keeps the last
answer with its failed verdict (notebook 07).

```python cell
here.claim("docs/guides/record-lifecycle.md", "the record carries the result of the last attempt", 165)
here.claim("docs/reference/execution/retry.md", "marks the record `exhausted` and keeps no response", 62)
retried = running_example.stage("first_action", work / "retried")
here.edit(retried, "  model_name: mock\n", "  model_name: mock\n  retry: {max_attempts: 2, on_exhausted: return_last}\n")
write_yaml(retried, "sandbox.yml", "seed: 7\nactions:\n  classify:\n    errors: {rate: 0.25, kinds: [rate_limit]}\n")
agac("run", "-w", "triage", "--sandbox", cwd=retried, expect=3, tail=2)
exhausted = [r for r in store.records(retried, "classify") if r["_state"] == "exhausted"]
print(len(exhausted), "exhausted records; the classify output of the first:", exhausted[0]["content"]["classify"])
here.record("9", "retry's return_last 'carries the last attempt'", "docs/guides/record-lifecycle.md:165", exhausted[0]["content"]["classify"] == {}, "10")
```

+++
## Case 10 · Workflows in the design patterns that agac refuses

**The docs say** (by example): the design-patterns page shows workflows with a `name:` and an
`actions:` list, ready to copy. Some of their actions have no `intent` or no `context_scope`.
**Why it matters:** the patterns page is where people copy from, and agac refuses each of these
before the first call: every action needs an `intent` (`config/schema.py:633`), and preflight
refuses an action without `context_scope` (notebook 02, Experiment 2.4). The cell lists the blocks,
then removes `intent` from the ticket project to show the refusal.

```python cell
rows = []
for start, text in here.yaml_blocks("docs/guides/design-patterns.md"):
    workflow = yaml.safe_load(text)
    for action in (workflow.get("actions") or []) if isinstance(workflow, dict) else []:
        lacking = [key for key in ("intent", "context_scope") if isinstance(action, dict) and "name" in action and key not in action]
        if lacking:
            rows.append([f"line {start}", workflow.get("name", "(no name)"), action["name"], ", ".join(lacking)])
table(rows, headers=["block", "workflow", "action", "missing"], title="docs/guides/design-patterns.md",
      read="Each row is an action of a workflow block of the page that agac would refuse.")
here.claim("agent_actions/config/schema.py", 'intent: str = Field(..., description="Clear description of action purpose")', 633)
here.edit(triage, '    intent: "Give each ticket a category and an urgency"\n', "")
print(agac("inspect", "-w", "triage", cwd=triage, expect=1, show=False).find(r"actions\.0\.intent Field required")[0])
here.edit(triage, "    prompt: $triage.Classify\n", '    intent: "Give each ticket a category and an urgency"\n    prompt: $triage.Classify\n')
here.record("10", "pattern workflows lack intent or context_scope", "docs/guides/design-patterns.md", len(rows) > 0, "23")
```

+++
## Case 11 · A schema mismatch "fails the action"

**The docs say:** the diagram of the validation layers ends a schema failure without repair in
`Action Fails`. **Why it matters:** a reader who trusts it designs for "one bad answer stops the
action". In v5.1.0 one bad answer costs only its own record, and `agac retry` asks again for it.

```python cell
here.claim("docs/reference/validation/output-validation.md", "G -->|No| H[Action Fails]", 21)
```

+++
#### 🧪 Experiment 27.2 · Two answers outside the schema
- **What we test:** what a schema mismatch fails: the action or the record.
- **What we do:** a local model server (`here.refund_model`) answers `refund`, which is not an
  allowed category, for the two tickets that ask for a refund. We run without `--sandbox`.
- **What to look at:** the exit code and the dispositions of `classify`.

> **🤔 Predict first:** does the action stop, or do the other 22 records get an answer?

This failure is the result we want:

```python cell
local = running_example.stage("first_action", work / "local")
server = StubModel(here.refund_model).start()
here.use_local(local, server)
mismatch = agac("run", "-w", "triage", cwd=local, expect=3, show=False)
server.stop()
counts = store.dispositions(local, sandbox=False)["classify"]
table([[name, counts[name]] for name in ("success", "failed")], headers=["disposition", "records"],
      title="classify after two answers outside the schema", read="Only the two records with a bad answer failed.")
here.record("11", "a schema mismatch fails the action", "docs/reference/validation/output-validation.md:21", counts["success"] == 22, "01, 07")
```

+++
**What it means:** the action finished with exit code 3: 22 records succeeded and 2 failed with
the reason `parse_error`. **Consequence:** the diagram should end in "Record fails". The run's
warning has its own problem (case a, below).

+++
## Case 12 · The documentation site: static files, or a server?

**The docs say** both: the tuning view and the run comparison "need the `agac docs` server", and
the site "does not require a backend server". **Why it matters:** a team that hosts a static copy
(S3, Netlify) loses those views, and the page told them they need no server. The code: the
`agac docs` server answers the API routes those views call.

```python cell
here.claim("docs/reference/documentation-site.md", "The view and the comparison need the `agac docs` server", 103)
here.claim("docs/reference/documentation-site.md", "It does not require a backend server", 140)
api = [found for found in here.lines_with('_PATH = "/api/', "tooling/docs") if "server.py" in found]
print("\n".join(api))
here.record("12", "the docs site: no server, or a server", "docs/reference/documentation-site.md:103, 140", len(api) > 0, "20")
```

+++
## Case 13 · Ollama batch: the two pages now agree

`PLAN.md` found that the configuration reference and the run-modes page disagreed on Ollama batch.
In v5.1.0 both pages say the same thing, and so does the code: Ollama has no batch API, so agac
sends the records of a `run_mode: batch` action from its own process, `batch_max_workers` at a time.

```python cell
here.claim("docs/reference/configuration/index.md", "An Ollama action in `run_mode: batch` sends its records from the Agent Actions process", 361)
here.claim("docs/reference/execution/run-modes.md", "Ollama has no batch API.", 78)
here.claim("agent_actions/llm/providers/ollama/batch_client.py", "Both vendors use the same in-process loop", 4)
here.record("13", "Ollama batch: two pages disagree", "configuration/index.md, run-modes.md", False, "13")
```

+++
## Case 14 · Where a failed render of a workflow goes

**The docs say** that agac saves a workflow whose render fails in `artefact/rendered_workflows/`.
**Why it matters:** that file shows what Jinja produced, the first thing to read when a templated
workflow breaks (notebook 15), and the page sends you to the wrong folder. The code saves it in
`.agent-actions/cache/rendered_workflows/<workflow>_failed.yml` (`prompt/render_workflow.py`,
`_save_failed_render`). The cell breaks the YAML of a copy and looks for the file.

```python cell
here.claim("docs/reference/execution/artifacts.md", "Partial rendered configs saved when preflight render fails", 23)
broken = running_example.stage("first_action", work / "broken")
here.edit(broken, 'version: "0.1.0"', 'version: "0.1.0"\ntags: [{{ "a" }}')
agac("inspect", "-w", "triage", cwd=broken, expect=1, head=3)
saved = sorted(str(p.relative_to(broken)) for p in broken.rglob("*_failed.yml"))
print("saved:", saved)
here.record("14", "failed renders in artefact/rendered_workflows/", "docs/reference/execution/artifacts.md:23",
            saved == [".agent-actions/cache/rendered_workflows/triage_failed.yml"], "15")
```

+++
## Case 15 · Non-JSON mode: validation "None"

**The docs say** two things on one page: the table says a text-mode action has no validation
("None"), and line 16 says that a rule on the `output_field` reads the text. **Why it matters:**
"None" suggests that a text action cannot be checked. The code agrees with line 16: a text action
has no schema check, but its `expect:` rules run. The cell gives `classify` a text output and a
rule on its length.

```python cell
here.claim("docs/guides/non-json-mode.md", "| Validation | Schema validation + `expect:` repair | None", 22)
here.claim("docs/guides/non-json-mode.md", "A rule on the `output_field`, such as an `llm_judge`, reads that text", 16)
text_mode = running_example.stage("first_action", work / "text_mode")
here.edit(text_mode, "    schema: classify\n", "    json_mode: false\n    output_field: note\n    expect:\n      repair: none\n"
          "      expectations:\n        - {id: short_note, type: word_count_between, field: note, params: {min: 1, max: 5}}\n")
agac("run", "-w", "triage", "--sandbox", cwd=text_mode, expect=0, show=False)
report = json.loads(agac("expect", "report", "-w", "triage", "--sandbox", "--json", cwd=text_mode, expect=0, show=False).out)
print("verdicts of short_note:", report["actions"][0]["rules"][0])
here.record("15", "non-JSON mode: 'no validation'", "docs/guides/non-json-mode.md:22 vs 16", report["actions"][0]["records"] == 24, "16")
```

+++
## Case 16 · The store's `run_label` table is in no docs page

**The docs** (`reference/data-io/index.md`, `output-format.md`) describe the tables of the store,
but not `run_label`. **Why it matters:** the store is a covered interface of the stability policy
(notebook 22) only for the tables the docs describe. `run_label` maps each run id to its
`--label`; a script that reads it relies on something that may change in any release.

```python cell
agac("run", "-w", "triage", "--label", "first", cwd=triage, expect=0, show=False)
tables = here.tables_of(triage / "agent_workflow/triage/agent_io/store/triage.db")
table([[name, here.mentions(name)] for name in tables], headers=["table in triage.db", "docs pages that name it"],
      title="The tables of the store", read="Every table but run_label appears in the docs.")
here.record("16", "the store's run_label table is undocumented", "docs/reference/data-io/index.md", here.mentions("run_label") == 0, "03, 20")
```

+++
## Case 17 · `agac retry --help` mentions `--wait`

**The message says** that each pass of `--wait` carries the label. **Why it matters:** a reader
looks for a `--wait` that `retry` does not take. `run` and `retry` share the help text of
`--label` (`cli/cli_decorators.py`).

```python cell
help_text = agac("retry", "--help", cwd=triage, expect=0, show=False).text
print("\n".join(line for line in help_text.splitlines() if "--wait" in line or "--label" in line))
has_wait = any(line.startswith("  --wait") for line in help_text.splitlines())   # an option line, not wrapped text
here.claim("agent_actions/cli/cli_decorators.py", "Each pass of --wait carries it", 169)
here.record("17", "retry --help: --label mentions --wait", "agac retry --help", not has_wait and "--wait" in help_text, "10")
```

+++
## Case 18 · `examples/README.md`

**The docs say** six workflows, `record_limit: 2` in each, `ollama pull qwen3:8b`, and a
`docs/flow.png` in each example. **Why it matters:** the README is the first page of the
examples: a reader pulls the wrong model and expects two records where all of them run.
**Not tested here:** the rows of the README's pattern index.

```python cell
for words, line in [("Six workflows", 3), ("record_limit: 2", 30), ("qwen3:8b", 36), ("flow.png", 66)]:
    here.claim("examples/README.md", words, line)
examples = here.REPO / "examples"
configs = [f.read_text() for f in examples.rglob("agent_config/*.yml")]
limits = sorted({line.strip() for text in configs for line in text.splitlines() if "record_limit:" in line})
models = sorted({line.split("model_name:")[1].split("#")[0].strip(" ,\"") for text in configs for line in text.splitlines() if "model_name:" in line})
projects = [p.name for p in examples.iterdir() if (p / "agent_actions.yml").exists()]
print(len(projects), "projects | record_limit lines:", limits, "| flow.png files:", len(list(examples.rglob("flow.png"))), "| models:", models)
here.record("18", "examples/README.md counts and names", "examples/README.md:3, 30, 36, 66", len(projects) != 6, "02")
```

+++
## Case 19 · `examples/release_notes` writes a file during a sandbox run

**The docs say** that the sandbox keeps its output apart from real output, and the example's
README tells you to run it in the sandbox. **Why it matters:** the example's sink `publish` (a
terminal tool) runs its own code in a sandbox run and writes the notes into the project, where a
real run writes them: a sandbox run can overwrite real release notes with notes from fake answers.

```python cell
here.claim("docs/guides/sandbox.md", "The output of a sandbox run is kept apart from the output of real runs", 9)
here.claim("examples/release_notes/README.md", "agac run -w release_notes --sandbox", 26)
```

+++
#### 🧪 Experiment 27.3 · A sink in a sandbox run
- **What we test:** whether a sandbox run of `release_notes` writes into the project.
- **What we do:** we copy the example into `work/`, run it with `--sandbox`, then stub its sink in
  `sandbox.yml` and run again from a clean folder.
- **What to look at:** whether `release/RELEASE_NOTES.md` exists after each run.

> **🤔 Predict first:** a sandbox run calls no model. Does it write `release/RELEASE_NOTES.md`?

This failure is the result we want:

```python cell
notes = work / "release_notes"
shutil.copytree(here.REPO / "examples/release_notes", notes)
agac("run", "-w", "release_notes", "--sandbox", cwd=notes, expect=0, tail=2)
written_before = (notes / "release/RELEASE_NOTES.md").exists()
shutil.rmtree(notes / "release")
write_yaml(notes, "sandbox.yml", "actions:\n  publish:\n    stub: true     # the sink's code does not run\n")
agac("run", "-w", "release_notes", "--sandbox", "--fresh", cwd=notes, expect=0, show=False)
table([["no scenario", written_before], ["publish: stub: true", (notes / "release/RELEASE_NOTES.md").exists()]],
      headers=["sandbox run", "release/RELEASE_NOTES.md written"], title="The sink of release_notes",
      read="A tool action runs its own code in a sandbox run, also a terminal sink that writes a file.")
here.record("19", "release_notes' sink writes during a sandbox run", "examples/release_notes/README.md:26", written_before, "23")
```

+++
**What it means:** without a scenario, `publish` ran and wrote the file; stubbed, it ran nothing.
The sandbox guide is right about what agac itself writes, but a tool action is your code.
**Consequence:** stub every sink in `sandbox.yml`, or check `is_sandbox_run()` in the tool
(notebook 06). The example should ship that stub.

+++
## Case 20 · A macOS-only command in `examples/species_id_cards`

**The docs say** `sed -i '' 's/.../.../' file`. **Why it matters:** GNU sed (Linux) reads `''` as
the script and the real script as a file name, so the command fails and the workflow keeps
`model_vendor: openai`. A portable form is `sed -i.bak 's/.../.../' file`.

```python cell
here.claim("examples/species_id_cards/README.md", "sed -i ''", 37)
sample = work / "sed_test.yml"
sample.write_text("model_vendor: openai\n")
result = run("sed", "-i", "", "s/model_vendor: openai/model_vendor: agac-provider/", str(sample), expect=2, tail=1)
print("the file after the command:", sample.read_text().strip())
here.record("20", "species_id_cards README: macOS-only sed -i ''", "examples/species_id_cards/README.md:37", result.code != 0, "02")
```

+++
## Case 21 · Skill rule 1: "Every dependency needs at least one field in observe"

**The docs say** (rule 1 of `agac-agent-skills`) that each dependency needs a field in `observe`.
**Why it matters:** the rule is stricter than the code. Following it is safe, but an assistant that
obeys it observes a field (and pays its tokens) that the action does not need. The cell moves
`summarize.summary` of `draft_reply` (notebook 04) from `observe` to `passthrough`; the hint of
agac's own refusal names both lists.

```python cell
here.claim("agent_actions/skills/agac-agent-skills/SKILL.md", "Every dependency needs at least one field in observe", 12)
anchor = running_example.stage("data_flow", work / "anchor")
here.edit(anchor, "summarize.summary, source.tier]\n      passthrough: [source.id]", "source.tier]\n      passthrough: [source.id, summarize.summary]")
here.edit(anchor, "What the customer needs: {{ summarize.summary }}\n", "", "prompt_store/triage.md")
passthrough_only = agac("inspect", "-w", "triage", cwd=anchor, expect=0, tail=3)
here.claim("agent_actions/services/preflight_service.py", "Add an observe or passthrough field for each dependency", 341)
here.record("21", "skill: a dependency needs a field in observe", "agac-agent-skills/SKILL.md:12", passthrough_only.code == 0, "04, 22")
```

+++
## Case 22 · `ARCHITECTURE.md` of the skills is out of date

**The docs say** that `agac-agent-skills` has 7 reference files and that `agac-workflow-design`
has `display-ids.md` and `consensus.md`. **Why it matters:** a maintainer who adds a skill file
follows this map, and the map is wrong.

```python cell
here.claim("agent_actions/skills/ARCHITECTURE.md", "references/ (7)", 17)
here.claim("agent_actions/skills/ARCHITECTURE.md", "display-ids.md", 18)
skills = here.PACKAGE / "skills"
references = here.count_files(skills / "agac-agent-skills/references")
print("agac-agent-skills/references:", references, "files")
print("agac-workflow-design/references:", sorted(p.name for p in (skills / "agac-workflow-design/references").iterdir()))
here.record("22", "skills ARCHITECTURE.md file counts", "agent_actions/skills/ARCHITECTURE.md:17", references != 7, "22")
```

+++
## Small case A · "seventeen small projects"

**The docs say** that a fixture folder holds seventeen small projects. **Why it matters:** little,
but a reader looks for 17 `agent_actions.yml` files. It is one project with 17 workflows.

```python cell
here.claim("docs/reference/validation/expectations.md", "seventeen small projects", 71)
fixture = here.REPO / "tests/integration/fixtures/expectation_authors"
project_files = len(list(fixture.rglob("agent_actions.yml")))
print("project files:", project_files, "| workflows:", len(list((fixture / "agent_workflow").iterdir())))
here.record("A", "'seventeen small projects'", "docs/reference/validation/expectations.md:71", project_files == 1, "07")
```

+++
## Small case B · `return data` in the tools reference

**The docs say** (the first example of the tools page): add a field to the input and return the
whole input. **Why it matters:** the first example a reader copies fails on every record. The
returned dict holds the input's namespaces (`source`), which the output schema does not declare.
A tool returns its own fields only (case 5's `return {'processed': True}` works).

```python cell
here.claim("docs/reference/tools/index.md", "data['processed'] = True", 87)
write_files(tools, {"tools/mark.py": "from agent_actions import udf_tool\n\n\n@udf_tool()\ndef mark(data: dict, **kwargs) -> dict:\n    data['processed'] = True\n    return data\n"})
copied = agac("run", "-w", "triage", "--sandbox", "--rerun", "mark", cwd=tools, expect=1, show=False)
print(copied.find(r"Additional properties are not allowed \('\w+' was unexpected\)")[0])
here.record("B", "'return data' passes the output schema", "docs/reference/tools/index.md:87", copied.code == 1, "06")
```

+++
## Case a · "the answer did not parse" for an answer that parsed

Found in notebook 01 (Experiment 1.6). **The message says** that the answer did not parse.
**Why it matters:** the answer was valid JSON; one value broke the enum. The message sends you to
look for broken JSON instead of a value outside the schema. The run of case 11 printed it:

```python cell
print(mismatch.find(r"Schema validation warning for 'classify': the answer did not parse[^.]*")[0])
print(mismatch.find(r"'refund' is not one of \[[^\]]*\]")[0])
here.record("a", "'the answer did not parse' for a schema mismatch", "a warning of agac run", bool(mismatch.find("did not parse")), "01")
```

+++
## Case b · `agac schema` lists observed fields under "Output"

Found in notebook 02. **The docs say** that "Output" lists the fields the action produces for
downstream actions. **Why it matters:** the `Output` of `classify` also lists `body` and
`subject`, which it only observed, and a downstream action that reads `classify.subject` is
refused: the field stays under `source`.

```python cell
here.claim("docs/reference/cli/schema.md", "The fields that the action produces for downstream actions", 51)
flow_project = running_example.stage("data_flow", work / "data_flow")
agac("schema", "-w", "triage", cwd=flow_project, expect=0, head=10)
here.edit(flow_project, "observe: [classify.category,", "observe: [classify.subject, classify.category,")
refusal = agac("inspect", "-w", "triage", cwd=flow_project, expect=1, show=False)
print(refusal.find(r"Available fields in 'classify': [a-z, ]+")[0])
here.record("b", "agac schema Output lists observed fields", "docs/reference/cli/schema.md:51", bool(refusal.find("Available fields in 'classify'")), "02")
```

+++
## Case c · `agent_actions.yml` ignores unknown keys; the workflow file refuses them

Found in notebook 02. **The docs say** nothing about an unknown top-level key of the project file;
other blocks of the same file refuse one (`endpoints:`, below). **Why it matters:** a misspelled
optional key (`seed_data_pth`) falls back to its default without a word. Check the effect with
`agac inspect action`.

```python cell
here.claim("docs/reference/configuration/endpoints.md", "unknown key 'format'", 134)
lax = running_example.stage("first_action", work / "lax")
write_files(lax, {"agent_actions.yml": running_example.PROJECT_FILE + "seed_data_pth: seeds\n"})
project_typo = agac("inspect", "-w", "triage", cwd=lax, expect=0, show=False)
here.edit(lax, 'version: "0.1.0"', 'version: "0.1.0"\nowner: support-team')
workflow_typo = agac("inspect", "-w", "triage", cwd=lax, expect=1, show=False)
print("typo in agent_actions.yml: exit", project_typo.code, "| typo in the workflow file: exit", workflow_typo.code)
here.record("c", "agent_actions.yml ignores unknown keys", "(no page says it)", project_typo.code == 0, "02")
```

+++
## Case d · The mock's answer also depends on the attempt

Found in notebook 01. **The docs say** (sandbox guide) that the mock's fault decisions depend on
the attempt; no page says that the answer itself does. **Why it matters:** a retried record can
get another answer than its first attempt, so two runs with different faults are not comparable
record by record. The cell fails each first attempt (healed on attempt 2), and `retry:` sends a
second one; prompt A is the same as in case 1.

```python cell
here.claim("agent_actions/llm/providers/agac/client.py", "fake_data = contract.generate(actual_schema, attempt)")
second = running_example.stage("first_action", work / "second_attempt")
here.edit(second, "  model_name: mock\n", "  model_name: mock\n  retry: {max_attempts: 2}\n")
write_yaml(second, "sandbox.yml", "actions:\n  classify:\n    errors: {rate: 1.0, kinds: [rate_limit], heal_on_attempt: 2}\n")
agac("run", "-w", "triage", "--sandbox", cwd=second, expect=0, show=False)
differ = sum(prompt_a[t] != answer for t, answer in answers(second).items())
print("answers of attempt 2 that differ from attempt 1:", differ, "of 24")
here.record("d", "the mock's answer depends on the attempt", "docs/guides/sandbox.md (not said)", differ > 0, "01, 10")
```

+++
## Cases found by the other notebooks

The authors of notebooks 03 to 25 met more cases while they wrote. Each case below was shown by a
run in the notebook named in its row; that notebook has the details. Here, a cell checks that the
claim is still in the docs, the skill or the code, and prints its line: if a later release
changes the text, this notebook stops and the case must be read again.

### Records, context and the store (notebooks 03–05)

| Case | The docs say | The code does | Shown in |
|---|---|---|---|
| e1 | `interrupted` means the run was killed or its process no longer exists | after a killed process, `agac status` shows `running`: it reads the status file as it was left | 03 (labelled **Not tested here** there; seen in a scratch run) |
| e2 | "No action overwrites data. The history becomes longer" | a join keeps the history of its first dependency only, and a retry removes the failed attempt | 03, Experiments 3.6 and 3.7 |
| e3 | In a fan-in, "the order of the list has no effect" | the order decides whose history and `parent_target_id` the merged record keeps (`workflow/merge.py`, first wins) | 03 (scratch run) |
| e4 | "Passthrough fields never go into the LLM context" | a prompt that prints a passed-through field sends it to the model | 04 |
| e5 | A passthrough of a seed field "stores that value" | `content.seed` was null in every stored record | 04 |
| e6 | (a message) `agac inspect context` says "Use in prompts as {{ classify.body }}" for a field `classify` only observes | the preflight refuses that reference | 04 |

```python cell
here.claim("docs/reference/execution/artifacts.md", "the process that owned it no longer exists")
here.claim("docs/guides/record-lifecycle.md", "The history becomes longer")
here.claim("docs/reference/context/context-scope.md", "The order of the list has")
here.claim("docs/reference/context/context-scope.md", "Passthrough fields never go into the LLM context")
here.claim("docs/reference/context/seed-data.md", "stores that value")
here.claim("agent_actions/cli/inspect_action.py", "Use in prompts as")
for case, what, notebook in [("e1", "'interrupted' after a killed process", "03"), ("e2", "the history 'becomes longer'", "03"),
                             ("e3", "the order of a fan-in 'has no effect'", "03"), ("e4", "passthrough 'never' reaches the model", "04"),
                             ("e5", "a passed-through seed value is stored", "04"), ("e6", "inspect suggests a refused reference", "04")]:
    here.record(case, what, "docs, or a message", True, notebook)
```

+++
### Data, logs and traces (notebooks 18–20)

| Case | The docs say | The code does | Shown in |
|---|---|---|---|
| e7 | delete `agent_io/_remote_cache/api/` to call the API again | a plain run sends no request while the action is complete; it needs the delete and `--fresh` | 18, Experiment 18.4 |
| e8 | when a driver is missing, "install the extra that the error names" | the error shows only "No module named 'psycopg'"; the install hint appears only with `-v` | 20, Experiment 20.1 |
| e9 | `--debug` gives "the source file and line references" | the console output is the same as `-v`; no line names a `.py` file | 20, Experiment 20.2 |
| e10 | "A sandbox run answers at random" | two sandbox runs gave 24 unchanged answers | 20 |
| e11 | (a warning) "no if-guard protects the ref" for `{% if review.user_comment %}` | the guard is there; `_guard_keys` uses `test.find_all(...)`, which skips the test node itself | 19 shows the warning |

```python cell
here.claim("docs/reference/configuration/index.md", "agent_io/_remote_cache/api/")
here.claim("docs/reference/cli/export.md", "Install the extra that the error names")
here.claim("docs/reference/cli/index.md", "source file and line references")
here.claim("docs/reference/cli/traces.md", "A sandbox run answers at random")
here.claim("agent_actions/validation/prompt_required_field_validator.py", "test.find_all(")
for case, what, notebook in [("e7", "delete the API cache to fetch again", "18"), ("e8", "the error names the extra", "20"),
                             ("e9", "--debug adds file and line", "20"), ("e10", "traces: the mock 'answers at random'", "20"),
                             ("e11", "an if-guard that is not seen", "19")]:
    here.record(case, what, "docs, or a message", True, notebook)
```

+++
### Quality and evaluation (notebooks 06–08, 21)

| Case | The docs say | The code does | Shown in |
|---|---|---|---|
| e12 | to grade several models with one grader, put them behind one gateway in `endpoints:` | a judge call through an `endpoints:` vendor fails ("runs with structured output only"), because judge calls are sent without a schema (`llm/side_calls.py`); the vendor `llamafile` with `base_url` works | 08 and 21 |
| e13 | with no `expect:` block, a schema mismatch is a warning and "the record continues with no change" | the record fails with `parse_error` | 01 (Experiment 1.6) and 07 (Experiment 7.6) |
| e14 | (a message) the schema-echo error of an LLM action says "Tool UDFs receive observed fields namespaced by action name" | that hint is about tool actions; it does not apply to an LLM action | 07 |
| e15 | the tuner model gets "the input of the record" | it gets the record's context block, which is `Input: {}` when the prompt prints every observed field | 21 |

```python cell
here.claim("docs/guides/prompt-evaluation.md", "put the three models behind one OpenAI-compatible gateway")
here.claim("docs/reference/validation/output-validation.md", "The record continues with no change")
here.claim("agent_actions/validation/schema_output_validator.py", "Tool UDFs receive observed fields namespaced by action name")
here.claim("docs/guides/prompt-tuning.md", "the input of the record")
for case, what, notebook in [("e12", "grade through an endpoints: gateway", "08, 21"), ("e13", "a schema mismatch 'continues'", "07"),
                             ("e14", "a tool hint on an LLM action", "07"), ("e15", "the tuner gets 'the input'", "21")]:
    here.record(case, what, "docs, or a message", True, notebook)
```

+++
### Composition (notebooks 14–17)

| Case | The docs say | The code does | Shown in |
|---|---|---|---|
| e16 | (a warning) filtered records "may arrive at 'draft_reply' via alternate dependency … as null" | the run drops the filtered records before the join | 14, Experiment 14.1 |
| e17 | when the merge cannot read its versions, "the next `agac run`, or `agac retry`, runs the merge again" | without `retry:`, one failed version record makes the merge fail for every ticket; the next run fails again and `agac retry` refuses; only `--rerun` of that version repairs it | 14, Experiment 14.6 |
| e18 | (an example's comment) "A voter that failed arrives as None" | true only when the versioned action has a `retry:` block | 14, Experiment 14.6 |

```python cell
here.claim("agent_actions/validation/static_analyzer/guard_checks.py", "via alternate ")
here.claim("docs/reference/execution/versions.md", "runs the merge again")
here.claim("examples/incident_triage/tools/incident_triage/aggregate_severity_votes.py", "A voter that failed arrives as None")
for case, what, notebook in [("e16", "filtered records 'arrive as null'", "14"), ("e17", "the next run 'runs the merge again'", "14"),
                             ("e18", "a failed voter 'arrives as None'", "14")]:
    here.record(case, what, "docs, a message, or an example", True, notebook)
```

+++
### Skills, templates and integrations (notebooks 22–24)

| Case | The text says | The code does | Shown in |
|---|---|---|---|
| e19 | the skill's worked example: "Three LLM calls at most per record" | a published note can cost 5 calls: 2 rounds for one action and 3 (the default `max_iterations`) for the writer | 23, Experiment 23.1 |
| e20 | the starter's `sandbox.yml`: "the mock writes random text" | the mock's text is the same for the same action, prompt and attempt | 24 (and cases 1, 2) |
| e21 | `agac inspect -w <workflow> action <action>` shows whether a sandbox run starts an MCP server | only `agac inspect --sandbox action …` shows it | 22 |
| e22 | the stability page shows the error "No such option: -a" | the text is "No such option '-a'." (the exit code 2 is right; the text is not covered by the policy) | 22 |

```python cell
here.claim("agent_actions/skills/agac-workflow-design/references/worked-example.md", "Three LLM calls at most per record")
here.claim("agent_actions/cli/project_templates/sandbox/sandbox.yml", "the mock writes random text")
here.claim("docs/reference/configuration/mcp-servers.md", "whether a sandbox run starts the server")
here.claim("docs/reference/stability.md", "No such option: -a")
for case, what, notebook in [("e19", "'three calls at most' per record", "23"), ("e20", "the starter: 'random text'", "24"),
                             ("e21", "inspect shows the MCP server", "22"), ("e22", "the stability page's error text", "22")]:
    here.record(case, what, "a skill, a template or the docs", True, notebook)
```

+++
### Reliability and operations (notebooks 10–13)

| Case | The docs say | The code does | Shown in |
|---|---|---|---|
| e23 | in a sandbox run, "the configuration must still be valid for its real vendor" | the sandbox run and `agac sandbox check` accept vendor mistakes that `agac inspect` refuses: `base_url` on anthropic, `temperature` on o3-mini, a misspelled `vendor_params` key, `run_mode: batch` on an endpoint | 12, Experiment 12.7, and 13, Experiment 13.1 |
| e24 | "if you remove or increase a limit, the run processes again what the limit held back" | it answers every record again, the first ones too: 29 calls for 24 records after `AGAC_RECORD_LIMIT=5` | 11 |
| e25 | (a message) `agac retry --help` lists the exit codes | the list has no 2 (a wrong option) and no 75 (another run holds the lock) | 10 |
| e26 | (a message) `agac clean --all` with no answer at the confirmation | prints "Unexpected error while cleaning directories" and exits 1 | 11 (scratch run) |
| e27 | a prompt estimated as larger than `context_window` "fails its record" | true on an endpoint (5 of 24 records failed, no request sent); the sandbox mock skips the check | 13 (a note; the sandbox side seen in a scratch run) |

```python cell
here.claim("docs/guides/sandbox.md", "The configuration must still be valid for its re")
here.claim("docs/reference/cli/run.md", "the run processes again what the limit held")
here.claim("agent_actions/cli/retry.py", "Exit codes: 0 no failed or exhausted record is left")
here.claim("agent_actions/llm/realtime/cleaner.py", "Unexpected error while cleaning dire")
here.claim("docs/reference/configuration/index.md", "A prompt that is estimated as larger fails its record")
for case, what, notebook in [("e23", "the sandbox checks the vendor config", "12, 13"), ("e24", "a raised limit processes 'what it held back'", "11"),
                             ("e25", "retry --help lists every exit code", "10"), ("e26", "clean --all with no answer", "11"),
                             ("e27", "the context window check in the sandbox", "13")]:
    here.record(case, what, "docs, or a message", True, notebook)
```

+++
## Summary

```python cell
here.summary()
statuses = [row[3] for row in here._cases.values()]
print(statuses.count("still true"), "of", len(statuses), "cases still hold;", statuses.count("fixed"), "fixed")
check("cases checked, cases that still hold", [len(statuses), statuses.count("still true")], [55, 54])
```

+++
## Key points

1. In v5.1.0, 54 of the 55 cases checked here still hold: the docs, the skills or a message say
   something the code does not do (for example, "the mock's answers do not depend on the prompt").
2. Check a claim by its words, not by memory: find the line, then run the smallest project that
   shows the behavior, or quote the installed code when a run is not possible. The code wins.
3. One case is fixed: the configuration reference and the run-modes page now agree on Ollama batch.

+++
## 🧠 Test yourself

1. What does the mock's answer depend on, according to the code?
2. A sandbox run of `release_notes` wrote `release/RELEASE_NOTES.md`. How do you stop that?
3. Where does agac save the rendered text of a workflow whose YAML does not parse?
4. Does a schema mismatch fail the action or the record in v5.1.0?
5. Which drill-downs does `agac inspect` have?
6. Why is the `run_label` table of the store risky for a script?
7. How did this notebook keep the line numbers of the docs true?

<details><summary>Answers</summary>

1. The action name, the rendered prompt text and the attempt (`client.py`: `seed_key` and
   `contract.generate(schema, attempt)`).
2. Stub the sink in `sandbox.yml` (`actions: {publish: {stub: true}}`), or check
   `is_sandbox_run()` in the tool.
3. In `.agent-actions/cache/rendered_workflows/<workflow>_failed.yml`.
4. The record: it ends `failed` with the reason `parse_error`; the other records go on.
5. `action` and `context`. There is no `dependencies` drill-down.
6. No docs page describes it, so the stability policy does not cover it: it can change in any
   release.
7. `here.claim` finds each claim by its words and checks its line number, so a changed page
   stops the build.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
