# 07 · Expectations

**Time:** about 45 minutes. **You need:** notebook 06.

**Questions this notebook answers:**

1. How do you write a rule about an answer, and what does agac do when an answer breaks it?
2. How does a repair use a hint, and what is kept when the tries run out?
3. Which rule types exist, and what do `severity`, `row_condition` and `hint` change?
4. Where else can rules live, and how do you see which rules run and how they did?
5. In which order does agac check an answer, and what is schema-echo?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb07 as here
work = fresh_workspace("07_expectations")
project = running_example.stage("data_flow", work / "triage")
```

+++
## 🔁 Review first

1. Which part of an action's YAML decides the fields its prompt may read, and what happens to an
   observed field that the prompt does not print?
2. A guard condition is false. What is the default for a guard written as a condition, and for a
   UDF guard (`udf:name`)?
3. Why can a sandbox run test a tool action's logic, but not an LLM action's answers?

<details><summary>Answer</summary>

1. `context_scope.observe`. An observed field that the prompt does not print goes in the context
   block, after the prompt, so the model still sees it.
2. A condition guard filters the record (`on_false: filter`); a UDF guard skips it (`skip`).
3. A sandbox run runs a tool's own code, so its output is the real output. The mock's answers to
   an LLM action are fake: they fit the schema but do not follow the prompt's meaning.
</details>

+++
## 1. A rule on the reply

> **📌 Ask F1 · `expect:`: repair, `structural`, `max_iterations`, `on_exhausted`.** You can add an
> `expect:` block to an action, choose how agac asks again when an answer breaks a rule (`repair`)
> or the schema (`structural`), limit the tries (`max_iterations`), and say what agac keeps when
> the tries run out (`on_exhausted`).
>
> **Why this section:** the team's policy allows at most 90 words in a first reply. The prompt of
> `draft_reply` says so, but nothing checks the answer.

The mock reads an action's rules and writes answers that pass them, so it cannot show a long
reply. `here.verbose_model` is a stand-in model for `StubModel` (notebook 01): it gives `classify`
the correct labels, and it writes long replies to billing and technical tickets, ignoring the
90-word line. It follows a hint in a repair prompt. **Assumption:** a real model breaks a length
rule like this on some tickets, not on every ticket of two categories; the stand-in makes the
problem easy to count.

```python cell
server = StubModel(here.verbose_model).start()
here.use_local_model(project, server)          # real runs go to the stand-in; --sandbox still uses the mock
prompt_line = [l for l in (project / "prompt_store/triage.md").read_text().splitlines() if "max_words" in l][0]
print("The prompt of draft_reply says:", prompt_line)
```

+++
#### 🧪 Experiment 7.1 · A long reply passes every check
- **What we test:** whether anything notices a reply over 90 words.
- **What we do:** a real run on the stand-in, then we count the words of the 24 stored replies.
- **What to look at:** the exit code and the number of replies over 90 words.

This failure is the result we want: it shows the problem.

```python cell
agac("run", "-w", "triage", cwd=project, expect=0, tail=2)
length = here.reply_words(store.records(project, "draft_reply", sandbox=False))
over = sorted(t for t, n in length.items() if n > 90)
print(len(over), "of 24 replies have more than 90 words:", ", ".join(over))
first_t06 = length["T-06"]
print("T-06 (an invoice, enterprise):", first_t06, "words; the policy allows 90")
check("replies over 90 words", len(over), 14)
```

+++
**What it means:** the run exits 0 and every record succeeded. The schema says only "`reply` is a
string", and T-06's 137-word reply is a string. The line in the prompt is a wish, not a check.

An **expectation** is a rule about an action's answer, checked after the schema. The
**expect block** (`expect:` in the action) holds the action's rules and says what agac does when
one fails. We add one rule, `reply_short`, in **observe mode** (`repair: none`): agac checks and
records a verdict, and asks the model nothing more.

```python cell
here.set_expect(project, "draft_reply", """
    expect:
      repair: none
      expectations:
        - id: reply_short
          type: word_count_between
          field: reply
          params: {max: 90}
""")
agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, tail=2)
observed = store.dispositions(project, sandbox=False)["draft_reply"]
print("success:", observed["success"], "| failed_checks:", observed["failed_checks"])
```

+++
The line `⚠ draft_reply ... 14 failed their checks` and the disposition `failed_checks` count the
records whose verdict did not pass. Each stored record now carries its **verdict** under
`draft_reply.expect`: whether it passed, and one outcome for each rule:

```python cell
t06 = next(r for r in store.records(project, "draft_reply", sandbox=False) if r["content"]["source"]["id"] == "T-06")
table(here.verdict(t06), headers=["rule", "severity", "passed", "skipped", "detail"], title="The verdict of T-06",
      read="The detail names the measured value and the limit: this is what a repair will tell the model.")
