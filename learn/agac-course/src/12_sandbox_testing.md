# 12 · The sandbox as a test harness

**Time:** about 45 minutes. **You need:** notebook 11.

**Questions this notebook answers:**

1. How do you make the mock fail, break a rule or give a fixed answer, on purpose?
2. How do you test a tool that calls a service, without the service?
3. What do the presets `happy` and `chaos` test, and what do they miss?
4. How do you turn a sandbox run into a test that passes or fails, for one workflow or several?

**🔁 Review first:**

1. Why can `agac sandbox check` grade a workflow, although the mock's answers are fake?
2. Which error kinds does a `retry:` block send again?
3. You edit the prompt of `draft_reply` and run again. What does agac call?

<details><summary>Answers</summary>

1. The mock and the scenario decide the same way for the same input, so a sandbox run gives the
   same statuses and counts every time. The check grades those (the wiring), not the meaning of the
   answers (notebook 09).
2. The transient ones: `rate_limit`, `timeout` and `server_error` (notebook 10).
3. Nothing. An edit re-runs nothing; the run reports it, and `--rerun draft_reply` answers the
   records again (notebook 11).
</details>

```python cell
%run ../course_helpers/setup.py
import shutil
from course_helpers.extra import nb12 as here
work = fresh_workspace("12_sandbox_testing")
```

+++
## 1. Faults, broken rules and fixed answers

> **📌 Ask H2 · Scenarios: faults, `break_rules`, `pin`, `stub`, `records`, `batch`, presets.** You
> can write a scenario that makes the mock fail calls (`errors`, `heal_on_attempt`), break a rule
> (`break_rules`), give a fixed value (`pin`) to all records or to the records a `match` selects
> (`records`), replace a tool's code (`stub`) and shape batches (`batch`), and say what the presets
> `happy` and `chaos` do.
>
> **Why this section:** a test of the ticket project needs known inputs: a spam ticket that is
> spam, a provider that fails, an answer that breaks a rule. The mock alone gives none of them.

The project under test is the one of notebook 04, with three additions: a `retry:` block, and on
`draft_reply` a guard (no reply to spam) and a rule (a reply of 3 to 90 words, repaired if not).

```python cell
triage = here.test_project(work / "triage")
```

+++
A **test harness** is the code that runs a program under known conditions and checks the result.
pytest is one for Python; the sandbox is one for a workflow. The guard must filter exactly the 3
spam tickets (T-04, T-11 and T-19). We run it with the mock as it is:

#### 🧪 Experiment 12.1 · Can a test rely on the mock's categories?
- **What we test:** how many records the guard filters when the mock writes the categories.
- **What we do:** a sandbox run with no scenario file (the preset `happy`: no faults).
- **What to look at:** the records `draft_reply` filtered, and the categories of the 3 spam tickets.

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=triage, expect=0, tail=2)
mock_categories = here.categories(triage)
print("draft_reply:", here.counts(triage, "draft_reply"))
print("the spam tickets:", {t: mock_categories[t] for t in here.SPAM})
```

+++
**What it means:** the guard filtered 5 records, but 2 of the 3 spam tickets got `billing` from the
mock. The mock picks an allowed value, not the right one (notebook 02). A test "the guard filters
the spam tickets" cannot pass on these answers, even when the guard is right.

A pin (notebook 05) sets a field of the mock's answer to a fixed value. Under `actions:`, it applies to every
record of the action; a **match** in a `records:` entry selects records by the fields the action
observes, and its rules win over the action's.

```python cell
spam = "\n".join(f"  - match: {{source.subject: {here.subject(t)!r}}}   # {t}\n"
                 f"    actions: {{classify: {{pin: {{category: spam}}}}}}" for t in here.SPAM)
