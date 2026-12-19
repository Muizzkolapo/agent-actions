# 21 · Evaluation and prompt tuning

**Time:** about 45 minutes. **You need:** notebooks 08 (judges and golden records) and 20
(traces, labels and `agac traces --diff`).

**Questions this notebook answers:**

1. Why can the sandbox mock not tell you whether a new prompt is better?
2. How do you measure several prompts on several models in one run, and read the result?
3. What does `agac tune` do, step by step, and what does it cost?
4. Why does `agac tune` learn from failures, decide on held-back records, and change the
   prompt only through `--accept`?

```python cell
%run ../course_helpers/setup.py
from course_helpers.extra import nb21 as here
work = fresh_workspace("21_evaluation_tuning")
```

+++
**🔁 Review first** (notebooks 18 to 20):

1. A sandbox run writes no `outputs:` tables. Which offline run does write them?
2. Why is human review an action in the graph, and not a pause in a script?
3. `agac traces --diff A B --stats` compares two runs. What do you need for its test, and what
   does a corrected p-value above 0.05 mean?

<details><summary>Answers</summary>

1. A run without `--sandbox` on `model_vendor: agac-provider`. It uses the same mock, costs
   nothing, and writes the real store and the output tables.
2. As an action, the review is in the graph that agac checks before the run, each record keeps
   its own state while it waits, and each decision is stored as data like any other answer.
3. Two runs of the same records (labels make them easy to name) and at least 20 record pairs.
   Above 0.05, the change could be chance: the test does not call it a change.
</details>

+++
## 1. The mock cannot grade a prompt

Notebook 07 gave `classify` rules, and notebook 08 compared its answers with golden records
(records with a correct label that a person wrote). Now you want a better prompt. The first
idea: change the prompt, run it in the sandbox, and count the correct labels.

#### 🧪 Experiment 21.1 · One new line in the prompt, in the sandbox
- **What we test:** whether the mock's answers say anything about the meaning of a prompt.
- **What we do:** we run `classify` in the sandbox (prompt A), add one line that defines low
  urgency (prompt B), run again, then remove the line and run a third time.
- **What to look at:** how many answers change, and how many labels are correct each time.

> **🤔 Predict first:** prompt B says what "low" means. Does the mock get more urgencies right?

`--rerun classify` answers every record again, also when the workflow did not change (notebook 11).

```python cell
mock = running_example.stage("first_action", work / "mock")
agac("run", "-w", "triage", "--sandbox", cwd=mock, expect=0, tail=2)
prompt_a = here.answers(mock, sandbox=True)
here.edit(mock, here.HIGH_LINE, here.HIGH_LINE + "\n" + here.LOW_LINE, file=here.PROMPT_FILE)
agac("run", "-w", "triage", "--sandbox", "--rerun", "classify", cwd=mock, expect=0, tail=2)
prompt_b = here.answers(mock, sandbox=True)
```

+++
This result is the one we want: it shows why the sandbox cannot grade a prompt.

```python cell
here.edit(mock, here.HIGH_LINE + "\n" + here.LOW_LINE, here.HIGH_LINE, file=here.PROMPT_FILE)
agac("run", "-w", "triage", "--sandbox", "--rerun", "classify", cwd=mock, expect=0, show=False)
prompt_a_again = here.answers(mock, sandbox=True)
changed = sum(prompt_a[t] != prompt_b[t] for t in prompt_a)
same = sum(prompt_a[t] == prompt_a_again[t] for t in prompt_a)
table([[name, *here.correct(pairs)] for name, pairs in
       [("A (notebook 02)", prompt_a), ("B = A + the low line", prompt_b), ("A again", prompt_a_again)]],
      headers=["prompt", "categories right (of 24)", "urgencies right (of 24)"], title="The mock's answers, scored",
      read="Prompt B defines low, yet it gets fewer urgencies right; prompt A gives the same answers twice.")
check("records whose answer changed with one new line", changed, 23)
check("records with the same answer for the same prompt", same, 24)
```

+++
**What it means:** one new line changed the answers of 23 of 24 records. The same prompt gave
the same 24 answers again. The mock seeds its answers with the action name and the rendered
prompt text (`agent_actions/llm/providers/agac/client.py`, `seed_key = f"{action}:{prompt}"`),
and the attempt number, so any change of the text gives other fake answers. The change of the score comes from the seed,
not from what the line means: prompt B got fewer urgencies right, although it says more.

