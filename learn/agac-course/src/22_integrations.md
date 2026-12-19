# 22 · Integrations

**Time:** about 40 minutes. **You need:** notebook 02.

**Questions this notebook answers:**

1. How does an editor find a broken reference in a workflow before you run it?
2. How does an AI assistant learn agac, and how does it act on a project without spending money?
3. How does a workflow call a tool of another program through MCP?
4. What does agac promise about upgrades, and why write that promise down?

```python cell
%run ../course_helpers/setup.py
import json, re, sys
from course_helpers.extra import nb22 as here
work = fresh_workspace("22_integrations")
```

+++
**🔁 Review first** (notebooks 19 to 21):

1. What does a `kind: hitl` action add to a workflow?
2. What is a label on a run for?
3. `agac tune` picked a rewrite that scored 1.000 on its sample. Why can the verdict still be
   `not_better`?

<details><summary>Answers</summary>

1. A step where a person reviews each record. The records wait in the graph with their own
   state, and each decision is stored as data like any other answer.
2. It names a run (`agac run --label before`), so that `agac traces --diff before after` can
   compare two runs of the same records by name.
3. The verdict comes from the held-back records, which the tuner never saw. A rewrite can fit
   the sample and fail other records (overfitting), and then it scores lower there.
</details>

+++
## 1. The editor: `agac-lsp`

> **📌 Ask A7 · Editor: `agac-lsp`, the VS Code extension.** You can say what the agac language
> server gives an editor, drive it with a few messages, and say how the VS Code extension uses it.
>
> **Why this section:** a typo in a reference costs a round trip to the terminal. The editor can
> show it while you type.

We make a typo in the prompt reference of `classify`: `$triage.Clasify`. Without an editor, you
see it only when you run a command. This failure is the result we want:

```python cell
project = running_example.stage("first_action", work / "triage")
workflow = project / "agent_workflow/triage/agent_config/triage.yml"
workflow.write_text(workflow.read_text().replace("$triage.Classify", "$triage.Clasify"))
agac("inspect", "-w", "triage", cwd=project, expect=1, head=4)
```

+++
A **language server** is a program that an editor starts and asks questions about the open file:
"what is wrong here?", "where is this defined?". The questions and answers follow the Language
Server Protocol (LSP), so one server works in VS Code, Neovim and other editors. agac ships one:
`agac-lsp`, installed with the package. The messages are **JSON-RPC**: small JSON objects with a
`method`, `params` and an `id` that the reply repeats.

#### 🧪 Experiment 22.1 · Act as the editor
- **What we test:** what `agac-lsp` tells an editor about the ticket project.
- **What we do:** `here.LspClient` starts `agac-lsp --stdio`, sends `initialize` with the project
  as the workspace folder, and opens the workflow file with the typo.
- **What to look at:** the **diagnostic** (a problem the server reports, with its line), then
  what the server answers for the correct reference.

```python cell
editor = here.LspClient(project)
print("server:", editor.start()["result"]["serverInfo"])
problems = editor.open(workflow)
for problem in problems:
    print(f"line {problem['range']['start']['line'] + 1}: {problem['message']}")
check("diagnostics on the file with the typo", len(problems), 1)
editor.stop();
```

+++
The editor would underline line 17 in red. We fix the typo and ask three more questions at the
reference `$triage.Classify`: where it is defined, what it holds, and how to complete it.

```python cell
workflow.write_text(workflow.read_text().replace("$triage.Clasify", "$triage.Classify"))
editor = here.LspClient(project)
editor.start()
check("diagnostics after the fix", len(editor.open(workflow)), 0)
place = editor.at("textDocument/definition", workflow, "$triage.Classify", offset=3)
hover = editor.at("textDocument/hover", workflow, "$triage.Classify", offset=3)
done = editor.at("textDocument/completion", workflow, "$triage.Classify", offset=8)
table([["go to definition", f"{here.relative(place['uri'], project)}, line {place['range']['start']['line'] + 1}"],
       ["hover", hover["contents"]["value"].splitlines()[0]],
       ["completion after `$triage.`", ", ".join(item["label"] for item in done["items"])]],
      headers=["question", "the server's answer"], title="What agac-lsp answers about $triage.Classify",
      read="Each row is one LSP request at the same place in triage.yml.")
editor.stop();
```

