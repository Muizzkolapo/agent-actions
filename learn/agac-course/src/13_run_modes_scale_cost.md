# 13 · Run modes, scale and cost

**Time:** about 45 minutes. **You need:** notebook 12.

**Questions this notebook answers:**

1. How do you choose a vendor and a model, use your own server, or try another model for one run?
2. How do you see what a run cost, and what can prompt caching save?
3. What does batch mode change, and in which order does agac recover a batch?
4. Which settings limit the time, the size and the parallel load of a run?

**🔁 Review first:**

1. `agac retry` after a record was exhausted: which attempt number does the mock see?
2. You change a model in `defaults:` and run. What is answered again?
3. A run ends with 3 failed checks and exit code 0. Which file and command catch it?

<details><summary>Answers</summary>

1. The next one after its last attempt (attempt 4 after three failed attempts): a retry continues the
   count (notebook 10).
2. Nothing. A model change is an edit: the run reports it, and `--rerun` answers the records again
   (notebook 11).
3. `sandbox_expected.yml` with `failed_checks` or `success` counts, compared by `agac sandbox check`
   (notebook 12).
</details>

```python cell
%run ../course_helpers/setup.py
from collections import Counter
from pathlib import Path
from course_helpers.extra import nb13 as here
work = fresh_workspace("13_run_modes_scale_cost")
```

+++
## 1. Choose the model

> **📌 Ask C7 · Vendors and model fields, `agac-provider`.** You can set `model_vendor`,
> `model_name`, `api_key` and the generation settings (`temperature`, `max_tokens`, `vendor_params`),
> say which mistakes `agac inspect` refuses before any call, and what the vendor `agac-provider` is.
>
> **Why this section:** the ticket project runs on the mock. Before the first paid run, the team
> must name a real vendor, and a wrong setting must stop the run, not the bill.

A **vendor** is the provider that answers an action: `openai`, `anthropic`, `gemini`, `groq`,
`cohere`, `ollama_local`, `ollama_cloud`, `llamafile`, or `agac-provider`, the built-in mock.
`model_name` is that vendor's model. `api_key` names the environment variable that holds the key,
never the key itself. A sandbox run sends every LLM action to the mock, whatever the vendor.