**Consequence:** a sandbox score of a prompt is noise. To measure a prompt offline, you need a
model whose answers follow the prompt's meaning.

⚠️ **Docs and code disagree.** `docs/reference/cli/tune.md:164`, `docs/guides/prompt-tuning.md:151`,
the skill file `agac-agent-skills/references/prompt-engineering.md:71`, the `--sandbox` help of
`agac tune` and the message of `agac tune --accept --sandbox` say that the mock's answers "do not
depend on the prompt". They do depend on it, as the 23 changed answers show. What the mock's
answers do not follow is the prompt's meaning (notebook 27, case 1).

<details><summary>❓ Check: a colleague says "the sandbox score went from 13 to 9, so prompt B is worse". What do you answer? (click)</summary>

The sandbox score says nothing about prompt B. The mock picks other fake answers for any new
prompt text, so the score moves by chance. "Prompt B is better" would be just as wrong. Measure
the two prompts with a model that follows the prompt: section 2.
</details>

+++
## 2. Measure prompts and models in one run

> **📌 Ask F8 · Prompt evaluation: versions × models.** You can measure several prompts on
> several models in one run, offline with a local model server, and read the result to tell a
> prompt problem from a model problem.
>
> **Why this section:** the ticket team must choose a prompt and a model for `classify`. A
> guess from three tickets cannot tell which of the two is wrong.

**Prompt evaluation** means: run each prompt on each model on the same fixed records, check
each answer the same way, and compare the scores. The fixed records are the **evaluation
set**: here the 24 tickets with their correct labels.

The mock cannot do it (Experiment 21.1). We use a **stand-in model**: a fake model on this
machine whose answers follow the prompt's words. `StubModel` serves it (notebook 01); the
answer function is `here.classify`. It reads the ticket's words, as a very small model would:

* it answers urgency `low` only when the prompt defines low urgency (`here.LOW_LINE`);
* the model named `small` knows fewer billing words than the model named `large`;
* it follows a few other plain lines when a prompt has them, such as "A spam ticket always has
  urgency low."

```python cell
server = StubModel(here.answer).start()
t24 = running_example.tickets()[23]
ticket = f"Subject: {t24['subject']}\nMessage: {t24['body']}\n{here.HIGH_LINE}\n"
table([[model, prompt, here.classify(ticket + extra, model)] for model in ["small", "large"]
       for prompt, extra in [("A", ""), ("B (+ low line)", here.LOW_LINE)]],
      headers=["model", "prompt", "the stand-in's answer"], title=f"T-24: {t24['subject']}",
      read=f"The correct label is {running_example.gold()['T-24']}. The prompt fixes the urgency; only the large model gets the category.")
```

+++
The evaluation workflow sends the prompt to each model with one versioned action
(notebook 14): `versions: range: [1, 4]` makes four copies, `classify_1` to `classify_4`, and
`{{ i }}` is the copy's number. Copies 1 and 3 use the small model; copies 3 and 4 add the low
line to the prompt. A rule in observe mode (`repair: none`, notebook 07) checks each answer
and changes nothing, so the scores show what each prompt and model do.

```python cell
ev = running_example.stage("first_action", work / "eval")
here.use_stand_in(ev, server)
here.edit(ev, "    context_scope:\n      observe: [source.subject, source.body]\n", """\
    versions:
      range: [1, 4]                  # four copies: classify_1 ... classify_4
    model_name: "{% if i in [1, 3] %}small{% else %}large{% endif %}"
    context_scope:
      observe: [source.subject, source.body]
    expect:
      repair: none                   # observe: measure, change nothing
      expectations:
        - id: spam_is_low
          type: expression
          params: {condition: 'category != "spam" or urgency == "low"'}
""")
```

+++
```python cell
here.edit(ev, here.HIGH_LINE, here.HIGH_LINE + "{% if i > 2 %}\n" + here.LOW_LINE + "{% endif %}",
          file=here.PROMPT_FILE)
```

+++
#### 🧪 Experiment 21.2 · Four versions: two prompts × two models
- **What we test:** whether one run tells a prompt problem from a model problem.
- **What we do:** we run the four versions on the 24 tickets, read `agac expect report`, and
  count the correct labels of each version.
- **What to look at:** which measure is low on both models, and which is low on one model only.

> **🤔 Predict first:** which version gets the most urgencies right, and which gets the most
> categories right?

```python cell
agac("run", "-w", "triage", cwd=ev, expect=0, tail=7)
agac("expect", "report", "-w", "triage", cwd=ev, expect=0, head=9)
```