+++
**What it means:** the server read the whole project when it started: the prompt store, the
schemas, the tools. It found the typo the moment the file opened, without a run, and it can
jump from a reference to its file. It builds that index in its answer to `initialize`, from
the workspace folders the editor sends (`agent_actions/tooling/lsp/server.py`, `initialize`).

**Consequence:** a broken reference shows up while you type. We tried a prompt reference; the
server resolves `schema:`, `impl:`, `dependencies:` and seed files the same way
(`docs/guides/editor-setup.md`, "Navigation Reference"). `agac inspect` stays the check that counts, because the editor checks references,
not everything that preflight checks.

**The VS Code extension** (`runagac.agent-actions` on the Marketplace, or built from
`vscode-extension/` in the repository) starts `agac-lsp` and adds a Workflow Navigator: a tree of
the actions with their status, a graph view, and a data preview from the store.
**Not tested here:** the extension needs VS Code; this course runs without an editor. The
extension needs `agac-lsp` on the `PATH` (`docs/guides/editor-setup.md`).

<details><summary>❓ Check: why is the editor's check a language server and not a VS Code plugin that parses YAML itself? (click)</summary>

The server reuses agac's own code to find prompts, schemas and tools, so the editor and `agac`
agree on what a reference means. And one server serves every editor that speaks LSP (VS Code,
Neovim, others); a VS Code plugin would serve only VS Code and would have to copy the rules.
</details>

+++
## 2. Skills: teach an assistant agac

> **📌 Ask A8 · Skills and the Claude Code plugin.** You can install the bundled skills, say what
> a skill holds and how an assistant uses it, describe the Claude Code plugin, and check the
> skills against the code.
>
> **Why this section:** an AI coding assistant that does not know agac writes YAML that agac
> refuses. Explaining agac again in each session is slow.

A **skill** is a folder of instructions that an AI coding assistant reads when a task needs it:
a `SKILL.md` with rules and gotchas, `references/` for details, and sometimes `scripts/`. agac
ships four. `agac skills install` copies them into the project:

```python cell
agac("skills", "list", cwd=project, expect=0, head=12)
agac("skills", "install", "--claude", cwd=project, expect=0, tail=3)
tree(project / ".claude", depth=3)
```

+++
How to read it: `--claude` writes `.claude/skills/` (Claude Code reads skills there); `--codex`
writes `.codex/skills/`. A second install skips a skill that exists, so it never overwrites your
own edits; `--force` replaces them after an upgrade:

```python cell
again = agac("skills", "install", "--claude", cwd=project, expect=0, show=False)
print(again.lines("Nothing installed")[0])
```

+++
The **Claude Code plugin** packs the same four skills with the MCP server of section 3, so one
command installs both. Its files are in the repository: `.claude-plugin/marketplace.json` names
the plugin, and `plugins/agac/` holds the skills (links to `agent_actions/skills/`) and this file:

```python cell
show_file(COURSE.parent.parent / "plugins/agac/.mcp.json", root=COURSE.parent.parent)
```

+++
The plugin starts `agac mcp` for the project Claude Code runs in, without `--allow-real-runs`,
so an assistant that uses it can make sandbox runs only. **Not tested here:** `claude plugin
install agac --marketplace Muizzkolapo/agent-actions` needs Claude Code and GitHub.

A skill is text. Nothing runs it, so nothing stops it from saying something the code does not do.