show_json(t06["content"]["draft_reply"]["expect"], title="draft_reply.expect of T-06, as stored", limit=14)
```

+++
**What it means:** observe mode found the 14 long replies and blocked nothing: the records are
stored as successes with a failed verdict, and later actions read them as usual. You can see
what a rule finds before you let it change anything.

+++
### Ask again: repair

A **repair** asks the model again for a record whose verdict failed. The key `repair:` says how:

| `repair:` | What the new request says |
|---|---|
| `none` | Nothing: observe mode, no new request |
| `retry` | The original prompt again, unchanged (a re-roll) |
| `auto` (the default) | The original prompt, the failed answer, each failed rule with its detail and its hint, and the rules that passed |
| `{prompt: $triage.Fix}` | Your own repair prompt, filled with the same failure list |

A **hint** is a sentence in a rule that tells the model how to fix the answer. **max_iterations**
is the total number of answers for one record, the first one included (default 3).

#### 🧪 Experiment 7.2 · A re-roll and a repair with a hint
- **What we test:** whether asking again fixes the long replies, with and without the failure list.
- **What we do:** `repair: retry`, then `repair: auto` with a hint, each with `max_iterations: 3`.
- **What to look at:** the replies still over 90 words, and the repair calls each run made.

> **🤔 Predict first:** the stand-in ignores the 90-word line of the prompt. How many long replies
> does `retry` fix?

```python cell
results = {}
for mode in ["retry", "auto"]:
    before = here.calls(project, "repair")
    here.set_expect(project, "draft_reply", f"""
    expect:
      repair: {mode}
      max_iterations: 3
      expectations:
        - {{id: reply_short, type: word_count_between, field: reply, params: {{max: 90}},
           hint: "Cut the reply to at most 90 words."}}
""")
    agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, show=False)
    length = here.reply_words(store.records(project, "draft_reply", sandbox=False))
    results[mode] = [sum(n > 90 for n in length.values()), here.calls(project, "repair") - before, length["T-06"]]
```

+++
```python cell
table([["observe (none)", len(over), 0, first_t06]] + [[m, *v] for m, v in results.items()],
      headers=["repair", "replies over 90 words", "repair calls", "T-06 words"], title="Three runs of draft_reply",
      read="retry sent the same prompt twice more for each long reply and got the same answer; auto fixed all 14 in one extra call each.")