write_yaml(triage, "sandbox.yml", f"""
seed: 7
actions:
  classify:
    pin: {{category: billing}}        # every ticket is billing ...
records:                             # ... except the three that a match selects
{spam}
""")
show_file(triage / "sandbox.yml", root=triage)
```

+++
#### 🧪 Experiment 12.2 · The same guard, with known categories
- **What we test:** whether the guard filters exactly the spam tickets.
- **What we do:** the same run with the pins (`--fresh`, because a scenario change is not an edit).
- **What to look at:** the counts of `draft_reply`.

```python cell
agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, tail=2)
pinned = here.counts(triage, "draft_reply")
print("draft_reply:", pinned)
check("records the guard filtered", pinned["filtered"], 3)
```

+++
**What it means:** with the inputs fixed, the guard filtered 3 records: the spam tickets. Now a
change that breaks the guard changes this count, and a test can catch it (section 4).

A pin is like a **fixture** in pytest: a fixed input that the test sets before it runs. The value is
kept even when the schema refuses it, so you can also pin a wrong value on purpose.

+++
### Faults that heal, and faults that stay

`errors` makes calls fail (notebook 10). **break_rules** changes the mock's answer so that the real
check of one rule fails (`rules: all` picks one error rule of the action, or name rule types).
`heal_on_attempt: 2` stops a fault from the second attempt on: the retry or the repair round passes.

#### 🧪 Experiment 12.3 · Do the recovery paths work?
- **What we test:** the `retry:` block and the repair of `draft_reply`'s rule, under faults.
- **What we do:** we add rate limits and timeouts to `classify` and broken rules to `draft_reply`,
  first with `heal_on_attempt: 2`, then without it.
- **What to look at:** the `SANDBOX scenario` line, the counts, the exit code.

```python cell
faults = (triage / "sandbox.yml").read_text().replace("    pin: {category: billing}        # every ticket is billing ...\n",
    "    pin: {category: billing}\n    errors: {rate: 0.25, kinds: [rate_limit, timeout], heal_on_attempt: 2}\n"
    "  draft_reply:\n    break_rules: {rules: all, rate: 0.5, heal_on_attempt: 2}\n")
write_yaml(triage, "sandbox.yml", faults)
show_file(triage / "sandbox.yml", lines=(1, 7), root=triage)
healed = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, show=False)
print(here.scenario_line(healed), f"[exit code {healed.code}]")
print("classify:", here.counts(triage, "classify"), " draft_reply:", here.counts(triage, "draft_reply"))
```

+++
> **🤔 Predict first:** without `heal_on_attempt`, the rule can break on every repair round. What
> exit code does the run give when some replies still break the rule?

```python cell
write_yaml(triage, "sandbox.yml", faults.replace("rate: 0.5, heal_on_attempt: 2", "rate: 0.5"))
stays = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, tail=2)
print(here.scenario_line(stays))
left = here.counts(triage, "draft_reply")
print("draft_reply:", left)
check("replies that still break the rule", left["failed_checks"], 3)
```

+++
**What it means:** with healing faults, the run recovered everything: the scenario line counts the
faults it injected (errors and broken rules), and every record succeeded. Without healing, 3
replies still broke the rule after three generations. They count as **failed checks**, and the run
still exited 0: a failed check is not a failed record, so it does not change the exit code.

**Consequence:** "exit code 0" does not prove that the recovery worked. A test must read the counts.

The order of the rules: a `records` entry wins over `actions`, and `actions` wins over `defaults`;
each key (`errors`, `break_rules`, `pin`, `latency_ms`) replaces the one below it whole.

<details><summary>❓ Check: a scenario sets <code>defaults: {errors: {rate: 0.1}}</code> and <code>actions: {classify: {pin: {category: spam}}}</code>. Does <code>classify</code> still get errors? (click)</summary>

Yes. `classify`'s entry sets only `pin`; it does not set `errors`, so the `errors` of `defaults`
stay. Had it set `errors: {rate: 0}`, that key would replace the default whole, and `classify`
would get no errors.
</details>

+++
## 2. A tool that calls a service

The team adds a tool action, `crm_lookup`, that asks the company's CRM who owns the customer's
account. The test machine has no CRM. This failure is a problem, not a wanted result:

#### 🧪 Experiment 12.4 · The sandbox runs the tool's code
- **What we test:** what a sandbox run does with a tool that calls a service.
- **What we do:** add the tool, run; then set `stub: true` for it in the scenario, and run again.
- **What to look at:** the exit code, the error, and the line of `crm_lookup`.

```python cell
here.add_crm_tool(triage)
broken = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=1, tail=3)
print(broken.find(r"URLError: <urlopen error \[Errno 111\] Connection refused>")[0])
```

+++
A sandbox run replaces only the model. A tool action runs its own code, so `crm_lookup` called the
CRM address, got "connection refused" for every record, and the action failed (exit code 1). A
**stub** replaces the tool's code in a sandbox run: the mock builds its output from the tool's
output schema, and a `pin` can fix a field.

```python cell
scenario = (triage / "sandbox.yml").read_text().replace("rate: 0.5}", "rate: 0.5, heal_on_attempt: 2}")
write_yaml(triage, "sandbox.yml", scenario.replace("records:", "  crm_lookup:\n"
           "    stub: true                      # the code does not run in the sandbox\n"
           "    pin: {account_owner: test-owner}\nrecords:", 1))