+++
How to read the output: each version is its own action and gets its own line (`local/small`
is the endpoint and the model). `failed their checks` counts records that broke `spam_is_low`;
with `repair: none` they keep their answer. `agac expect report` gives one table per version.

The rule cannot count correct labels: an `expect:` rule reads only the action's own output, and
preflight refuses `source.expected_category` in a condition. So we count the correct labels from
the stored records (the evaluation set's labels are `running_example.gold()`):

```python cell
names = {1: "small, A", 2: "large, A", 3: "small, B", 4: "large, B"}
right = {v: here.correct(here.answers(ev, f"classify_{v}")) for v in names}
passed = here.rule_passed(ev)
table([["categories right", *[right[v][0] for v in names]], ["urgencies right", *[right[v][1] for v in names]],
       ["spam_is_low passed", *[passed[f"classify_{v}"] for v in names]]],
      headers=["measure (of 24)", *[f"classify_{v}: {n}" for v, n in names.items()]],
      title="The evaluation, read by row", read="Read each row from left to right; compare the columns.")
check("urgencies right, prompt A, small and large", [right[1][1], right[2][1]], [16, 16])
check("urgencies right, prompt B, small and large", [right[3][1], right[4][1]], [22, 22])
check("categories right, small and large", [right[1][0], right[2][0]], [20, 23])
```

+++
**What it means:** read the table by row.

* **Urgency is low on both models with prompt A (16 of 24), and high on both with prompt B
  (22).** A measure that fails on every model is a prompt problem. Another model does not fix
  it; the low line does.
* **Category is lower on the small model with both prompts (20 against 23).** A measure that
  fails on one model is a model problem. No prompt change fixes it here; choose the large model.
* `spam_is_low` still fails one record on prompt B. That is work for section 3.

**Consequence:** one run of four versions answers two questions at once, on the same records,
with the same checks. Keep the evaluation set and the rules fixed, so that the next run measures
the next change and not new inputs.

+++
**Keep the grader fixed.** Here Python counts the correct labels, so every version has the same
grader. With a real model, the docs count them with an `llm_judge` rule (notebook 08) that gets
the expected label as `context:`. The prompt evaluation guide also says: put all models behind
one endpoint, and name one grader model with `model:` on the judge rule. We try that.

This failure is a problem, not a wanted result:

```python cell
judged = running_example.stage("first_action", work / "judged")
here.use_stand_in(judged, server, quiet=True)
here.edit(judged, "      observe: [source.subject, source.body]\n", "      observe: [source.subject, source.body]\n"
          "    expect:\n      repair: none\n      expectations:\n        - {id: urgency_known, type: llm_judge, "
          "field: urgency, params: {model: grader, rule: \"The urgency is low, normal or high.\"}}\n")
result = agac("run", "-w", "triage", cwd=judged, expect=0, tail=3)
print(len(result.lines("Judge call failed")), "judge calls failed;", server.count("grader"), "reached the server")
print("The reason, in agent_io/logs/events.json:", here.judge_error(judged))
check("records that passed the judge rule", here.rule_passed(judged)["classify"], 0)
```

+++
**What it means:** all 24 judge calls failed before they left agac, and each failed call counts
as a failed rule: 0 of 24 records passed. A judge call is sent in text mode
(`agent_actions/llm/side_calls.py`, `"json_mode": False`), and a declared endpoint takes only
structured output (`llm/providers/openai/compatible.py`, `EndpointClient.invoke`).

⚠️ **Docs and code disagree.** `docs/guides/prompt-evaluation.md:204` ("Keep the grader fixed")
tells you to put the models behind one OpenAI-compatible endpoint and grade with `model:` on the
judge rule. In v5.1.0 every judge call through an endpoint fails, and the rule fails every
record. Only the warning line `Judge call failed` shows it; the reason is in `events.json`.

A way around it (found for notebook 08): the built-in vendor `llamafile` speaks the same OpenAI
API, takes a `base_url`, and sends judge calls in text mode. We point the same project at the same
server through it, and run again (`--fresh` answers every record again, notebook 11):

```python cell
here.edit(judged, "  model_vendor: local   # the endpoint named in agent_actions.yml",
          f"  model_vendor: llamafile   # a built-in vendor for an OpenAI-style server\n  base_url: {server.url}")
agac("run", "-w", "triage", "--fresh", cwd=judged, expect=0, tail=2)
print(server.count("grader"), "judge calls reached the server")
check("records that passed the judge rule through llamafile", here.rule_passed(judged)["classify"], 24)
```

+++
The judge calls reached the stand-in's grader (`here.grade`), and every record passed this
simple rule. The grader got fewer calls than records because agac reuses a verdict for the same
value (notebook 08): the 24 answers hold only a few urgencies. With a real grader model, this is
how one fixed grader can judge every version: give the versions a vendor that judges can use.

<details><summary>❓ Check: in the table above, the urgency row is 16, 16, 22, 22. Which change helps: another model or another prompt? (click)</summary>

Another prompt. The two models score the same with the same prompt (16 and 16, then 22 and 22),
so the model is not the cause. The prompt with the low line scores higher on both models. The
category row is the other case: 20 against 23 with either prompt points at the model.
</details>

+++
> **🎤 Say it in the interview**
> - **The problem:** I could not tell if a bad answer came from the prompt or from the model,
>   and the sandbox score of a prompt was noise.
> - **Why it happened:** I changed one thing at a time on a few inputs, and the mock picks new
>   fake answers for any new prompt text.
> - **How agac solves it:** one versioned action runs every prompt and model on the same
>   evaluation set, rules in observe mode check every answer the same way, and `agac expect
>   report` gives one table per version. A measure low on every model is a prompt problem; low on
>   one model is a model problem.
> - **The limits I must admit:** a rule sees only the action's output, so correctness against a
>   label needs a judge with `context:` or a count outside agac. A judge behind a declared endpoint
>   fails in v5.1.0 (a built-in vendor such as `llamafile` works). And 24 records show a pattern,
>   not a proof.

+++
## 3. Let a tuner rewrite the prompt

> **📌 Ask F9 · `agac tune`.** You can tune the prompt of one action with `agac tune`, offline
> with a local model server, say how it picks its records, scores and decides, read its
> proposal, and accept it.
>
> **Why this section:** in section 2 a person wrote the better prompt B. `agac tune` asks a
> model to write it from the failures of the last run, and checks the result on other records.

**Prompt tuning** is a loop that improves the prompt of one LLM action. A **tuner model** reads
the records that failed, the rules they broke and the rules' hints, and writes a new prompt.

```python cell hidden
here.tuning_diagram();
```

+++
How to read the diagram, left to right:

* **Grey:** records of the last run. The **sample** is the few records the tuner learns from,
  chosen among the failures. The **held-back records** are other records; the tuner never sees them.
* **Pink:** each round scores a prompt on the sample. The **score** is the share of `error`
  rules that passed; with a **gold file** (a JSON file with the correct field values of some
  records, `--gold`) it is the mean of that share and the share of correct fields.
* **Blue:** the tuner model writes a new prompt from the failures. The dashed arrow is the next
  round: up to `--rounds` (default 3) rounds; the loop stops early at the target score
  (`--target`, default 1.0) or after two rounds without a better score.
* **Yellow:** the current prompt and the best new prompt both run on the held-back records.
* **Teal:** the **proposal** is the files the tuning writes (`proposal.json`, `prompt.txt`,
  `diff.txt`). Only `agac tune --accept` writes the new prompt into `prompt_store/`.

We tune the ticket project of notebook 02 on the stand-in, with the rule `spam_is_low` and its
hint (the sentence that tells a model how to fix a failure, notebook 07):

```python cell
tune = running_example.stage("first_action", work / "tune")
here.use_stand_in(tune, server, quiet=True)
here.edit(tune, "      observe: [source.subject, source.body]\n", """\
      observe: [source.subject, source.body]
    expect:
      repair: none
      expectations:
        - id: spam_is_low
          type: expression
          params: {condition: 'category != "spam" or urgency == "low"'}
          hint: "A spam ticket always has urgency low."
""")
gold_file = here.write_gold(tune)
print(gold_file.name, "starts with:", gold_file.read_text()[:75].replace("\n", " "), "…")
```

+++
The run gets the label `before` (a name for the run, notebook 20), so we can compare it later:

```python cell
agac("run", "-w", "triage", "--label", "before", cwd=tune, expect=0, tail=3)
before = here.answers(tune)
print("correct (categories, urgencies) of 24:", here.correct(before))
```

+++
#### 🧪 Experiment 21.3 · Which records does the tuner learn from?
- **What we test:** how `agac tune` picks its sample and its held-back records, and what it may cost.
- **What we do:** we run `agac tune --dry-run`, which picks the records and calls nothing.
- **What to look at:** the sample, the held-back records, and the most calls.

> **🤔 Predict first:** 9 of the 24 records have a failure. If you picked 3 records at random,
> how often would none of them have a failure?

```python cell
dry = agac("tune", "-w", "triage", "-A", "classify", "--gold", "gold.json", "--dry-run", cwd=tune, expect=0)
failing = int(dry.find(r"(\d+) with a failure")[0])
print(f"A random sample of 3 holds no failing record with a chance of {here.chance_no_failure(24, failing, 3):.0%}")
check("records with a failure or a repair", failing, 9)
check("the most model calls", dry.find(r"At most (\d+) model calls")[0], "28")
```

+++
How to read the output:

* `9 with a failure or a repair`: the last run's stored verdicts and the gold file show 9
  records with a failed `error` rule or a wrong field. Reading them costs no call.
* `Sample: T-04, T-22, T-11`: agac first picks the records that add a kind of failure the
  sample does not hold yet (T-04: the rule and the urgency; T-22: the category), then the
  records with the most failures (T-11 breaks the rule and has the wrong urgency).
* `Held back: ...`: 5 other records in a random order, fixed by `--seed` (default 1).
* `At most 28 model calls`: sample × (1 + judge rules) × (1 + rounds) = 3 × 1 × 4 = 12, plus
  2 × holdout × (1 + 3 × judge rules) = 10, plus 2 × rounds = 6 tuner calls.

**What it means:** a random sample would hold no failure about one time in five, and the tuner
would have nothing to learn from. agac reads the failures it already stored and starts there.

**Consequence:** the sample is not typical of the records, by design. That is why it cannot
also judge the result.

+++
#### 🧪 Experiment 21.4 · First, a tuning in the sandbox
- **What we test:** what `agac tune --sandbox` finds with the mock. The docs advise it to test a
  tuning offline before you pay for one.
- **What we do:** we run the project in the sandbox, tune with `--sandbox`, and try to accept.
- **What to look at:** the sample score of each round, the verdict, and the message of `--accept`.

In a sandbox tuning, the mock answers, and a rule-based tuner adds one line per failed rule (its
hint) and up to two example lines for wrong fields. It calls no model. The sandbox store holds the mock's answers, so the failures, the
sample and the held-back records differ from the real run's.

> **🤔 Predict first:** can the sample score go up in a sandbox tuning?

```python cell
agac("run", "-w", "triage", "--sandbox", cwd=tune, expect=0, show=False)
agac("tune", "-w", "triage", "-A", "classify", "--sandbox", "--gold", "gold.json", cwd=tune,
     expect=0, tail=11)
sandboxed = here.proposal(tune, sandbox=True)
print("The lines the rule-based tuner added:", sandboxed["tuned_prompt"].split("review:")[1])
```

+++
This result is the one we want: it shows why a sandbox tuning cannot be trusted.

```python cell
table([[r["round"], r["score"], r["rules"], r["gold"], r["changes"]] for r in sandboxed["rounds"]],
      headers=["round", "score", "rules passed", "gold fields right", "the tuner's note"],
      title="proposal.json of the sandbox tuning",
      read="The rule-based tuner added example lines; the mock's answers changed, and the sample score with them.")
print("held back: current", sandboxed["holdout_check"]["current"]["score"],
      "| tuned", sandboxed["holdout_check"]["tuned"]["score"], "| verdict:", sandboxed["verdict"])
check("sample score, round 0 and best", [sandboxed["rounds"][0]["score"], max(r["score"] for r in sandboxed["rounds"])], [0.5, 0.667])
agac("tune", "-w", "triage", "-A", "classify", "--accept", "--sandbox", cwd=tune, expect=1, tail=1)
```

+++
**What it means:** the rule-based tuner added two lines such as "Record T-23 should give
category: technical". The prompt text changed, the mock gave other fake answers, and the sample
score rose from 0.500 to 0.667. That rise is chance (Experiment 21.1): on the held-back records
the same prompt scored lower. `--accept` refuses any sandbox proposal, but its message gives the
wrong reason ("mock answers do not depend on the prompt").

**Consequence:** use a sandbox tuning to test the wiring of a tuning (the records, the rounds,
the files, the refusals), never its result. And a sample score that rises is not yet a better
prompt: here it rose by pure chance.

+++
#### 🧪 Experiment 21.5 · A careless tuner
- **What we test:** what happens when a rewrite fits the sample and harms other records.
- **What we do:** we tune with the tuner model `careless-tuner`. Like the careful one, it writes
  the hint and a line that defines low urgency. It also turns the one category mistake of T-22
  into a rule for every ticket: "If you are not sure between technical and account, answer account."
- **What to look at:** the sample score, the held-back scores, the verdict, and what `--accept` does.

> **🤔 Predict first:** the sample score reaches 1.000. Is the new prompt better?

This failure is the result we want.

```python cell
calls_so_far = len(server.calls)
agac("tune", "-w", "triage", "-A", "classify", "--gold", "gold.json", "--tuner-model", "careless-tuner",
     cwd=tune, expect=0, tail=9)
careless = here.proposal(tune)
check("tuning verdict", careless["verdict"], "not_better")
```

+++
How to read the output: `round 0` scores the current prompt on the sample. `round 1` scores the
tuner's prompt (`added 3 line(s)` is the tuner's own note); 1.000 is the target, so the loop
stops. Then both prompts run on the 5 held-back records. The **tuning verdict** is `better`
only when the new prompt scores higher there; here it scored lower, so it is `not_better`.