#### 🧪 Experiment 13.1 · What preflight refuses
- **What we test:** five model settings, each in `defaults:`.
- **What we do:** `agac inspect -w triage` (the real vendor's checks, no call), then
  `agac run --sandbox` on the same file.
- **What to look at:** the two exit codes, and the reason.

```python cell
vendor_rows = here.vendor_cases(work / "vendors")
table([[name, code, reason, sandbox] for name, code, reason, sandbox in vendor_rows],
      headers=["settings", "agac inspect", "reason", "agac run --sandbox"], title="Five model settings",
      read="agac inspect checks the settings against the real vendor; the sandbox run sends the action to the mock.")
check("settings agac inspect refused", sum(row[1] == 1 for row in vendor_rows), 4)
```

+++
`here.vendor_cases` wrote each block in `defaults:`, for example:

```yaml
  model_vendor: openai
  api_key: OPENAI_API_KEY          # the name of the variable, not the key
  model_name: o3-mini
  temperature: 0.2
```

**What it means:** preflight knows each vendor: a missing `api_key`, a `base_url` that Anthropic
does not use, a temperature that a reasoning model refuses, and a `vendor_params` key that the
OpenAI client does not take. Each one stops `agac inspect` with exit code 1 before any call. The
sandbox run refused only the missing key. It accepted the other three, because the mock answers
instead of the vendor (notebook 12, Experiment 12.7).

**Consequence:** check a workflow with `agac inspect` (no `--sandbox`) before the first real run and
in CI. A key that is not set gives only a warning in `inspect`, so CI needs no secrets.

+++
> **📌 Ask C8 · `endpoints:` for your own OpenAI-compatible server.** You can declare a server that
> speaks the OpenAI chat API in `agent_actions.yml`, select it with `model_vendor: <name>`, and say
> what such an action cannot do.
>
> **Why this section:** the team may run its own model server (vLLM, llama.cpp, Ollama). agac must
> reach it without new code.

An **endpoint** is a server declared under `endpoints:` in the project file: a name, a `url` and an
`auth`. Notebook 01 used one; here we read it as a feature. `StubModel` is a server on this
machine that answers like a model and reports token counts (a quarter of the characters).

```python cell
triage = running_example.stage("first_action", work / "triage")
server = StubModel().start()
here.use_endpoint(triage, server, model="small-model")
agac("run", "-w", "triage", cwd=triage, expect=0, tail=2)
check("requests the server got", server.count("small-model"), 24)
```

+++
The run used the endpoint like a built-in vendor: prompts, schema, retries, usage and traces work
the same. An endpoint action must use JSON mode with a schema, takes no `api_key` or `base_url`
(the endpoint holds them), and runs online only. That last rule is checked by `agac inspect`, but a
sandbox run accepts it, as in Experiment 13.1:

```python cell
batch_endpoint = running_example.stage("first_action", work / "batch_endpoint")
batch_endpoint.joinpath("agent_actions.yml").write_text((triage / "agent_actions.yml").read_text())
here.edit_workflow(batch_endpoint, here.MOCK_LINES, "  model_vendor: local\n  model_name: small-model\n  run_mode: batch\n")
refused = agac("inspect", "-w", "triage", cwd=batch_endpoint, expect=1, show=False)
print(refused.find(r"vendor 'local' does not support run_mode: batch\.")[0])
agac("run", "-w", "triage", "--sandbox", cwd=batch_endpoint, expect=4, tail=1)
```

+++
> **📌 Ask C9 · `--model ACTION=MODEL` for one run.** You can answer one action with another model
> for one run, without editing the workflow file, and say what the store and the next run record.
>
> **Why this section:** before a switch to a bigger model, the team wants its answers on the same
> 24 tickets, and a way back that cannot be forgotten.

#### 🧪 Experiment 13.2 · Another model for one run
- **What we test:** `--rerun classify --model classify=big-model`, then a plain run.
- **What we do:** the two runs on the endpoint project.
- **What to look at:** the models the server received, the run label, the line of the plain run.

```python cell
agac("run", "-w", "triage", "--rerun", "classify", "--model", "classify=big-model", cwd=triage, expect=0, tail=2)
print("requests per model:", dict(Counter(model for model, _ in server.calls)))
after = agac("run", "-w", "triage", cwd=triage, expect=0, show=False)
print(after.find(r"classify was edited since it completed \(model\)[^.]*\.")[0])
agac("traces", "-w", "triage", "--runs", cwd=triage, expect=0, tail=3)
```

+++
**What it means:** the server got 24 requests for `small-model` and then 24 for `big-model`. The
workflow file did not change. The next plain run used `small-model` again, answered nothing, and
reported a model edit, because the store holds answers of `big-model`. The run history labels the
override run `model classify=big-model`, so `agac traces --diff` can compare the two runs
(notebook 20). Only `model_name` changes: the vendor, key and endpoint stay those of the action.

This failure is the result we want: a name that is not an LLM action stops the run before it starts.

```python cell
wrong = agac("run", "-w", "triage", "--model", "sumarize=big-model", cwd=triage, expect=1, show=False)
print(wrong.find(r"--model: 'sumarize' names no LLM action of triage\. LLM actions: \w+")[0])
server.stop()                     # the local model server is not needed any more
```

+++
## 2. What a run costs

> **📌 Ask J6 · `agac usage` and `prices:`.** You can read the calls and tokens of each action and
> model with `agac usage`, add a `prices:` table to get an estimated cost, and say why a sandbox run
> shows 0 tokens.
>
> **Why this section:** the team must know what the big model would cost per run before it switches.

```python cell
agac("usage", "-w", "triage", cwd=triage, expect=0)
```

+++
How to read it: one row per action, **kind** of call (`main`, `repair`, a judge), pricing (`online`
or `batch`) and model. `Calls` counts the calls that returned an answer. `Input` and `Output` are
the token counts the server reported. The last lines say that no cost is shown, and name the
models that need a price. A **price table** is the `prices:` block of `agent_actions.yml`: the price
of one million tokens for each model.

```python cell
with open(triage / "agent_actions.yml", "a") as config:
    config.write("prices:                    # per 1,000,000 tokens (invented prices)\n"
                 "  small-model: {input: 0.20, output: 0.80}\n  big-model: {input: 3.00, output: 15.00}\n")
cost = store.usage(triage, sandbox=False)
table([[row["model"], row["calls"], row["input_tokens"], row["output_tokens"], round(row["estimated_cost"], 6)]
       for row in cost["actions"]["classify"]["by_kind"]],
      headers=["model", "calls", "input tokens", "output tokens", "estimated cost"], title="agac usage --json, classify",
      read="The same 24 tickets, the same tokens; only the price per token differs (invented prices).")
check("same tokens for both models", len({row["input_tokens"] for row in cost["actions"]["classify"]["by_kind"]}), 1)
by_model = {row["model"]: row["estimated_cost"] for row in cost["actions"]["classify"]["by_kind"]}
print("big-model costs", round(by_model["big-model"] / by_model["small-model"]), "times as much as small-model")
```

+++
**What it means:** both models read the same prompts (the same input tokens), so the cost differs
only by the prices: `agac usage` multiplied the tokens by the table. The cost is an estimate, not
the provider's bill, and `batch_discount` lowers batch calls (section 3).

A sandbox run counts an online call under the model `agac-mock`, with 0 tokens: the mock reports
none. A sandbox batch shows the token counts of the mock batch provider (section 3). So a cost
estimate needs real or stand-in token counts, as here:

```python cell
sandboxed = running_example.stage("first_action", work / "sandboxed")
agac("run", "-w", "triage", "--sandbox", cwd=sandboxed, expect=0, show=False)
row = store.usage(sandboxed)["actions"]["classify"]["by_kind"][0]
print({key: row[key] for key in ["model", "calls", "input_tokens", "output_tokens"]})
check("tokens of 24 online mock calls", row["input_tokens"] + row["output_tokens"], 0)
```


**Not tested here:** the course lead found that a run killed with SIGKILL can leave its calls out of
`agac usage`; check the usage after a kill before you rely on it.

+++
> **📌 Ask C6 · Prompt caching (`enable_prompt_caching`, `{% cache_point %}`).** You can turn on
> prompt caching for an Anthropic action, place a cache point after the text that records share,
> and read what preflight warns about, offline.
>
> **Why this section:** a long shared part of a prompt (a policy, a page) is paid for again on
> every record. A provider can read it from a cache at a lower price.

**Prompt caching** lets the provider keep the start of a prompt and charge less when the next
request starts with the same text. agac places **cache marks** for an Anthropic action with
`enable_prompt_caching: true`: at the end of a prompt that every record shares, and at each
`{% cache_point %}` tag in the template (at most 3). The tag renders to no text.

#### 🧪 Experiment 13.3 · What preflight says about caching
- **What we test:** five combinations of vendor, `enable_prompt_caching` and tags.
- **What we do:** each one in the ticket project, then `agac inspect` (no call).
- **What to look at:** the exit code and the message about caching.

```python cell
cache_rows = here.cache_cases(work / "cache")
table(cache_rows, headers=["case", "tags", "agac inspect", "what it says about caching"],
      title="Cache points, offline", read="Only a 4th tag stops the workflow; the other cases warn, and the request is sent without cache marks.")
check("cases that stop the workflow", [row[0] for row in cache_rows if row[2] == 1], ["anthropic, caching on + 4 tags"])
```

+++
**What it means:** a tag without caching on, or on another vendor, is removed and only warned
about. Caching on with a prompt that prints record fields (`source.body`) gets no mark at the
end, because the prompt differs per record. A tag after the shared text is the right use: no
warning. A 4th tag is an error, because Anthropic accepts 4 marks and agac keeps one.

**Not tested here:** a real cache read. It needs Anthropic; `agac usage` would show it in the
`Cache read` and `Cache write` columns. A tag is not an edit: adding one answers nothing again.

<details><summary>❓ Check: the prompt starts with <code>{{ source.body }}</code>, then a 3-page policy, then <code>{% cache_point %}</code>. Does caching save money? (click)</summary>

No. The text before the tag holds the ticket body, which differs per record, so no request starts
with the same text as another: each one writes a cache entry (which costs more than input) and
none reads it. Put the shared policy first, then the tag, then the record fields.
</details>

+++
## 3. Batch mode and its recovery

> **📌 Ask G3 · `run_mode: batch`, `--wait`, exit 4.** You can send an action as a provider batch,
> say why the run then exits 4, and finish it with a second run or with `--wait`.
>
> **Why this section:** providers answer a batch more cheaply, but hours later. The run must stop
> and continue without losing work.

**Online mode** sends each record and waits for its answer. **Batch mode** (`run_mode: batch`)
sends all records of a file as one **batch job** to the provider, which answers later; the run
pauses with exit code 4. The sandbox has a mock batch provider.

#### 🧪 Experiment 13.4 · A batch, step by step
- **What we test:** what each `agac run` does with a batch action.
- **What we do:** `run_mode: batch` on `classify`; run, read the status, run again.
- **What to look at:** the exit codes and the status of `classify`.

```python cell
batch = running_example.stage("first_action", work / "batch")
here.edit_workflow(batch, "  model_name: mock\n", "  model_name: mock\n  run_mode: batch\n")
agac("run", "-w", "triage", "--sandbox", cwd=batch, expect=4, tail=4)
print("status:", store.status(batch)["actions"][0]["status"])
agac("run", "-w", "triage", "--sandbox", cwd=batch, expect=0, tail=2)
agac("usage", "-w", "triage", "--sandbox", cwd=batch, expect=0, head=6)
```

+++
**What it means:** the first run sent 24 requests as one batch and exited 4 with the status
`batch_submitted`. The second run checked the batch, collected it and finished (exit 0). The batch
row of `agac usage` has token counts, from the mock batch provider. `agac run --wait` does the same
in one command: it checks again after `--poll` seconds (60 for a real run; no wait in the sandbox).
A script with `set -e` must accept 4, or use `--wait`.

+++
> **📌 Ask G4 · Batch recovery: missing records, then repairs, then judge batches.** You can say in
> which order agac recovers a batch (the records the provider did not return, the judge verdicts,
> the answers that break rules) and why each phase is its own batch.
>
> **Why this section:** a batch of 1,000 can come back with 985 answers, and 40 of them may break a
> rule. Each problem needs its own request.

#### 🧪 Experiment 13.5 · The passes of one batch
- **What we test:** the order of the recovery passes.
- **What we do:** `classify` in batch mode with `retry:`, a rule with repair and a judge rule; a
  scenario that drops a quarter of the results and breaks the rule on a quarter of the answers.
  `here.batch_passes` runs `agac run` until the exit code is not 4.
- **What to look at:** what each pass collected and what it sent next.

```python cell
here.edit_workflow(batch, "  run_mode: batch\n", "  run_mode: batch\n  retry: {max_attempts: 2}\n")
here.edit_workflow(batch, "      observe: [source.subject, source.body]\n", """      observe: [source.subject, source.body]
    expect:
      repair: auto
      expectations:
        - {id: known, type: accepted_values, field: category, params: {values: [billing, technical, account, spam]}}
        - {id: fits, type: llm_judge, field: category, severity: warn, params: {rule: "The category fits the ticket."}}
""")
write_yaml(batch, "sandbox.yml", "seed: 7\nactions:\n  classify:\n    break_rules: {rules: [accepted_values], rate: 0.25, heal_on_attempt: 2}\nbatch: {drop_rate: 0.25}\n")
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=batch, expect=4, show=False)
```

+++
> **🤔 Predict first:** after the first batch, some records are missing and some broke the rule.
> Which does agac send first?

```python cell
passes = [[1, "-", "the first batch (24 records)", 4]] + [[n + 1, *rest] for n, *rest in here.batch_passes(batch)]
table(passes, headers=["pass", "collected", "sent next", "exit code"], title="One batch action, recovered in phases",
      read="Read down: the missing records first, then the judge, then the repair round with feedback.")
check("passes until done", len(passes), 5)
```

+++
**What it means:** pass 2 collected 22 of 24 answers and sent only the 2 missing records again, as
the same request (**phase 1**, which needs `retry:`). Pass 3 collected them and sent one judge batch
for the 24 values. Pass 4 read the verdicts, found the answers that broke `known`, and sent them in
a repair round, each with its failure list (**phase 2**, which needs `expect:` with a repair). Pass
5 collected the repairs: done, exit code 0. Each pass is a full provider batch, so each one waits.

**Consequence:** a repair is never sent for a record that the provider dropped, and a missing record
is sent unchanged. Expect several passes: use `--wait`, and choose `max_attempts` and
`max_iterations` knowing that each one can add a pass (hours with a real provider).

+++
> **📌 Ask G5 · `agac batch status/retrieve`.** You can check a batch job by its id and download its
> raw results, and say why these commands have no `--sandbox`.
>
> **Why this section:** a batch can take hours; the team wants to look at it without running the
> workflow.

The two commands read the real store and the real vendor, so they have no `--sandbox` option. A real
run on `agac-provider` uses the same mock batch provider offline, so we can try them:

```python cell
real = running_example.stage("first_action", work / "real_batch")
here.edit_workflow(real, "  model_name: mock\n", "  model_name: mock\n  run_mode: batch\n", show=False)
sent = agac("run", "-w", "triage", cwd=real, expect=4, show=False)
batch_id = sent.find(r"Batch (mock_batch_\w+) submitted")[0]
agac("batch", "status", "-w", "triage", "--batch-id", batch_id, cwd=real, expect=0, tail=2)
got = agac("batch", "retrieve", "-w", "triage", "--batch-id", batch_id, cwd=real, expect=0, show=False)
results = Path(got.out.strip().splitlines()[-1])
print("$ agac batch retrieve ... wrote", results.relative_to(real), "with", len(results.read_text().splitlines()), "lines")
print("status after retrieve:", store.status(real, sandbox=False)["actions"][0]["status"])
agac("batch", "status", "-w", "triage", "--batch-id", batch_id, "--sandbox", cwd=real, expect=2, tail=1)
```

+++
**What it means:** `batch status` needs the id from the `Batch … submitted` line. `batch retrieve`
wrote the provider's raw answers (24 lines of JSON) under `agent_io/target/classify/`, and changed
nothing in the store: `classify` still waits. Only `agac run` collects a batch into the store.

**Not tested here:** the two commands on a paid provider; they work the same way with its batch id.

#### 🧭 Decision D14 · Why batch and online modes, and recovery in phases?

| Option | What we gain | What it costs |
|---|---|---|
| Online only | Answers at once; every vendor and endpoint | Full price; a long run holds a process and meets rate limits |
| Batch only | A provider discount (`batch_discount`) and no rate limits | Hours per pass; not every vendor (an endpoint refuses it) |
| **Both, chosen per action with `run_mode` (agac)** | Bulk actions in batch, small or urgent ones online, in one workflow and one store; exit 4 and `--wait` make the wait explicit | Two behaviors to learn; scripts must accept 4; `--model` must be repeated on the run that collects |
| One mixed recovery batch | Fewer passes | A repair prompt for a record that never came back means nothing; a dropped record and a bad answer cannot be told apart |
| **Phases: missing records (same request), judge verdicts, then repairs with feedback (agac)** | Each pass sends only what it can fix (2, then 24 judge calls, then 7 here) | More passes: 5 for one action here, each a provider wait |

**Choice:** both modes per action, and recovery in phases, because a batch is cheap only when the
recovery does not resend what was fine, and because a dropped record and a broken answer need
different requests (the same split as `retry:` and `expect:` in notebook 10).

**In production:** the bulk extraction runs in batch overnight with `--wait --wait-timeout`; a small
final action runs online. **The sign that would make us change it:** the passes miss a deadline
(each one is a provider wait). Then run that action online, or lower `max_attempts` and
`max_iterations`.

+++
> **🎤 Say it in the interview**
> - **The problem:** 10,000 tickets cost half as much in a provider batch, but the batch answers
>   hours later, drops some records and returns some bad answers.
> - **Why it happened:** a batch is asynchronous: the run cannot wait in memory, and the fixes for a
>   missing answer and a bad answer differ.
> - **How agac solves it:** `run_mode: batch` per action; the run exits 4 and the next run (or
>   `--wait`) collects. Recovery runs in phases: missing records are sent again unchanged, then judge
>   batches, then repair batches with feedback, each as its own batch.
> - **The limits I must admit:** every phase is another provider wait (5 passes here); an endpoint
>   cannot batch; the sandbox accepts batch on an endpoint although a real run refuses it.

+++
## 4. Time, size and parallel load

> **📌 Ask G2 · `on_empty`, `request_timeout`, `context_window`, concurrency knobs.** You can limit
> the time of one request, refuse a prompt that is too long before it is sent, say what an empty
> answer does to a record, and choose how many actions and records run at the same time.
>
> **Why this section:** at scale, one hung request, one huge ticket or a burst of parallel calls
> can stall or break a run.

#### 🧪 Experiment 13.6 · A hung request, and a prompt too long
- **What we test:** `request_timeout` and `context_window` on the endpoint.
- **What we do:** the server takes 3 seconds for the first T-01 request, with `request_timeout: 1`;
  then `context_window: 78` on a fresh copy.
- **What to look at:** the requests the server got, the time, and the failed records.

```python cell
hung = running_example.stage("first_action", work / "hung")
slow = here.SlowOnce("Charged twice this month", seconds=3)
with StubModel(slow) as slow_server:
    here.use_endpoint(hung, slow_server)
    here.edit_workflow(hung, "  model_name: small-model\n", "  model_name: small-model\n  request_timeout: 1\n")
    result, seconds = here.timed(lambda: agac("run", "-w", "triage", cwd=hung, expect=0, tail=1))
print("requests:", slow.requests, " seconds (rounded):", seconds)
check("requests for 24 records", slow.requests, 25)
```

+++
**What it means:** the first request for T-01 had no answer after 1 second, so it failed as a
timeout; the client sent it again (the OpenAI client's own resend, notebook 10), and the record
succeeded: 25 requests for 24 records. Without
`request_timeout`, each SDK keeps its own timeout (an endpoint: `timeout_seconds`, 120 by default).
A changed timeout is not an edit.

```python cell
wide = running_example.stage("first_action", work / "window")
window_server = StubModel().start()
here.use_endpoint(wide, window_server)
here.edit_workflow(wide, "  model_name: small-model\n", "  model_name: small-model\n  context_window: 78   # tokens\n")
too_long = agac("run", "-w", "triage", cwd=wide, expect=3, show=False)
print(too_long.find(r"Estimated prompt size \(\d+ tokens\) exceeds model context window \(78 tokens\)")[0])
failed = store.dispositions(wide, sandbox=False)["classify"]["failed"]
print("failed records:", failed, " requests sent:", window_server.count(), "of 24")
check("no request for a prompt that is too long", window_server.count() + failed, 24)
window_server.stop()
```

+++
**What it means:** agac estimated each prompt at characters ÷ 4 tokens. The prompts above 78 failed
their records, and agac sent them nowhere: requests plus failures make 24. In a real project the
window is large (agac knows many models, else 128,000), and `context_window` corrects it for your
model; `chunk_config.field` splits a field that is too long (notebook 03).

⚠️ **Docs and code disagree** (a gap). `docs/reference/configuration/index.md` ("Context window")
says that agac estimates every prompt before it sends it. The check is in each real vendor's client
(`llm/providers/*/client.py`); the sandbox mock does not run it, so a sandbox run of the same
workflow answers all 24 records (checked while writing this notebook).

+++
### An empty answer: `on_empty`

`on_empty` decides what an **empty answer** does: an answer with no record in it. For an LLM action
in JSON mode, an empty object fails the schema check first, so `on_empty` matters most for a tool
that returns an empty list, and for an empty text answer of some vendors. `find_account` returns
nothing for a free-tier customer (9 of the 24 tickets):

#### 🧪 Experiment 13.7 · warn, error, skip
- **What we test:** the three values of `on_empty` on the same tool.
- **What we do:** three sandbox runs, one per value.
- **What to look at:** the exit code and the dispositions of `find_account`.

```python cell
print(here.add_find_account(running_example.stage("first_action", work / "show"), "warn"))
empty_rows = []
for value in ["warn", "error", "skip"]:
    project = running_example.stage("first_action", work / f"empty_{value}")
    here.add_find_account(project, value)
    result = agac("run", "-w", "triage", "--sandbox", cwd=project, show=False)
    counts = {k: v for k, v in store.dispositions(project)["find_account"].items() if v and k not in ("total", "records")}
    empty_rows.append([value, result.code, counts])
table(empty_rows, headers=["on_empty", "exit code", "find_account"], title="9 empty answers of 24",
      read="warn fails the record and goes on; error fails the action; skip passes the record through.")
```

+++
**What it means:** `warn` (the default) failed the 9 records and the run went on (exit 3). `error`
failed the whole action at the first empty answer (exit 1). `skip` kept the 9 records as
`passthrough`: they go on without an answer (exit 0). Choose `skip` when "nothing found" is a
normal answer, `warn` when it is a record problem, `error` when it means the action is broken.

+++
### How many calls at the same time

#### 🧪 Experiment 13.8 · Records in flight
- **What we test:** `record_concurrency`: the records of one online action sent at the same time.
- **What we do:** a scenario that waits 150 ms per answer; one run with 1 record at a time, one
  with 8.
- **What to look at:** the time of the action.

```python cell
timing = []
for value in [1, 8]:
    fast = running_example.stage("first_action", work / f"concurrency_{value}")
    write_yaml(fast, "sandbox.yml", "actions:\n  classify:\n    latency_ms: 150\n")
    here.edit_workflow(fast, "  model_name: mock\n", f"  model_name: mock\n  record_concurrency: {value}\n", show=False)
    result = agac("run", "-w", "triage", "--sandbox", cwd=fast, expect=0, show=False)
    timing.append([value, float(result.find(r"classify 24 records in ([\d.]+)s")[0]), store.answers(fast, "classify", "category")])
table([row[:2] for row in timing], headers=["record_concurrency", "seconds for 24 records"], title="classify, 150 ms per answer",
      read="Eight records in flight finish the action several times faster.")
check("8 in flight is at least twice as fast", timing[1][1] * 2 < timing[0][1], True)
check("the same 24 categories", timing[0][2] == timing[1][2], True)
```

+++
```python cell
table([["--concurrency-limit N", "agac run", "actions that run at the same time (default 5, 1-50)"],
       ["-e auto / parallel / sequential", "agac run", "whether actions of one level run in parallel"],
       ["record_concurrency", "action, defaults:", "records of one online LLM action in flight (default 1, 1-32)"],
       ["batch_preparation_concurrency", "workflow top level", "batch actions of one step that prepare at once (1-50)"],
       ["batch_max_workers", "action, defaults:", "records an Ollama batch action sends at once (1-32)"]],
      headers=["knob", "where", "what it limits"], title="The concurrency knobs",
      read="Requests in flight can reach concurrency-limit × record_concurrency; keep it under the provider's rate limit.")
```

+++
**What it means:** with 8 records in flight, the 150 ms waits overlap, and the 24 categories are the
same. None of these knobs changes an answer, so a change re-runs nothing (the docs say it for each
knob). More in flight means more rate limits: one record that gets
a 429 retries alone while the others go on.

<details><summary>❓ Check: a run of 3 parallel actions with <code>record_concurrency: 10</code> gets many 429 errors. Name two fixes. (click)</summary>

Lower the load: `record_concurrency: 3`, or `--concurrency-limit 1` / `-e sequential`. Or let the
errors heal: a `retry:` block with a larger `base_delay` (notebook 10). More attempts alone only
add requests while the provider is still over its limit.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** at scale, a request can hang, a ticket can be longer than the model reads, a
>   tool can find nothing, and too many calls at once trip the rate limit.
> - **Why it happened:** a run of thousands of records meets every rare case, and parallel calls
>   multiply the load.
> - **How agac solves it:** `request_timeout` ends a hung attempt so `retry:` can resend it;
>   `context_window` fails a too-long prompt without sending it; `on_empty` says what an empty
>   answer means; `record_concurrency` and `--concurrency-limit` set the load. None of them is an
>   edit, so tuning them answers nothing again.
> - **The limits I must admit:** the window check is an estimate (characters ÷ 4) and the sandbox
>   skips it; the vendor clients resend on their own; `on_empty` rarely applies to a JSON LLM answer.

+++
## Key points

1. `model_vendor`, `model_name`, `api_key` (a variable name) and generation settings choose the
   model; `agac inspect` refuses wrong vendor settings before any call, while a sandbox run accepts
   them. `endpoints:` adds an OpenAI-compatible server (online, JSON only); `--model ACTION=MODEL`
   changes one action's model for one run, and the run is labelled.
2. `agac usage` shows calls and tokens per action, kind and model; a `prices:` table adds an
   estimated cost. Prompt caching (Anthropic, `enable_prompt_caching`, up to 3 `{% cache_point %}`)
   is checked offline, with warnings.
3. `run_mode: batch` sends a file as a batch job and exits 4; the next run or `--wait` collects.
   Recovery runs in phases: missing records again (needs `retry:`), judge batches, then repair batches
   (needs `expect:`). `agac batch status/retrieve` read a batch by id and change nothing.
4. `request_timeout` limits one request, `context_window` refuses a prompt estimated too long,
   `on_empty` decides an empty answer, and `--concurrency-limit` and `record_concurrency` set the
   parallel load.

+++
## 🧠 Test yourself

1. Why did the sandbox run accept `temperature: 0.2` on `o3-mini`?
2. What does `api_key: OPENAI_API_KEY` hold?
3. After `--model classify=big-model`, a plain run reports an edit. Why, if the file did not change?
4. Why does a sandbox run show 0 tokens for online calls?
5. Which case of Experiment 13.3 stops the workflow, and why?
6. A batch run exits 4. Name two ways to continue.
7. In which order does agac recover a batch with dropped records and broken answers?
8. Why did 25 requests reach the server in Experiment 13.6?

<details><summary>Answers</summary>

1. A sandbox run sends the action to the mock, which accepts any setting; only `agac inspect` (no
   `--sandbox`) checks the real vendor.
2. The name of the environment variable that holds the key, not the key.
3. The store holds answers from `big-model`, and the file says `small-model`: a model edit for the
   records already answered.
4. The mock reports no token counts; only the mock batch provider does.
5. A 4th `{% cache_point %}`: Anthropic accepts 4 cache marks in a request, and agac keeps one for
   the end of a prompt that every record shares, so a template may hold at most 3 tags.
6. Run `agac run` again later, or use `agac run --wait`.
7. Missing records first (sent again unchanged), then judge batches, then repair batches with the
   failure list.
8. The first request for T-01 timed out after 1 second, and the client sent it again.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