stubbed = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, show=False)
print("\n".join(stubbed.lines("stub")))
print(store.records(triage, "crm_lookup")[0]["content"]["crm_lookup"])
```

+++
**What it means:** with `stub: true`, the run named the stubbed tool, did not call its function,
and stored a record built from the schema (`open_tickets` is a fake number; `account_owner` is the
pinned value). The guard, the dispositions and the store work as for a tool that ran. A real run
does not read the scenario, so it calls the CRM.

**Consequence:** stub every tool that reaches a service, so the sandbox stays offline and fast.
The mock cannot stub a FILE tool (it decides how many records it returns), unless it is terminal.

+++
## 3. Presets: `happy` and `chaos`

A **preset** is a scenario built into agac. `happy` has no faults. `chaos` has, on every LLM action,
errors (`rate_limit`, `timeout`, `truncated`, `empty`) on 10% of calls and broken rules on 20%,
each healing at the second attempt, a judge pass rate of 70%, and batch drops (seed 0). A preset
keeps the `stub` entries of the project's scenario file and nothing else of it.

#### 🧪 Experiment 12.5 · Is the project chaos-proof?
- **What we test:** whether the workflow completes under `chaos`.
- **What we do:** run `--scenario chaos` on the project of notebook 04 as it is, on our project,
  and on our project with `expect: {repair: auto}` in `defaults:`.
- **What to look at:** the exit codes, and which records fail.

```python cell
rows = []
plain = running_example.stage("data_flow", work / "plain")
for name, project in [("notebook 04, no retry, no expect", plain), ("+ retry, expect on draft_reply", triage)]:
    result = agac("run", "-w", "triage", "--sandbox", "--fresh", "--scenario", "chaos", cwd=project, show=False)
    rows.append([name, result.code, here.scenario_line(result), here.counts(project, "summarize")])
here.edit_workflow(triage, "  retry: {max_attempts: 2}\n", "  retry: {max_attempts: 2}\n  expect: {repair: auto}           # every action\n")
result = agac("run", "-w", "triage", "--sandbox", "--fresh", "--scenario", "chaos", cwd=triage, expect=0, show=False)
rows.append(["+ expect: {repair: auto} in defaults", result.code, here.scenario_line(result), here.counts(triage, "summarize")])
why = agac("dispositions", "-w", "triage", "--sandbox", "-A", "summarize", "--quarantined", cwd=plain, show=False)
check("summaries failed with parse_error in the first project", why.text.count("parse_error"), 3)
table(rows, headers=["project", "exit code", "scenario line", "summarize"], title="The chaos preset",
      read="The 3 failed summaries are answers that came back cut off or empty; only repair fixes those.")