```python cell
check_t = careless["holdout_check"]
table([[r["round"], r["score"], r["rules"], r["gold"]] for r in careless["rounds"]]
      + [["held back, current", check_t["current"]["score"], check_t["current"]["rules"], check_t["current"]["gold"]],
         ["held back, tuned", check_t["tuned"]["score"], check_t["tuned"]["rules"], check_t["tuned"]["gold"]]],
      headers=["round", "score", "rules passed", "gold fields right"], title="proposal.json of the careless tuning",
      read="The score is the mean of the two shares. The new prompt is perfect on the sample and worse on the held-back records.")
print("held back:", careless["holdout"])
t23 = running_example.tickets()[22]
rendered = careless["tuned_prompt"].replace("{{ source.subject }}", t23["subject"]).replace("{{ source.body }}", t23["body"])
print("T-23 with the careless prompt:", here.classify(rendered), "| correct:", running_example.gold()["T-23"])
```

+++
The held-back records T-23 and T-14 are technical tickets. The careless rule makes the stand-in
answer `account` for them, as the last line shows for T-23. This is **overfitting**: a rewrite that fits the sample and fails
other records. The sample alone cannot show it.

What did the tuner see? The stand-in server kept the request:

```python cell
tuner_prompt = next(text for model, text in server.calls[calls_so_far:] if model == "careless-tuner")
print(here.failure_block(tuner_prompt))
```