#### 🧪 Experiment 22.2 · Do the skills say what the code does?
- **What we test:** four claims of the skills (and of the skills' docs page) against v5.1.0.
- **What we do:** we quote each claim, then run or count what it describes.
- **What to look at:** the last column of the table.

> **🤔 Predict first:** which of the four claims still holds?

```python cell
skills = here.SKILLS
claims = [here.quote(skills / "agac-workflow-design/SKILL.md", "answers at random"),
          here.quote(COURSE.parent.parent / "docs.agent-actions/docs/guides/skills/index.md", "the other four"),
          here.quote(skills / "agac-agent-skills/SKILL.md", "Every dependency needs"),
          here.quote(skills / "ARCHITECTURE.md", "references/ (7)")]
for claim in claims:
    print(claim, end="\n\n")
```

+++
Claim 1, "the mock answers at random": two `--fresh` sandbox runs of the same workflow.

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, show=False)
first = store.answers(project, "classify", "category")
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=project, expect=0, show=False)
same_answers = sum(first[t] == answer for t, answer in store.answers(project, "classify", "category").items())
related = {skill: len(here.related_skills(skill)) for skill in sorted(p.name for p in skills.glob("agac-*"))}
print("same category in both runs:", same_answers, "of 24 | other skills each SKILL.md names:", related)
```

+++
Claim 3, "every dependency needs at least one field in observe": in the `data_flow` project
(notebook 04), `draft_reply` reads `summarize`. We move `summarize.summary` from `observe` to
`passthrough`, and remove it from the prompt.

```python cell
flow_project = running_example.stage("data_flow", work / "data_flow")
wf = flow_project / "agent_workflow/triage/agent_config/triage.yml"
wf.write_text(wf.read_text().replace("summarize.summary, source.tier]\n      passthrough: [source.id]",
                                     "source.tier]\n      passthrough: [source.id, summarize.summary]"))
prompts = flow_project / "prompt_store/triage.md"
prompts.write_text(prompts.read_text().replace("What the customer needs: {{ summarize.summary }}\n", ""))
passthrough_only = agac("inspect", "-w", "triage", cwd=flow_project, expect=0, tail=4)
```

+++
```python cell
references = here.files_in("agac-agent-skills", "references")
table([["1 · the mock answers at random", f"{same_answers} of 24 categories the same in two runs", "wrong"],
       ["2 · each skill names the other four", f"each names {max(related.values())} others", "wrong"],
       ["3 · a dependency needs a field in observe", f"passthrough only: exit {passthrough_only.code}", "too strict"],
       ["4 · agac-agent-skills has references/ (7)", f"{references} files", "out of date"]],
      headers=["claim", "what v5.1.0 does", "status"], title="Four claims of the skills, checked",
      read="None of the four holds as written. Only claim 3 errs on the safe side.")