```

+++
**What it means:** the first two projects failed 3 summaries with a `parse_error` (cut off or empty
answers): `retry:` does not send those, and `summarize` had no `expect:` block. With `expect:
{repair: auto}` on every action, the run completed. Also look at the scenario line: `chaos` broke
no rule in these runs. Its decisions are fixed by seed 0, and no 20% draw fell on a reply.

**Consequence:** `chaos` is one fixed sample of trouble, a cheap smoke test. To test one path for
sure (a broken rule on every record), write your own scenario with `rate: 1.0`.

The `batch:` section shapes the mock batch provider: `polls_until_complete` (status checks before a
batch completes), `drop_rate` (results it leaves out the first time) and `fail` (actions whose batch
fails). Notebook 13 runs batches; here one line shows a dropped result recovered by `retry:`:

```python cell
batch = running_example.stage("first_action", work / "batch")
here.edit_workflow(batch, "  model_name: mock\n", "  model_name: mock\n  run_mode: batch\n  retry: {max_attempts: 2}\n")
write_yaml(batch, "sandbox.yml", "seed: 7\nbatch: {drop_rate: 0.25, polls_until_complete: 1}\n")
waited = agac("run", "-w", "triage", "--sandbox", "--wait", cwd=batch, expect=0, tail=1)
print(here.scenario_line(waited))
```

+++
> **🎤 Say it in the interview**
> - **The problem:** I must test that a workflow survives rate limits, broken answers and a CRM
>   that is down, without a key, without the CRM, and with the same result every time.
> - **Why it happened:** real failures are rare and random, and the mock's answers are fake.
> - **How agac solves it:** a scenario file tells the mock which calls fail (`errors`), which
>   answers break a rule (`break_rules`), which fields are fixed (`pin`, per record with
>   `records`), which tools do not run (`stub`) and how batches behave (`batch`). Every decision is
>   a hash of the seed, the action, the record's input and the attempt, so a run repeats exactly.
> - **The limits I must admit:** a scenario tests the wiring and the recovery paths, not answer
>   quality. `chaos` is one sample (it broke no rule here). A tool that is not stubbed runs for real.

+++
## 4. Outcomes checked as tests

> **📌 Ask H3 · `agac sandbox check` and `sandbox_expected.yml`.** You can write the expected
> outcomes of a sandbox run in `sandbox_expected.yml`, run `agac sandbox check`, read a failure, and
> keep the files of two workflows apart with `sandbox.<workflow>.yml` and
> `sandbox_expected.<workflow>.yml`.
>
> **Why this section:** Experiment 12.3 showed that the exit code misses failed checks. A test must
> state the counts that matter, and fail when one changes.

The **expected outcomes file** `sandbox_expected.yml` states values of a sandbox run: its exit code,
the counts of the `SANDBOX scenario` line, and per action its status and disposition counts.
`agac sandbox check` runs the workflow as `agac run --sandbox --fresh --wait` does, and compares.
We read the counts once, then write the file:

```python cell
base = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=triage, expect=0, show=False)
print(here.scenario_line(base))
agac("dispositions", "-w", "triage", "--sandbox", cwd=triage, expect=0, head=9)
```

+++
We keep the values that a change of the workflow must not move:

```python cell
write_yaml(triage, "sandbox_expected.yml", """
exit_code: 0
scenario: {errors: 9, rules_broken: 11}          # the faults of sandbox.yml, all healed
actions:
  classify: {status: completed, success: 24}
  draft_reply: {status: completed, success: 21, filtered: 3}   # the 3 spam tickets get no reply
  crm_lookup: {status: completed, success: 24}
""")
```

#### 🧪 Experiment 12.6 · A test that passes, then fails
- **What we test:** whether `agac sandbox check` catches a change that the run's exit code misses.
- **What we do:** check; then a teammate types `"Spam"` for `"spam"` in the guard; check again.
- **What to look at:** the rows marked ✗, and the exit codes of the check and of the run.

```python cell
here.check_report(agac("sandbox", "check", "-w", "triage", cwd=triage, expect=0, show=False))
```

+++
This failure is the result we want: the test must catch the typo.

```python cell
here.edit_workflow(triage, 'classify.category != "spam"', 'classify.category != "Spam"')
typo = agac("sandbox", "check", "-w", "triage", cwd=triage, expect=1, show=False)
here.check_report(typo)
check("rules broken with the typo", typo.find(r"scenario rules_broken: expected 11, got (\d+)")[0], "13")
```

+++
**What it means:** the guard compared with `Spam`, which no answer holds, so it filtered nothing:
`draft_reply` answered 24 records and filtered 0, and the spam tickets got replies. The run itself
exited 0 (the `exit code` row holds). The check failed with exit code 1 and named each value that
changed, with the expected and the actual value. (`rules_broken` changed too, from 11 to 13: the
3 spam tickets now got replies, and the rule broke on 2 of them.) We fix the typo, and the check
passes again:

```python cell
here.edit_workflow(triage, 'classify.category != "Spam"', 'classify.category != "spam"')
fixed = agac("sandbox", "check", "-w", "triage", cwd=triage, expect=0, show=False)
print(fixed.out.splitlines()[-1], f"[exit code {fixed.code}]")
```

+++
The file is checked before the run. A misspelled key stops the check with exit code 2, so a wrong
test never passes by checking nothing:

```python cell
write_yaml(triage, "typo_expected.yml", "actions:\n  draft_reply: {sucess: 21}\n")
agac("sandbox", "check", "-w", "triage", "--expected", "typo_expected.yml", cwd=triage, expect=2, tail=1)
```

+++
#### 🧪 Experiment 12.7 · What the sandbox check does not see
- **What we test:** a mistake in the settings of the real vendor.
- **What we do:** on a copy, set the real vendor (`openai`) with a misspelled `vendor_params` key,
  then run `agac sandbox check` and `agac inspect` (no `--sandbox`).
- **What to look at:** the two exit codes.

```python cell
vendor = work / "vendor_typo"
shutil.copytree(triage, vendor)
here.edit_workflow(vendor, "  model_vendor: agac-provider   # the offline mock; a real vendor and model go here\n  model_name: mock\n",
                   "  model_vendor: openai\n  api_key: OPENAI_API_KEY\n  model_name: gpt-4o-mini\n  vendor_params: {reasoning_effrot: low}\n")