+++
How to read it: one block per failed record of the sample, with the answer, each failed rule,
its reason and its hint, and the correct values from the gold file (`Expected`). The tuner does
not see the rules themselves, so it cannot change them.

⚠️ **Docs and code disagree.** `docs/guides/prompt-tuning.md:100` says the tuner gets "the input
of the record". The `Input` line is `{}`: agac sends the record's context block (notebook 02),
and this prompt prints both observed fields, so the context block is empty. The tuner never
saw the ticket. With `context_block: all` on the action, the `Input` line holds the subject and
the body (`agent_actions/tune/evaluate.py` reads `llm_context` of the trace). **Not tested
here:** the run with `context_block: all`; we tried it outside this notebook.

```python cell
agac("tune", "-w", "triage", "-A", "classify", "--accept", cwd=tune, expect=1)
check("stored answers unchanged by the tuning", here.answers(tune) == before, True)
```

+++
**What it means:** `--accept` refused to write a prompt that was not better on the held-back
records. The 24 stored answers did not change: each scoring run answered its records in a copy
of the store under `agent_io/tune/classify/runs/`.

**Consequence:** a high sample score is not a reason to keep a prompt. The held-back records
decide, and the real store stays as it was.

+++
#### 🧪 Experiment 21.6 · A careful tuner, then `--accept`
- **What we test:** the full path from a tuning to a new prompt in production.
- **What we do:** we tune with `careful-tuner`, read `diff.txt`, accept, and answer every record
  again with the new prompt.