check("repair calls of retry, auto", [results["retry"][1], results["auto"][1]], [28, 14])
t06_repair = [t for _, t in server.calls if "## Failed expectations" in t and "INV-2291" in t][-1]
print("The feedback agac added to T-06's repair prompt:\n" + here.repair_feedback(t06_repair))
```

+++
**What it means:** `retry` sent 28 requests (14 records × 2 more tries) and changed nothing,
because the same prompt gets the same kind of answer. `auto` added the feedback printed above:
the failed rule, its detail (`137 words, expected at most 90`) and the hint. The stand-in follows
the hint, so one repair call for each long reply fixed it. The 10 short replies were never sent
again.

**Consequence:** a repair helps when the request says what was wrong. A re-roll helps only with
noise, such as an answer cut off once. Repairs cost calls: `agac usage` counts them in their own
row, kind `repair`.

+++
### When the tries run out

**on_exhausted** says what agac keeps when a record still fails after `max_iterations` answers:
`return_last` (the default) stores the last answer with its failed verdict, `fail` stores the
record as `exhausted`, and `raise` stops the run. To make a rule fail on every try we use the
mock: a scenario can make it break a rule on purpose (`break_rules`, notebook 12), here on half
of its answers.

#### 🧪 Experiment 7.3 · Three endings for the same failures
- **What we test:** what each `on_exhausted` value does with records that fail three times.
- **What we do:** three fresh sandbox runs with the same scenario (seed 7), one per value.
- **What to look at:** the exit code and the dispositions of `draft_reply`.

```python cell
write_yaml(project, "sandbox.yml", """
seed: 7
actions:
  draft_reply:
    break_rules: {rules: [word_count_between], rate: 0.5}   # half of the mock's answers break the rule
""")
endings = []
for ending in ["return_last", "fail", "raise"]:
    here.set_expect(project, "draft_reply", f"""
    expect: {{repair: auto, max_iterations: 3, on_exhausted: {ending},
             expectations: [{{id: reply_short, type: word_count_between, field: reply, params: {{max: 90}}}}]}}""")
    res = agac("run", "-w", "triage", "--sandbox", "--fresh", cwd=project, show=False)
    d = store.dispositions(project).get("draft_reply", {})
    endings.append([ending, res.code, d.get("success", 0), d.get("failed_checks", 0), d.get("exhausted", 0)])
```

+++
```python cell
table(endings, headers=["on_exhausted", "exit code", "success", "failed_checks", "exhausted"],
      title="draft_reply after three tries, the same broken answers",
      read="return_last keeps the last answer and exits 0; fail stores the record as exhausted and exits 3; raise stops the run.")