passed = agac("sandbox", "check", "-w", "triage", cwd=vendor, expect=0, show=False)
print("agac sandbox check:", passed.out.splitlines()[-1], f"[exit code {passed.code}]")
real = agac("inspect", "-w", "triage", cwd=vendor, expect=1, show=False)
print("agac inspect:", real.find(r"vendor_params for 'openai': 'reasoning_effrot' is not a request parameter")[0],
      f"[exit code {real.code}]")
```

+++
This result is a problem: the sandbox check passed a workflow that a real run refuses.

⚠️ **Docs and code disagree.** `docs/guides/sandbox.md` ("What Changes in a Sandbox Run") says
"The configuration must still be valid for its real vendor." A sandbox run replaces the vendor by
the mock before preflight, and the mock accepts any `vendor_params`: the sandbox check passed
(exit 0) while `agac inspect` refused the same file (exit 1). The same holds for `base_url` on an
Anthropic action and a `temperature` on an OpenAI reasoning model (checked while writing this
notebook). **Consequence:** in CI, run `agac inspect -w <workflow>` next to `agac sandbox check`.

+++
### Two workflows, two sets of files

A scenario names the actions of one workflow. The team adds a second workflow, `digest`, to the same
project:

```python cell
here.add_digest_workflow(triage)
refused = agac("run", "-w", "digest", "--sandbox", cwd=triage, expect=1, head=8)
print("...", refused.find(r"sandbox\.yml is read for each of the project's 2 workflows[^)]*\)")[0])
```

+++
This failure is the result we want: agac read `sandbox.yml` for `digest`, found actions that
`digest` does not have, and refused before any call. The message names the fix. A run of workflow
`W` reads `sandbox.W.yml` first, and `sandbox.yml` only when there is none; `agac sandbox check -w
W` reads `sandbox_expected.W.yml` first. We name the files of `triage`:

```python cell
for name in ["sandbox", "sandbox_expected"]:
    (triage / f"{name}.yml").rename(triage / f"{name}.triage.yml")
agac("run", "-w", "digest", "--sandbox", cwd=triage, expect=0, tail=1)
renamed = agac("sandbox", "check", "-w", "triage", cwd=triage, expect=0, show=False)
print(*[line for line in renamed.out.splitlines() if line.startswith(("Sandbox check", "PASS"))], sep="\n")
```

+++
```python cell
table([["a fixture (a known input)", "a scenario: pin, records, stub, errors, break_rules", "sandbox.<workflow>.yml"],
       ["an assertion", "a value in the expected outcomes file", "sandbox_expected.<workflow>.yml"],
       ["`pytest` (run and compare)", "`agac sandbox check -w W`", "exit code 0 pass, 1 fail, 2 bad file"],
       ["a test that fails on a bug", "a ✗ row with the expected and the actual value", "Experiment 12.6"]],
      headers=["pytest", "agac", "where"], title="The sandbox, read as a test suite",
      read="Each row maps a pytest idea to its agac form. CI runs the check and reads its exit code.")