- **What to look at:** the verdict, the diff, and the same 24 records before and after.

```python cell
agac("tune", "-w", "triage", "-A", "classify", "--gold", "gold.json", "--tuner-model", "careful-tuner",
     cwd=tune, expect=0, tail=11)
careful = here.proposal(tune)
print("stopped:", careful["stopped"])
check("tuning verdict", careful["verdict"], "better")
print((tune / "agent_workflow/triage/agent_io/tune/classify/diff.txt").read_text())
```

+++
How to read it: round 1 added two lines and scored 0.917 (T-22 still has the wrong category).
Rounds 2 and 3 added nothing, and two rounds without a better score stop the loop
(`stopped: no_gain` in `proposal.json`). On the held-back records the new prompt scored higher, so the verdict is
`better`. `diff.txt` shows the change as a unified diff, as `git diff` does.

`--accept` checks the proposal again before it writes. We edit the prompt block first, to see
one of its checks. This failure is the result we want:

```python cell
here.edit(tune, "Read this support ticket", "Please read this support ticket", file=here.PROMPT_FILE)
agac("tune", "-w", "triage", "-A", "classify", "--accept", cwd=tune, expect=1)
here.edit(tune, "Please read this support ticket", "Read this support ticket", file=here.PROMPT_FILE)
agac("tune", "-w", "triage", "-A", "classify", "--accept", cwd=tune, expect=0)
```