print(res.find(r"Action 'draft_reply:inline' exhausted \d+ expectation iteration\(s\); still failing: \w+")[0])
```

+++
**What it means:** in the first two runs, the scenario made 3 records fail all three tries.

* `return_last`: the 3 records are stored as successes with a failed verdict (`failed_checks`).
  The run exits 0, and `agac retry` does not send them again: a later guard must read the verdict.
* `fail`: the 3 records are stored `exhausted`, the run exits 3, and `agac retry` can send them
  again.
* `raise`: the run stopped at the first record that ran out of tries, and stored no record of
  `draft_reply`. Use it when a failed answer must never be stored.

**structural** is the twin of `repair:` for an answer that breaks the schema or is not JSON. Its
default is `retry`, because a broken answer has nothing to keep. Section 4 shows it.

<details><summary>❓ Check: you want long replies never to reach a person, and you want <code>agac retry</code> to try them again tomorrow. Which <code>on_exhausted</code>? (click)</summary>

`fail`. The record is stored `exhausted`, later actions do not run on it, and `agac retry` sends
it again. `return_last` stores it as a success, so it reaches later actions unless a guard reads
the verdict, and `agac retry` skips it. `raise` stops the whole run for one record.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** the prompt said "at most 90 words", and 14 of 24 replies were longer. The
>   schema passed them, so nothing noticed.
> - **Why it happened:** an instruction in a prompt is not a check, and a schema checks shape, not
>   length or content.
> - **How agac solves it:** an `expect:` block checks rules after the schema and records a verdict
>   for each record. `repair: auto` asks again only for the failed records, with the failure and
>   my hint; `max_iterations` limits the tries; `on_exhausted` decides between keeping the last
>   answer, failing the record and stopping the run.
> - **The limits I must admit:** each repair is a paid call, and a model may still ignore the
>   hint. The mock passes my rules by design, so the sandbox tests the wiring of a rule, not the
>   rule; `break_rules` tests the failure path.

+++
## 2. Rule types, severity and row conditions

> **📌 Ask F2 · The rule types, `severity`, `row_condition`, `hint`.** You can choose a rule type
> for a check, say which severity blocks a record, limit a rule to some records with
> `row_condition`, and write a hint that a repair can use.
>
> **Why this section:** the policy has more rules than a length: no promises about dates, and a
> spam ticket is never urgent. Some rules must block, others only warn.

A rule's `type` names its check. A misspelled type is refused before any call, and the message
lists every type agac knows (this failure is the result we want):

```python cell
here.set_expect(project, "draft_reply", """
    expect:
      repair: none
      expectations:
        - {id: reply_short, type: word_count_under, field: reply, params: {max: 90}}
""")
typo = agac("inspect", "-w", "triage", cwd=project, expect=1, show=False)
known = typo.find(r"unknown type 'word_count_under'\. Known types: ([a-z_, ]+)")[0]
print("Known types:", known)
check("rule types", len(known.split(", ")), 12)
```

+++
The twelve types are pure checks of one value (or of the whole record, for `no_null_fields` and
`expression`), except `llm_judge`, which asks a model (notebook 08). Two more keys change a rule:

* **severity**: `error` (the default) makes the verdict fail; `warn` and `info` record the
  outcome but never make the verdict fail.
* **row_condition** (under `params`): a condition in guard syntax; on a record where it is false,
  the rule is not checked, and its outcome says so.

We give `draft_reply` the length rule with its hint and a `warn` rule against promises:

```python cell
here.set_expect(project, "draft_reply", """
    expect:
      repair: auto
      expectations:
        - {id: reply_short, type: word_count_between, field: reply, params: {max: 90},
           hint: "Cut the reply to at most 90 words."}
        - {id: no_date_promise, type: no_forbidden_phrases, field: reply, severity: warn,
           params: {phrases: ["by tomorrow", "we guarantee"]}}
""")
```

+++
And `classify` a rule that holds only for spam:

```python cell
here.set_expect(project, "classify", """
    expect:
      repair: none
      expectations:
        - {id: spam_is_not_urgent, type: accepted_values, field: urgency,
           params: {values: [low], row_condition: "category == 'spam'"}}
""")
```

+++
#### 🧪 Experiment 7.4 · What a severity and a row condition do to a verdict
- **What we test:** how a `warn` outcome and a waived rule show in the verdict.
- **What we do:** a real run on the stand-in with both blocks, then we read three verdicts.
- **What to look at:** `passed` of each outcome, and the verdict's `overall_pass`.

```python cell
agac("run", "-w", "triage", "--fresh", cwd=project, expect=0, tail=2)
reply = {r["content"]["source"]["id"]: r for r in store.records(project, "draft_reply", sandbox=False)}
label = {r["content"]["source"]["id"]: r for r in store.records(project, "classify", sandbox=False)}
rows = [["T-06 draft_reply", *o, reply["T-06"]["content"]["draft_reply"]["expect"]["overall_pass"]] for o in here.verdict(reply["T-06"])]
rows += [[f"{t} classify", *o, label[t]["content"]["classify"]["expect"]["overall_pass"]]
         for t in ["T-04", "T-01"] for o in here.verdict(label[t], "classify")]
table(rows, headers=["record", "rule", "severity", "passed", "skipped", "detail", "overall_pass"],
      title="Three verdicts", read="A failed warn rule leaves overall_pass true; a false row_condition gives a skipped outcome that counts as passed.")