check("same answers in two fresh runs", same_answers, 24)
check("reference files of agac-agent-skills", references, 8)
```

+++
**What it means:** the four claims are wrong or out of date in v5.1.0:

* The mock's answers are the same for the same action and prompt text; they change when the text
  changes (notebook 21, Experiment 21.1). "At random" would mean a new answer on each run.
* Four skills exist in total; each `SKILL.md` names the three others under "Related skills".
* Preflight accepts a dependency that is only in `passthrough`. Its own refusal says so: "Add
  'summarize.*' or 'summarize.<field>' to observe or passthrough". The rule is stricter than the
  code: following it is safe, but it is not the code's rule.
* `ARCHITECTURE.md` draws 7 reference files for `agac-agent-skills` (there are 8) and names two
  files of `agac-workflow-design` (`display-ids.md`, `consensus.md`) that are now
  `blind-verification-display-ids.md` and `blind-verification-consensus.md`.

**Consequence:** a skill is documentation that an assistant obeys without asking. When a skill and
the code disagree, the code wins, and the assistant follows the wrong one. Check a surprising rule
with `agac inspect` or a sandbox run.

⚠️ **Docs and code disagree.** The four claims above: `agac-workflow-design/SKILL.md:173` (also
`references/building-blocks.md:77` and `references/worked-example.md:237`),
`docs/guides/skills/index.md:33`, `agac-agent-skills/SKILL.md`, rule 1, and
`agent_actions/skills/ARCHITECTURE.md` (notebook 27, cases 2, 7, 21 and 22).

<details><summary>❓ Check: you install the skills, upgrade agac, and run <code>agac skills install --claude</code> again. Which skills do you get? (click)</summary>

The old ones. The second install skips each skill folder that exists ("Nothing installed"), so
it never overwrites a skill you edited. Run `agac skills install --claude --force` after an
upgrade to get the new skills.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** an assistant that does not know agac writes YAML that preflight refuses, and
>   I explain the framework again in every session.
> - **Why it happened:** the assistant knows general Python and YAML, not agac's rules (required
>   `intent` and `context_scope`, `dependencies`, the sandbox).
> - **How agac solves it:** four bundled skills (design, build, expectations, operations) that
>   `agac skills install` copies into `.claude/skills/` or `.codex/skills/`, or that the Claude
>   Code plugin installs with the MCP server. The editor gets `agac-lsp`.
> - **The limits I must admit:** a skill is text that nothing tests against the code; in v5.1.0
>   four of its claims are wrong or out of date. A copied skill does not update itself.

+++
## 3. `agac mcp`: let an assistant act, safely

> **📌 Ask A9 · `agac mcp`: the MCP server for AI assistants.** You can start the agac MCP server,
> list its tools, call one, and explain what stops an assistant from making a paid run.
>
> **Why this section:** an assistant with a shell can type `agac run -w triage` without
> `--sandbox` and spend money. A rule in a skill cannot stop it; code can.

**MCP** (the Model Context Protocol) is a standard way for an AI application to use the tools of
a program. The program is an **MCP server**: the assistant starts it, and they exchange JSON-RPC
messages on standard input and output: `initialize`, `tools/list`, then `tools/call` for each
**MCP tool** it uses. `agac mcp` is an MCP server for one project. Each of its tools runs one
`agac` command.

```python cell hidden
here.directions_diagram();
```

+++
How to read the diagram: the white boxes are programs that are not agac. The yellow box is the
gate: `agac mcp` decides which calls run. The purple box is your project. The green box is a
tool action. The left half is this section: agac is the server an assistant calls. The right half
is section 4: agac is the client that calls another server.

#### 🧪 Experiment 22.3 · Act as the assistant
- **What we test:** what an assistant sees and can do through `agac mcp`.
- **What we do:** `here.McpClient` starts `agac mcp --project ...`, does the handshake, lists the
  tools, and calls three of them: a read, a real run, a sandbox run.
- **What to look at:** the **tool hints** (flags such as `readOnlyHint` that tell the client
  what a tool can change) and the answer to the real run.

> **🤔 Predict first:** the assistant asks for a real run (`sandbox: false`). What happens?

```python cell
assistant = here.McpClient(AGAC, "mcp", "--project", str(project))
hello = assistant.start()["result"]
print("server:", hello["serverInfo"], "| instructions:", hello["instructions"].splitlines()[0][:90], "…")
tools = assistant.request("tools/list")["result"]["tools"]
table([[t["name"], t["annotations"].get("readOnlyHint"), t["annotations"].get("destructiveHint")] for t in tools],
      headers=["tool", "readOnlyHint", "destructiveHint"], title=f"The {len(tools)} tools of agac mcp",
      read="A client may approve a read-only tool without asking; a destructive one can replace stored output.")