+++
`--accept` refused while the block differed from the prompt the tuning started from, then wrote
the new prompt into the block `{prompt Classify}` once it matched again. The stored answers do
not change on accept: an edit runs nothing (notebook 11). We answer every record again:

```python cell
agac("run", "-w", "triage", "--rerun", "classify", "--label", "after", cwd=tune, expect=0, tail=3)
after = here.answers(tune)
fixed = sorted(t for t in before if before[t] != after[t])
table([[t, before[t], after[t], tuple(running_example.gold()[t].values())] for t in fixed],
      headers=["ticket", "before", "after", "correct"], title="The records whose answer changed",
      read="Each row is (category, urgency). Every change moved the answer to the correct label.")
check("urgencies right, before and after", [here.correct(before)[1], here.correct(after)[1]], [16, 23])
```

+++
Is the gain more than chance? `agac traces --diff --stats` (notebook 20) compares the two runs
record by record:

```python cell
stats = agac("traces", "-w", "triage", "-A", "classify", "--diff", "before", "after", "--stats",
             cwd=tune, expect=0)
metrics = [line.split() for line in stats.text.splitlines() if line.split()[1:2] in (["number"], ["label"], ["boolean"])]
check("metrics, all with a corrected p-value above 0.05", [m[0] for m in metrics if float(m[-1]) <= 0.05], [])
check("records whose answer changed", len(fixed), 7)
```

+++
How to read it: `rule.spam_is_low` went from 87.5% to 100%, and `field.urgency` changed on 29%
of the records. The `corrected` column is the p-value after the correction for testing many
metrics. All corrected values are above 0.05, so the test names no change as more than chance.

**What it means:** the accepted prompt fixed 7 urgencies and every `spam_is_low` failure on
the same 24 records. Yet 24 records are too few for the test to rule out chance. The held-back
check used only 5 records.

**Consequence:** treat a `better` verdict as "worth a full run", not as proof. Run the new prompt
on all records, and on more records when you can, before you trust the gain.

+++
<details><summary>❓ Check: <code>--accept</code> refused three times in this section. Match each refusal to its reason. (click)</summary>

1. After the sandbox tuning: a sandbox proposal is never written, because the mock's answers do
   not follow the prompt's meaning.
2. After the careless tuning: the verdict was `not_better`. Only `better` can be written.
3. After the edit of `{prompt Classify}`: the block no longer held the prompt the tuning started
   from. Writing would throw away your edit, so agac asks you to tune again.

The code also refuses when no single `prompt_store/` block holds the prompt (for example, an
include builds it): then you copy `prompt.txt` by hand (`agent_actions/tune/proposal.py`, `accept`).
</details>

+++
#### 🧭 Decision D21 · Why tune from failures, decide on held-back records, and accept only through the CLI?

| Option | What we gain | What it costs |
|---|---|---|
| Edit the prompt by hand and read a few answers | No tool, no extra calls | A few hand-picked inputs; no score; no record of why the prompt changed |
| Tune on a random sample, and keep the best sample score | Simple | A random 3 of these 24 records holds no failure about one time in five (21.3). The best sample score can be chance (21.4) or overfitting (21.5: 1.000 on the sample, worse held back) |
| **Sample from the failures, decide on held-back records, write a proposal that only `--accept` applies (agac)** | The tuner sees what went wrong. Records it never saw catch overfitting and chance. `--accept` refuses a `not_better` verdict, a sandbox proposal and a block that changed; a person reads `diff.txt` first | More calls (at most 28 here). 5 held-back records are few: a small gain can be chance (21.6). One action at a time. The tuner never sees the rules, only their verdicts |
| Let the tuner write `prompt_store/` directly | No extra step | A bad rewrite reaches production unseen, and an edit made during the tuning is overwritten |