```

+++
**What it means:**

* T-06 (enterprise): the repair fixed its length, so `reply_short` passed. The stand-in adds "We
  will fix this by tomorrow." to enterprise replies: `no_date_promise` failed, but as a `warn`
  rule it did not make the verdict fail, and it did not start a repair.
* T-04 is spam: `spam_is_not_urgent` was checked and passed (`low`).
* T-01 is billing: the `row_condition` is false, so the rule was not checked. Its outcome is
  `skipped`, with the reason in the detail, so you can tell "did not apply" from "never ran".

**Consequence:** start a new rule as `warn` (or with `repair: none`): it reports without blocking.
Make it `error` only when it fails the answers you would refuse, and passes the ones you accept.
Section 3 does this with a report.

<details><summary>❓ Check: a rule must hold only for enterprise tickets. Why can its <code>row_condition</code> not read <code>source.tier</code> here? (click)</summary>

A rule reads the answer of its own action by bare field names, and preflight checks each field
of a `row_condition` against the fields the action produces (`docs/reference/validation/expectations.md`,
"Row conditions"). `draft_reply` produces only `reply`. To condition on the plan, the action must
write it into its answer (for example a field `tier`), or a later guard must read both.
</details>

**Not tested here:** the refusal of a `row_condition` that names a field the action does not
produce; the answer above comes from the docs page.

+++
## 3. Rules in schema files, suites and reports

> **📌 Ask F4 · Rules in schema files and suites; `agac expect list/report`.** You can keep rules
> beside the field they test in the schema file, share them as a named suite, see which rules an
> action will run with `agac expect list`, and read how they did with `agac expect report`.
>
> **Why this section:** rules written inside one action are hard to reuse and easy to lose. The
> reviewer of a workflow must also see which rules will run, and the team needs a number to watch.

A rule can sit under a field of the schema file, without `field:` (its place names the field).
An `expect:` block with no `expectations:` reads them:

```python cell
write_yaml(project, "schema/triage/reply.yml", """
name: reply
fields:
  - id: reply
    type: string
    required: true
    expectations:
      - {id: reply_short, type: word_count_between, params: {max: 90}, hint: "Cut the reply to at most 90 words."}
      - {id: no_date_promise, type: no_forbidden_phrases, severity: warn, params: {phrases: ["by tomorrow", "we guarantee"]}}
""")
here.set_expect(project, "draft_reply", "    expect: {repair: auto}")
agac("expect", "list", "-w", "triage", "-A", "draft_reply", cwd=project, expect=0)
```

+++
`agac expect list` resolves the rules as the run will. Its heading names where they come from:
`draft_reply:schema` here, `draft_reply:inline` for a list in the action, or the name of a
**suite**: a file in the schema folder that holds only rules, named with `suite:`, so several
actions can share it:

```python cell
write_yaml(project, "schema/triage/reply_rules.yml", """
name: reply_rules
expectations:
  - {id: reply_short, type: word_count_between, field: reply, params: {max: 90}, hint: "Cut the reply to at most 90 words."}
""")
here.set_expect(project, "draft_reply", "    expect: {repair: auto, suite: reply_rules}")
print(agac("expect", "list", "-w", "triage", "-A", "draft_reply", cwd=project, expect=0, show=False).lines("suite")[0])
here.set_expect(project, "draft_reply", "    expect: {repair: auto}")     # back to the schema's rules
```

+++
`agac expect report` reads the verdicts that a run stored, rule by rule. We use it to
**calibrate** a new rule: to run it as `warn` on answers we already accept, before it may block.
The repaired replies are such answers. The new rule says a reply has at least 30 words:

#### 🧪 Experiment 7.5 · Calibrate a rule before it blocks
- **What we test:** whether a new rule `reply_not_curt` (at least 30 words) fits replies we accept.
- **What we do:** we add it as `warn`, run `draft_reply` again, and read `agac expect report`.
- **What to look at:** how many accepted replies the new rule fails.

> **🤔 Predict first:** every reply now has at most 90 words and was accepted. How many fail "at
> least 30 words"?

```python cell
here.set_expect(project, "draft_reply", """
    expect:
      repair: auto
      expectations:
        - {id: reply_short, type: word_count_between, field: reply, params: {max: 90}, hint: "Cut the reply to at most 90 words."}
        - {id: reply_not_curt, type: word_count_between, field: reply, params: {min: 30}, severity: warn}
""")
agac("run", "-w", "triage", "--rerun", "draft_reply", cwd=project, expect=0, show=False)
report = agac("expect", "report", "-w", "triage", "-A", "draft_reply", cwd=project, expect=0)
curt = sum(n < 30 for n in here.reply_words(store.records(project, "draft_reply", sandbox=False)).values())
```

+++
**What it means:** `reply_not_curt` failed on replies we accept: a short, friendly reply is good,
so the rule is wrong for this data, not the replies. As `warn`, it cost nothing: no repair, no
blocked record, and `draft_reply` still passed 24 of 24 records. As `error` with `repair: auto`,
it would have paid for a repair of each of these replies and made them longer for no reason.

`--fail-under` turns the report into a gate for CI: it exits non-zero when an action's pass rate
is below the number. Here every record passed:

```python cell
print("replies under 30 words:", curt)
gate = agac("expect", "report", "-w", "triage", "--fail-under", "95", cwd=project, expect=0, show=False)
print("agac expect report --fail-under 95 → exit code", gate.code)
```

+++
**Consequence:** rules in the schema file travel with the field; a suite shares them; `expect
list` shows a reviewer what will run; `expect report` shows what a rule finds before it blocks,
and `--fail-under` keeps the pass rate from falling unseen.

<details><summary>❓ Check: <code>defaults:</code> holds <code>expect: {suite: shared}</code>, and an action adds its own <code>expectations:</code> list. Which rules run on that action? (click)</summary>

Only the suite's. The two blocks merge key by key, and when the merged block holds both `suite`
and `expectations`, agac reads only the suite and says nothing
(`docs/reference/validation/expectations.md`, "Setting it once for a workflow"). `agac expect list`
shows the suite's name in the heading, which reveals it.
</details>

**Not tested here:** the merge rule in this check comes from the docs page, not from a run.

> **🎤 Say it in the interview**
> - **The problem:** a new rule is a guess about quality. A wrong one blocks good answers and pays
>   for repairs that make them worse, and rules hidden inside actions are hard to review.
> - **Why it happened:** nobody had run the rule on answers people already accepted.
> - **How agac solves it:** rules can sit under the schema field or in a shared suite; `agac expect
>   list` shows which rules will run and from where; a `warn` run and `agac expect report` show what
>   a rule finds before it blocks; `--fail-under` turns the pass rate into a CI gate.
> - **The limits I must admit:** the report counts verdicts, not truth; calibration needs answers a
>   person accepted; a `suite:` in `defaults:` silently replaces an action's own list.

+++
## 4. The checks in order

> **📌 Ask F6 · The validation layers; schema-echo detection.** You can name the checks an answer
> goes through, in order (parse, schema, rules), say what each one catches, including an answer
> that repeats the schema itself, and say what `structural` does at each.
>
> **Why this section:** a broken answer can fail in several ways. Knowing which check catches it
> tells you which setting repairs it.

`here.SloppyClassifier` is another stand-in. Its first answer to four tickets is unusable in four
ways; its second answer is correct:

| Ticket | First answer |
|---|---|
| T-02 | `Sure! The category is technical, and it is urgent.` (text, not JSON) |
| T-05 | the JSON Schema itself: `{"type": "object", "properties": {...}, "required": [...]}` |
| T-06 | `{"category": "Billing", ...}` (a value outside the enum) |
| T-07 | `{}` (an empty object) |

A **schema-echo** is an answer that repeats the JSON Schema instead of filling it. agac finds it
when the answer's top-level keys are schema words (`type`, `properties`, `required`) and none of
the declared fields.

#### 🧪 Experiment 7.6 · Four broken answers, with and without `expect:`
- **What we test:** which check catches each broken answer, and what `structural: retry` does.
- **What we do:** `classify` runs on the stand-in with no `expect:` block, then with `{repair: auto}`.
- **What to look at:** the message for each of the four tickets, the dispositions, the repair calls.

This failure is the result we want.

```python cell
server.answer = here.SloppyClassifier()
here.drop_expect(project, "classify")
broken = agac("run", "-w", "triage", "--fresh", cwd=project, expect=3, show=False)
for pattern in [r"Failed to parse JSON from response", r"Schema-echo detected: [^.]+\.",
                r"Field 'category': 'Billing' is not one of \[[^\]]+\]", r"Empty object: [^;]+"]:
    print("•", broken.find(pattern)[0])