```

+++
<details><summary>❓ Check: a teammate changes <code>on_false: filter</code> to <code>on_false: skip</code> in the guard. Which value of the expected file catches it? (click)</summary>

`draft_reply: {filtered: 3}`. With `skip`, the 3 spam records are not filtered: they count as
`guard_skipped`, so `filtered` becomes 0 and the row fails. `success: 21` holds (the skipped records
are not answered), so a file with only `success` would miss the change. The exit code holds too.
</details>

+++
#### 🧭 Decision D13 · Why a mock vendor with scenarios, and outcomes checked as tests?

| Option | What we gain | What it costs |
|---|---|---|
| Test against the real provider | Real answers | Costs money, needs a key and the network, and gives other answers on every run, so a test cannot state exact counts |
| Record real answers once, replay them (cassettes) | Real answers, offline | A prompt or schema change makes the recording stale; faults are hard to record |
| **A mock vendor that answers from the schema, with a scenario of faults and fixed values, decided by a hash (agac)** | Offline, free, the same counts every run (Experiments 12.2, 12.6); faults on demand (`errors`, `break_rules`, `heal_on_attempt`); tools stubbed | Fake answers: it tests the wiring and the recovery paths, never the quality; the vendor's own settings are not checked (12.7) |
| Assert by reading the run's output by hand | Nothing to write | Misses what the exit code misses (3 failed checks, exit 0) |
| **Expected outcomes in a file, compared by `agac sandbox check` (agac)** | One command for CI; each value names what changed | Someone must update the file when the workflow changes on purpose |

**Choice:** the mock with scenarios plus a file of expected outcomes, because a workflow's wiring
and recovery paths can then be tested like code: offline, repeatable and in CI. Answer quality is
tested elsewhere: judges (notebook 08) and evaluation with a real or stand-in model (notebook 21).

**In production:** CI runs `agac inspect -w W` and `agac sandbox check -w W` for every workflow on
every change. **The sign that would make us change it:** the bugs that reach production are wrong
answers, not broken wiring. Then add evaluation on golden records with a real model (notebook 21).

+++
> **🎤 Say it in the interview**
> - **The problem:** a workflow change can break a guard, a route or a recovery path, and the run
>   still exits 0.
> - **Why it happened:** the exit code reports failed records, not failed checks or wrong counts.
> - **How agac solves it:** `sandbox_expected.yml` states the exit code, the scenario counts and the
>   counts of each action; `agac sandbox check` runs the workflow in the sandbox and fails on the
>   first value that differs, naming it. Per-workflow files keep two workflows apart.
> - **The limits I must admit:** the check passes a vendor setting that a real run refuses, so run
>   `agac inspect` too; and the file must be updated by hand after a change made on purpose.

+++
## Key points

1. A scenario fails calls (`errors`), breaks rules (`break_rules`), heals both from an attempt
   (`heal_on_attempt`), and fixes fields (`pin`) for an action or for the records a `match`
   selects (`records`). Every decision is a hash, so runs repeat exactly.
2. A sandbox run runs a tool's code; `stub: true` replaces it with output built from the schema.
3. `happy` has no faults; `chaos` is a fixed sample of faults that needs `retry:` and `expect:
   {repair: auto}` on every action. It may miss a path (it broke no rule here).
4. `agac sandbox check` compares a fresh sandbox run with `sandbox_expected.yml` (exit 0 pass, 1
   fail, 2 bad file); `sandbox.<workflow>.yml` and `sandbox_expected.<workflow>.yml` keep workflows
   apart. Run `agac inspect` next to it, for the real vendor's settings.

+++
## 🧠 Test yourself

1. Why did the guard test fail without pins?
2. What does `heal_on_attempt: 2` do?
3. A run ends with 3 failed checks. What is its exit code?
4. What happens to a tool that calls a service in a sandbox run without `stub`?
5. Which two settings make a workflow pass `chaos`?
6. `agac sandbox check` exits 2. What is wrong?
7. A project has two workflows and one `sandbox.yml`. Why can the run of one workflow be refused?

<details><summary>Answers</summary>

1. The mock picks an allowed category, not the right one: 2 of the 3 spam tickets got `billing`.
2. The fault stops from the second attempt of each record, so a retry or a repair round passes.
3. 0. A failed check is not a failed record; only the counts show it.
4. Its code runs and calls the service; offline, the call fails and the action fails.
5. `retry:` with 2 or more attempts, and `expect: {repair: auto}` on each LLM action (and
   `severity: warn` on judge rules).
6. The expected outcomes file is missing or not valid, for example an unknown key such as `sucess`.
7. `sandbox.yml` is read for every workflow that has no `sandbox.<workflow>.yml`, and it names
   actions the other workflow does not have; agac refuses such a scenario.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