check("tools", len(tools), 13)
```

+++
This failure is the result we want:

```python cell
refused, answer = assistant.call("run_workflow", workflow="triage", sandbox=False)
print("isError:", refused, "|", answer[:150], "…")
ran, answer = assistant.call("run_workflow", workflow="triage")
print("isError:", ran, "|", " | ".join(answer.splitlines()[:2]))
_, counts = assistant.call("dispositions", workflow="triage")
print(counts.splitlines()[0], "->", json.loads(counts.split("\n\n", 1)[1])["actions"][0]["counts"]["success"], "successes")
print("stderr:", assistant.stop())
check("the real run was refused", refused, True)
```

+++
How to read it: the real run came back with `isError: true` and a sentence for the assistant;
no command ran. The sandbox run ran `agac run --workflow=triage --sandbox --wait` and exited 0.
`dispositions` ran with `--json`, so the assistant gets data, not a screen. The server wrote one
line on stderr: what it serves and that it allows sandbox runs only.

The person who sets up the server can allow real runs. On `agac-provider` a real run still calls
the offline mock, so we can try it:

```python cell
allowed = here.McpClient(AGAC, "mcp", "--project", str(project), "--allow-real-runs")
allowed.start()
real_error, answer = allowed.call("run_workflow", workflow="triage", sandbox=False)
print("isError:", real_error, "|", " | ".join(answer.splitlines()[:2]))
print("stderr:", allowed.stop())
check("isError of the real run with --allow-real-runs", real_error, False)
```

+++
**What it means:** the server, not the assistant, decides whether a run may cost money. A
sandbox run is the default of every tool that takes `sandbox`, and a real run needs a flag that
only the person who starts the server can give. The `instructions` the server sends at
`initialize` tell the assistant how to work: inspect first, run in the sandbox, read with the
read tools.

**Consequence:** you can give an assistant a project and let it run, retry and read freely,
because no prompt can talk the server into a paid run. The server has no tool that writes a
file: it can advise a change to a workflow, not make it.

<details><summary>❓ Check: why is "never make a real run" a server flag and not a rule in a skill? (click)</summary>

A skill is text the model reads; a model can ignore it, misread it, or be talked out of it by a
prompt. The flag is code: without `--allow-real-runs`, `run_workflow` with `sandbox: false`
returns an error and runs nothing, whatever the assistant writes. The docs say it in the same
words: "the limit does not depend on the prompt" (`docs/reference/cli/mcp.md:24`).
</details>

+++
## 4. `kind: mcp`: a workflow calls an MCP server

> **📌 Ask E6 · `kind: mcp` actions and `mcp_servers:`.** You can declare an MCP server, call
> one of its tools for each record, test it in the sandbox, and read what happens when the call
> fails.
>
> **Why this section:** the support team promises a reply time per plan, and another team serves
> it as an MCP tool. Without `kind: mcp` you would write a Python tool that starts and talks to
> that server.

`here.write_plans_server` writes a tiny MCP server into the project, `servers/plans.py`, and
declares it under `mcp_servers:` in `agent_actions.yml`. It has one tool, `reply_time`:

```python cell
show_file(here.write_plans_server(project), root=project)
print((project / "agent_actions.yml").read_text().split("mcp_servers:")[1].replace(sys.executable, "<python>"))
```

+++
A `kind: mcp` action names the server and the tool, and maps each tool argument to a field of
the record (`source.tier`). agac starts the server once per run (`docs/reference/configuration/mcp-servers.md`),
calls the tool once per record, and checks the answer against the schema:

```python cell
workflow.write_text(workflow.read_text() + """
  - name: reply_time
    kind: mcp
    server: plans                 # an entry of mcp_servers: in agent_actions.yml
    tool: reply_time
    intent: "Look up the reply time that the customer's plan promises"
    schema: reply_time
    arguments:
      tier: source.tier           # a field reference; agac adds it to observe
    context_scope:
      passthrough: [source.id]
""")
write_yaml(project, "schema/triage/reply_time.yml",
           "name: reply_time\nfields:\n  - {id: reply_within_hours, type: integer, required: true}\n")