**Choice:** sample from the failures, decide on held-back records, and change the prompt only
through `--accept`, because each part answers one failure seen in this notebook: a random sample
gives the tuner nothing to learn, the sample overrates its own rewrite, and a rewrite must not
reach production without a check and a person.

**In production:** use a stronger `tuner_model`, raise `--holdout` when you have the records, and
after `--accept` compare a full run with `agac traces --diff --stats`. **The sign that would make
us change it:** `better` verdicts that the full run does not confirm. Then the held-back set is
too small or not typical: raise `--holdout`, or check every proposal on a fixed evaluation set
(section 2) before you accept it.

+++
> **🎤 Say it in the interview**
> - **The problem:** an action failed the same rule on many records, and a person's prompt edits
>   were slow and hard to check.
> - **Why it happened:** the prompt lacked two rules, and nobody wrote down which records failed
>   and why.
> - **How agac solves it:** `agac tune` reads the stored failures, lets a tuner model rewrite the
>   prompt on a sample of them, and keeps the rewrite only if records it never saw prefer it.
>   It writes a proposal; `--accept` writes the prompt only for a `better` verdict and an
>   unchanged block. Every scoring run uses a copy of the store.
> - **The limits I must admit:** 5 held-back records are few, and even 24 records did not make
>   the gain significant. The tuner saw `Input: {}` because the prompt printed every field. The
>   sandbox cannot tune: the mock's answers change with the text, not the meaning.

```python cell
server.stop()
```

+++
## Key points

1. The mock seeds its answers with the action name and the prompt text, so one new line changed
   23 of 24 answers. A sandbox score of a prompt is chance, not quality.
2. One versioned action runs each prompt on each model on a fixed evaluation set; rules in
   observe mode and `agac expect report` give one table per version. Low on every model: a
   prompt problem. Low on one model: a model problem.
3. `agac tune` picks a sample among the stored failures, scores each round with the `error` rules
   (and `--gold`), lets a tuner rewrite the best prompt, and compares the current and the best
   prompt on held-back records. `--dry-run` gives the most calls (28 here).
4. The sample picks the rewrite; the held-back records decide (the careless rewrite scored 1.000
   on the sample and lost held back). `--accept` writes only a `better` proposal into an
   unchanged block, and the answers change only after `--rerun`.

+++
## 🧠 Test yourself

1. A prompt change moves the sandbox score from 6 to 5 correct categories. What does it tell you?
2. In a versions × models evaluation, a rule passes 95% on two models and 60% on the third. Is
   it a prompt problem or a model problem?
3. Why can an `expect:` rule not compare an answer with an expected label in the input record?
4. Why does `agac tune` pick its sample from the failures, and not at random?
5. The careless tuning scored 1.000 on the sample. Why was it not accepted?
6. What do `proposal.json`, `prompt.txt` and `diff.txt` hold?
7. You accept a proposal. Do the stored answers change? What do you run next?
8. Why does the tuner see `Input: {}` in this notebook, and how do you change that?

<details><summary>Answers</summary>

1. Nothing about the prompt's quality. The mock picks other fake answers for any new prompt
   text (Experiment 21.1).
2. A model problem: the rule fails on one model only. A prompt problem fails on every model.
3. A rule reads only the action's own output; preflight refuses `source.*` in a condition. Use a
   judge with `context:` from an upstream action, or count against the labels outside agac.
4. A random sample often holds no failure (about one time in five here), so the tuner has
   nothing to learn from. The stored verdicts name the failures at no cost.
5. On the held-back records it scored lower than the current prompt (verdict `not_better`): its
   rule fixed T-22 and broke two technical tickets. `--accept` writes only `better`.
6. The verdict, both prompts, the scores of each round and of the held-back check, the calls and
   the settings; the tuned prompt; a unified diff from the current to the tuned prompt.
7. No. Run `agac run -w triage --rerun classify` to answer every record with the new prompt, then
   compare the runs with `agac traces --diff ... --stats`.
8. The tuner gets the record's context block, and the prompt prints both observed fields, so the
   block is empty. `context_block: all` on the action sends them.
</details>

+++ notes
## ✍️ My notes

Write your notes here. A rebuild keeps this cell.