print("classify:", store.dispositions(project, sandbox=False)["classify"]["failed"], "records failed")
```

+++
```python cell
server.answer = here.SloppyClassifier()          # a fresh stand-in: its first answers are broken again
here.set_expect(project, "classify", "    expect: {repair: auto}")
before = here.calls(project, "repair", "classify")
agac("run", "-w", "triage", "--fresh", cwd=project, expect=0, tail=2)
fixed = store.dispositions(project, sandbox=False)["classify"]
print("classify:", fixed["success"], "success,", fixed["failed"], "failed;",
      here.calls(project, "repair", "classify") - before, "structural repair calls")
server.stop()
```

+++
```python cell hidden
here.layers_diagram();
```

+++
How to read the diagram: the **grey** box is the model's answer as text. The **pink** boxes are
the three checks, in order: the first box holds the parse and then the schema check; an answer
reaches the rules only if it passed both. The **purple** box is the store. The **teal** boxes ask
the model again: `structural` after a failed parse or schema check (T-02, T-05, T-06, T-07),
`repair` after a failed `error` rule.

**What it means:** with no `expect:` block, each broken answer failed its record (reason
`parse_error`), and the other 20 succeeded. The schema check caught three different faults: a
value outside the enum, an echo of the schema, an empty object. With `{repair: auto}`, the default
`structural: retry` sent the same prompt once more for each of the 4 records, and all 24 succeeded.
Rules (section 1) run only on an answer that passed both checks: a rule never sees a broken answer.

⚠️ **Docs and code disagree.** `docs/reference/validation/output-validation.md` ("Regenerating on
Schema Failure") says that with no `expect:` block, a schema mismatch is logged as a warning and
"the record continues with no change". In v5.1.0 the record fails (`parse_error`), as the first run
above shows. The warning printed for each of the four says "the answer did not parse" even for the
three answers that parsed, and the schema-echo message adds a hint about tool UDFs, which does not
apply to an LLM action (see notebook 27).

**Consequence:** a broken format is not a quality problem; `structural` handles it without your
rules. Use `structural: auto` (send the schema error to the model) only for a model that breaks the
format in the same way every time.

<details><summary>❓ Check: put the four checks in order for one answer: rules, parse JSON, store, schema. (click)</summary>

Parse JSON, schema, rules, store. A failed parse or schema check goes to `structural`; a failed
`error` rule goes to `repair`; only an answer that passed both checks gets a verdict and is stored.
</details>

> **🎤 Say it in the interview**
> - **The problem:** a model sometimes answers with prose, an empty object, a wrong enum value, or
>   the JSON Schema itself.
> - **Why it happened:** a model generates text; following a format is a request it can miss.
> - **How agac solves it:** three checks in order: parse, schema (with schema-echo and empty-object
>   detection), then rules. `structural` asks again after the first two (default `retry`); rules
>   only ever see a well-formed answer. Without an `expect:` block, such a record fails and
>   `agac retry` can ask again later.
> - **The limits I must admit:** a re-roll helps only with occasional faults; `structural: auto`
>   is for a model that errs the same way every time; the warning says "did not parse" even for an
>   answer that parsed.

+++
#### 🧭 Decision D9 · Why rules on outputs, repair with hints, and calibration before a rule may block?

| Option | What we gain | What it costs |
|---|---|---|
| The rule only in the prompt | Nothing new to write | Nothing checks it: 14 of 24 replies broke it, and the run exited 0 (7.1) |
| A guard after the action filters long replies | Simple; no extra call | The record is lost, not fixed, and nobody learns why |
| Rules with a blind re-roll (`retry`) | No new prompt text | The same prompt gives the same kind of answer: 28 calls fixed nothing (7.2) |
| **Rules on the output, a verdict per record, `repair: auto` with hints, `warn` first (agac)** | Each answer is checked where it is made; only failed records are asked again, with the failure and the hint (14 calls fixed 14, 7.2); a `warn` run shows a bad rule before it costs anything (7.5) | Each repair is a paid call; a model may ignore the hint; a wrong rule that blocks rejects good answers and pays to make them worse |

**Choice:** rules on the output, because a prompt is a request and only a check after the answer is a
guarantee. Repair with hints, because the failure list is exactly what the model needs. Calibrate in
`warn` or observe mode first, because a rule is a guess about quality until it passes the answers you
accept.

**In production:** watch the repair calls in `agac usage` and the pass rate in `agac expect report`.
**The sign that would make us change:** repair calls grow to a large share of the main calls, or one
rule fails most first answers. Then fix the prompt (or the model) instead of paying for repairs, and
keep the rule as the check.

+++
## Key points

1. A rule in `expect:` checks the answer after the schema and stores a verdict on each record;
   `repair: none` only observes (14 of 24 replies failed the 90-word rule, and nothing else noticed).
2. `repair: auto` asks again only for failed records, with the failed rule, its detail and its hint;
   `retry` re-rolls the same prompt. `max_iterations` counts all answers; `on_exhausted` keeps the
   last answer (`return_last`), stores the record `exhausted` (`fail`) or stops the run (`raise`).
3. Twelve rule types, one of them `llm_judge`. `severity: error` fails the verdict, `warn` and `info`
   only record; `row_condition` waives a rule on some records, visibly; a `hint` guides the repair.
4. Rules can live under a schema field or in a named suite; `agac expect list` shows which rules run
   and from where, `agac expect report` how they did, and `--fail-under` makes it a CI gate.
   Calibrate a new rule as `warn` on accepted answers before it blocks.
5. An answer goes through parse, schema (with schema-echo and empty-object detection), then rules.
   `structural` repairs the first two (default `retry`); without `expect:`, such a record fails.

+++
## 🧠 Test yourself

1. The prompt says "at most 90 words". Why is that not enough?
2. What does `repair: none` do, and when is it the right choice?
3. What does a repair prompt under `repair: auto` contain that `retry` does not?
4. `max_iterations: 3`: how many repair calls can one record cost at most?
5. Which `on_exhausted` value lets `agac retry` try the record again?
6. A `warn` rule fails. Does the record's verdict pass? Does a repair start?
7. What is schema-echo, and which check finds it?
8. Why does the mock make a poor test of whether a rule is right?

<details><summary>Answers</summary>

1. A prompt line is a request; nothing checks the answer against it (Experiment 7.1).
2. It checks the rules and stores a verdict, but asks nothing again and blocks nothing. Use it to see
   what a new rule finds, before it may block.
3. The failed answer, each failed rule with its detail and hint, and the rules that passed.
4. Two: the first answer counts as one of the three.
5. `fail`: the record is stored `exhausted`. `return_last` stores a success; `raise` stops the run.
6. Yes, the verdict passes (`overall_pass` stays true), and no repair starts: only `error` rules block.
7. An answer that repeats the JSON Schema (`type`, `properties`, `required`) instead of filling it;
   the schema check finds it.
8. The mock reads the rules and writes answers that pass them, so every rule passes. It tests the
   wiring; `break_rules` tests the failure path; real or stand-in answers test the rule.
</details>


+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