```

+++
#### 🧪 Experiment 22.4 · The MCP action, in the sandbox and for real
- **What we test:** what a sandbox run does with a `kind: mcp` action, and how to call the
  server in a sandbox run.
- **What we do:** `agac inspect --sandbox action`, a sandbox run, then a sandbox run with
  `stub: false` in `sandbox.yml`.
- **What to look at:** the `Model` line, and the reply time of a free, a pro and an
  enterprise ticket.

> **🤔 Predict first:** does a sandbox run start `servers/plans.py`?

```python cell
agac("inspect", "--sandbox", "action", "-w", "triage", "reply_time", cwd=project, expect=0, head=4)
agac("run", "-w", "triage", "--sandbox", cwd=project, expect=0, tail=4)
mocked = store.answers(project, "reply_time", "reply_within_hours")
write_yaml(project, "sandbox.yml", "actions:\n  reply_time:\n    stub: false    # call the MCP server for real\n")
agac("run", "-w", "triage", "--sandbox", "--rerun", "reply_time", cwd=project, expect=0, tail=3)
served = store.answers(project, "reply_time", "reply_within_hours")
```

+++
```python cell
tier = {t["id"]: t["tier"] for t in running_example.tickets()}
table([[t, tier[t], mocked[t], served[t]] for t in ["T-01", "T-02", "T-03"]],
      headers=["ticket", "plan", "sandbox (mock)", "sandbox, stub: false (server)"],
      title="reply_within_hours of three tickets", read="The mock's numbers fit the schema; only the server knows the promise.")
check("hours the server gave free, pro, enterprise", [served["T-02"], served["T-01"], served["T-03"]], [48, 24, 4])
print("the mock's values for each plan:", {p: sorted({mocked[t] for t in mocked if tier[t] == p}) for p in ["free", "pro", "enterprise"]})
```

+++
**What it means:** by default a sandbox run starts no MCP server: the mock builds the output from
the schema, as it does for an LLM action, and the same plan got the same fake number. With
`stub: false`, the sandbox run started `servers/plans.py`, and every record got the real promise.

What if the server has no such tool? This failure is the result we want:

```python cell
workflow.write_text(workflow.read_text().replace("    tool: reply_time", "    tool: reply_hours"))
broken = agac("run", "-w", "triage", "--sandbox", "--rerun", "reply_time", cwd=project, expect=1, tail=3)
print(broken.find(r"MCP server 'plans' has no tool 'reply_hours'\. Its tools: \w+")[0])
print("reply_time:", store.dispositions(project)["reply_time"]["failed"], "records failed")
workflow.write_text(workflow.read_text().replace("    tool: reply_hours", "    tool: reply_time"));
```

+++
**What it means:** each record failed with a message that names the tools the server has. Every
record of the action failed, so the action failed and the run ended with exit code 1
(`Failed actions: reply_time`). A tool error in a few records would fail only those records, and
`agac retry` could call the tool again for them (`docs/reference/configuration/mcp-servers.md`,
Errors).

**Consequence:** `kind: mcp` turns any MCP server into a tool action with no Python: a schema
checks its answers, and the sandbox can either fake the server or call it.

⚠️ **Docs and code disagree** (a small one). `docs/reference/configuration/mcp-servers.md` (last
line) says `agac inspect -w <workflow> action <action>` shows "whether a sandbox run starts the
server". Only `agac inspect --sandbox action ...` shows it; without `--sandbox` the `Model` line
names the server and the tool only.

<details><summary>❓ Check: which of these does a <code>kind: mcp</code> action accept? a) <code>prompt:</code> b) <code>run_mode: batch</code> c) <code>arguments: {tier: source.tier, depth: {value: 2}}</code> d) <code>granularity: file</code> (click)</summary>

Only **c**: an argument is a field reference or a constant (`{value: ...}`). The docs list the
others as refused: a `kind: mcp` action takes no `prompt` (it calls a tool, not a model), runs
online only, and calls its tool once per record. **Not tested here:** the refusals of a, b and d
come from `docs/reference/configuration/mcp-servers.md`, not from a run.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** assistants and other services speak MCP, and I wanted both directions: an
>   assistant that runs my workflows, and a workflow that calls a service's tool.
> - **Why it happened:** without a standard, each assistant and each service needs its own glue
>   code, and an assistant with a shell can make paid runs.
> - **How agac solves it:** `agac mcp` serves 13 tools, each one `agac` command, with sandbox runs
>   only unless the person starts it with `--allow-real-runs`. `kind: mcp` calls a tool of a
>   declared server once per record, with a schema check; the sandbox fakes the server unless
>   `stub: false`.
> - **The limits I must admit:** the server cannot write files, so the assistant can only advise
>   changes. `kind: mcp` speaks stdio only (no HTTP server), record by record, online only.

+++
## 5. The stability policy

> **📌 Ask A10 · The stability policy.** You can say what agac promises about an upgrade inside a
> major version, what it does not promise, and how a deprecation works.
>
> **Why this section:** an assistant, a CI job and a script all depend on agac's names and exit
> codes. They break silently if those change.

A **stability policy** is a written promise about what an upgrade may change. agac's is
`docs/reference/stability.md`. It uses semantic versioning (`MAJOR.MINOR.PATCH`): only a major
release (5.x to 6.0) may break a **covered interface**, a part that the policy protects: the
workflow and project YAML, CLI commands and flags, exit codes, the store, the documented output
fields, the `--json` output and event codes, the tool `data` shape, the names in
`agent_actions.__all__`, environment variables, the MCP tools, and the skills' commands and
scripts. Not covered: internal modules, text for people (messages, tables, help), undocumented
files and behavior, and the providers' own rules. A **deprecation** marks a form for removal: it
keeps working, with a warning, for at least two more minor releases, and only a major release
removes it.

#### 🧪 Experiment 22.5 · Three promises, checked on v5.1.0
- **What we test:** whether v5.1.0 keeps three promises of the policy.
- **What we do:** we read `agent_actions.__all__`, use the flag `-a` that 5.0.0 removed, and
  compare its message with the one on the policy page.
- **What to look at:** the exit code, and the words of the message.

```python cell
import agent_actions
print("agent_actions.__all__:", agent_actions.__all__)
removed = agac("traces", "-a", "triage", cwd=project, expect=2)
page = (COURSE.parent.parent / "docs.agent-actions/docs/reference/stability.md").read_text()
print("The policy page shows:", re.search(r"Error: No such option: -a", page).group(0))
check("exit code of a removed flag", removed.code, 2)
```

+++
How to read it: the five names that a tool script may import are all there (`__version__` is
the sixth entry). The removed flag gives exit code 2 (a usage error) and names its replacement,
as rule 5 of the deprecation rules says. The words differ from the page: `No such option '-a'.`
against `No such option: -a`.

**What it means:** the policy held where it promises something (the names, the exit code, a
message that names the replacement), and the words changed where it promises nothing. That is
the reason for its rule: "A script must read the exit code or the `--json` output, not the text."
The course follows it: `store.dispositions` reads `agac dispositions --json`, and every `agac(...)`
call checks `expect=` with the exit code.

**Consequence:** build automation (CI, an assistant, a script) on covered interfaces only. The
MCP tools are covered too, so the 13 tools of section 3 cannot lose an argument in a minor release.

<details><summary>❓ Check: which upgrade may break your workflow? a) 5.1.0 to 5.2.0 that renames a workflow key b) 5.1.0 to 6.0.0 that removes a deprecated flag c) 5.1.0 to 5.1.1 that changes a table's text (click)</summary>

**b** only. A major release may remove a deprecated form; the changelog lists it under Breaking
Change. **a** breaks the policy: a minor release may deprecate a key (it keeps working, with a
warning) but not rename it. **c** is allowed and breaks nothing that follows the policy: text for
people is not covered, so no script should read it.
</details>

+++
#### 🧭 Decision D22 · Why expose agac to assistants (MCP, skills) and publish a stability policy?

| Option | What we gain | What it costs |
|---|---|---|
| Nothing for assistants: they read the docs and type commands | No extra parts to maintain | Each session relearns agac; an assistant with a shell can make paid runs; YAML that preflight refuses |
| **Skills (knowledge) and an MCP server (safe actions), with a stability policy (agac)** | The assistant knows the rules (skills), acts through 13 tools that default to the sandbox (MCP), and its scripts and tool calls keep working within a major version (policy) | Skills are text that can drift from the code (4 wrong claims in 22.2); the server cannot write files; the policy limits how fast interfaces can change |
| An MCP server only, no skills | One part; the limit on real runs is in code | The assistant can run and read, but does not know how to design or fix a workflow |
| Skills only, no server | Rich knowledge; works with any shell | "Do not make real runs" is a request the model may ignore; no client without a shell (Claude Desktop) can act |

**Choice:** skills for knowledge, the MCP server for actions, and a written policy for both,
because knowledge without a safe way to act is advice, actions without knowledge are blind, and
neither is worth building on if the next minor release can break the names they use.

**In production:** give assistants `agac mcp` without `--allow-real-runs`, and install the skills
with `--force` after each upgrade. **The sign that would make us change it:** assistants that
keep making the same mistake a skill warns about (the text is not enough: add a preflight check),
or skills that drift from the code again (test the skills' claims in CI, as 22.2 does by hand).

+++
## Key points

1. `agac-lsp` is a language server: an editor sends it the open file and asks questions; it
   reports a broken reference (`Unresolved prompt reference`) and jumps to its file without a
   run. The VS Code extension uses it and adds a Workflow Navigator.
2. Four bundled skills teach an assistant agac; `agac skills install --claude` copies them, and
   the Claude Code plugin installs them with the MCP server. `agac mcp` gives 13 tools that run
   `agac` commands and refuses a real run unless started with `--allow-real-runs`.
3. A `kind: mcp` action calls one tool of a server declared under `mcp_servers:` once per
   record, with a schema check. A sandbox run fakes the server unless the scenario says
   `stub: false`.
4. The stability policy promises that a minor release breaks no covered interface (YAML, flags,
   exit codes, `--json`, MCP tools, ...); text for people is not covered. Writing it down lets
   assistants, CI and scripts depend on agac.

+++
## 🧠 Test yourself

1. Which file does the language server report a problem in when `prompt: $triage.Clasify` has a
   typo, and which command finds the same typo without an editor?
2. What do the folders `.claude/skills/` and `.codex/skills/` hold, and what does `--force` change?
3. Name one claim of the bundled skills that v5.1.0 does not follow.
4. An assistant calls `run_workflow` with `sandbox: false` on a server started without flags.
   What does it get back?
5. What do `readOnlyHint` and `destructiveHint` tell an MCP client?
6. A sandbox run of a workflow with a `kind: mcp` action: does the MCP server start?
7. Why does the stability policy not cover the words of an error message?

<details><summary>Answers</summary>

1. In the workflow file, at the line of the reference (`Unresolved prompt reference`).
   `agac inspect -w triage` finds it too, with exit code 1.
2. The four bundled skills, copied by `agac skills install --claude` or `--codex`. Without
   `--force` an existing skill is skipped; with it, the skills are replaced.
3. "The mock answers at random", "each skill names the other four", "every dependency needs a
   field in observe" (passthrough also works), or the file counts in `ARCHITECTURE.md`.
4. A result with `isError: true` and a sentence that a real run needs `--allow-real-runs`; no
   command runs.
5. Whether a tool only reads (a client may approve it without asking) and whether it can replace
   stored output.
6. No: the mock builds the output from the schema. With `stub: false` for the action in the
   scenario, the sandbox run starts the server and calls the tool.
7. Messages are text for people and may improve in any release. Scripts read exit codes and
   `--json` output, which are covered.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
